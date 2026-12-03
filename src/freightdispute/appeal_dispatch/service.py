import json

from ..storage import Problem, encoded, fingerprint
from .audit import action_signature, assemble, event_target, occurrences, outcome_view, verified
from .contracts import AppealDispatchAction


class AppealDispatchReceipts:
    def __init__(self, settings):
        self.settings = settings

    def request_key(self, dispute_entry):
        # An omitted time stays absent from the retry signature.
        return fingerprint(dispute_entry)

    def cached(self, dispute_roster_transaction, reviewer, request_id, digest, editions):
        dispute_roster_previous = dispute_roster_transaction.receipt(reviewer, request_id)
        if dispute_roster_previous is None:
            return None
        token, billing_result = dispute_roster_previous
        if digest != token:
            raise Problem('request_conflict', 'same request_id with different parameters', 409)
        return verified(billing_result, editions)

    def retrieve(self, dispute_roster_transaction, reviewer, request_id, editions):
        stored = dispute_roster_transaction.receipt(reviewer, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return verified(stored[1], editions)

    def write(self, dispute_roster_transaction, reviewer, dispute_entry, digest, dispute_entry_terms, review_hits, appeal_review, appeal_case, binding):
        billing_result = assemble(dispute_entry, dispute_entry_terms, review_hits, appeal_review, appeal_case, binding, outcome_view)
        dispute_roster_transaction.save_receipt(reviewer, dispute_entry['request_id'], digest, billing_result)
        return json.loads(encoded(billing_result))

    def recheck(self, dispute_roster_transaction, billing_result, reviewer, now, dispute_roster, appeal_constraints):
        saved = {line['identifier'] for line in billing_result['review_entry']}
        if not saved:
            return billing_result
        generation = billing_result['binding']['query_editions']['catalog']['generation']
        published, current_entries = dispute_roster.at(dispute_roster_transaction, now)
        if generation != published['generation'] and not self.settings['citations']:
            current_entries = dispute_roster.at(dispute_roster_transaction, billing_result['as_of'])[1]
        targets = tuple(review for review in current_entries if review.review_reference in saved)
        parcel_allowance_permitted = appeal_constraints.covers(dispute_roster_transaction, reviewer, targets, now)
        if saved != parcel_allowance_permitted:
            raise Problem('eligibility_changed', 'cited or selected entries are no longer available', 409)
        return billing_result

    def history(self, dispute_roster_transaction, reviewer, subject, at):
        return occurrences(dispute_roster_transaction, reviewer, subject, at, self.settings['event_horizon'], self.settings['actions'],
                           self.settings['shared_history'])

    def feedback(self, dispute_roster_transaction, reviewer, raw, time, editions, recheck):
        action = AppealDispatchAction.read(raw)
        if self.settings['shared_history'] and reviewer not in self.settings['feedback_authorities']:
            raise Problem('feedback_authority_required', 'shared attendance requires staff', 403)
        if action.kind not in self.settings['actions']:
            raise Problem('unknown_feedback', action.kind)
        signature = action_signature(action)
        dispute_roster_previous = dispute_roster_transaction.action(reviewer, action.action_id)
        if dispute_roster_previous is not None:
            if json.loads(dispute_roster_previous['extra'])['signature'] != signature:
                raise Problem('action_conflict', action.action_id, 409)
            return {'action_id': action.action_id, 'recorded_at': dispute_roster_previous['happened'], 'duplicate': True}
        answer = recheck(self.retrieve(dispute_roster_transaction, reviewer, action.request_id, editions))
        if time < answer['as_of']:
            raise Problem('early_feedback', 'feedback cannot precede the decision')
        parcel_allowance_target = event_target(answer, action.item_id, action.kind)
        routing = answer['details'].get('routing', {})
        dispute_roster_transaction.save_action(reviewer, action.action_id, action.request_id, parcel_allowance_target, action.kind, time,
                       {'signature': signature, 'subject': answer['subject'], 'note': action.note,
                        'variant': routing.get('variant'), 'experiment': routing.get('name')})
        return {'action_id': action.action_id, 'recorded_at': time, 'duplicate': False}

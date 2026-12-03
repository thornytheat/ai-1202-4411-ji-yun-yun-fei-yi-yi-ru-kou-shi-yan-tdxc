from dataclasses import replace
from time import time

from .storage import DisputeLedger, Problem, as_object, fingerprint, key, number, whole
from .charge_intent.service import ChargeIntentRewriter
from .review_variants.service import ReviewVariantsCatalog
from .case_eligibility.contracts import CaseEligibilityDemand
from .case_eligibility.service import CaseEligibilityRestrictions
from .entry_recall.service import EntryRecallFinder
from .review_timing.service import ReviewTimingObservations, freshness, selection_counts
from .billing_trials.service import BillingTrialsDeskDecision
from .appeal_dispatch.contracts import AppealDispatchBinding
from .appeal_dispatch.service import AppealDispatchReceipts
from .billing_trials.trials import Experiments


class DisputeDesk:
    def __init__(self, path, settings, clock=None):
        self.clock = clock or (lambda: int(time()))
        self.settings = settings
        self.ledger = DisputeLedger(path)
        self.rewrite = ChargeIntentRewriter()
        self.catalog = ReviewVariantsCatalog()
        self.policies = CaseEligibilityRestrictions(settings)
        self.finder = EntryRecallFinder(settings)
        self.features = ReviewTimingObservations(settings)
        self.decider = BillingTrialsDeskDecision(settings)
        self.receipts = AppealDispatchReceipts(settings)
        self.experiments = Experiments()
        self.commands = {'stage': self.catalog.stage, 'publish': self.catalog.publish, 'restore': self.catalog.restore,
                         'lexicon': self.rewrite.update, 'restrictions': self.policies.update,
                         'observations': self.features.append}
        self.streams = ['catalog', 'lexicon', 'restrictions', 'observations']
        if self.experiments is not None:
            self.streams.append('experiments')
            self.commands['experiment'] = self.experiments.update

    def manage(self, action, appeal_case_form):
        appeal_endpoint = self.commands.get(action)
        if appeal_endpoint is None:
            raise Problem('operation_missing', action, 404)
        with self.ledger.transaction(writing=True) as dispute_roster_transaction:
            return appeal_endpoint(dispute_roster_transaction, as_object(appeal_case_form, 'administrative document'))

    def editions(self):
        with self.ledger.transaction() as dispute_roster_transaction:
            now = self.clock()
            return {review_name: {'active': dispute_roster_transaction.edition(review_name, at=now).marker, 'head': dispute_roster_transaction.edition(review_name).marker}
                    for review_name in self.streams}

    def _live(self, dispute_roster_transaction, now):
        live = {review_name: dispute_roster_transaction.edition(review_name, at=now).marker for review_name in self.streams}
        return live | {'settings': fingerprint(self.settings)}

    def _request(self, appeal_case_form, now):
        dispute_roster_data = as_object(appeal_case_form, 'query')
        parcel_allowance_permitted = {'text', 'scope', 'request_id', 'subject', 'at', 'amount', 'limit', 'district', 'category',
                   'parcel_count', 'from_request', 'experiment'}
        unknown = sorted(dispute_roster_data.keys() - parcel_allowance_permitted)
        if unknown:
            raise Problem('unrecognized_query_field', ', '.join(unknown))
        billing_result = {review_name: key(dispute_roster_data[review_name], review_name) for review_name in ('scope', 'district', 'category', 'from_request', 'experiment') if review_name in dispute_roster_data}
        billing_result['request_id'] = key(dispute_roster_data.get('request_id'), 'request_id')
        billing_result['subject'] = key(dispute_roster_data.get('subject', billing_result['request_id']), 'subject')
        billing_result['text'] = key(dispute_roster_data.get('text'), 'text', 420)
        billing_result['limit'] = whole(dispute_roster_data.get('limit', 4), 'limit', 1, self.settings['display_limit'])
        billing_result['amount'] = whole(dispute_roster_data.get('amount', 1), 'amount', 1, self.settings['max_request'])
        if 'parcel_count' in dispute_roster_data:
            billing_result['parcel_count'] = number(dispute_roster_data['parcel_count'], 'parcel_count')
        if 'at' in dispute_roster_data:
            billing_result['at'] = whole(dispute_roster_data['at'], 'at', high=now)
        return billing_result

    def search(self, appeal_case_form, reviewer):
        reviewer = key(reviewer, 'actor')
        with self.ledger.transaction(writing=True) as dispute_roster_transaction:
            now = self.clock()
            dispute_entry = self._request(appeal_case_form, now)
            digest = self.receipts.request_key(dispute_entry)
            dispute_entry.setdefault('at', now)
            live = self._live(dispute_roster_transaction, now)
            existing = self.receipts.cached(dispute_roster_transaction, reviewer, dispute_entry['request_id'], digest, live)
            if existing is not None:
                return self.receipts.recheck(dispute_roster_transaction, existing, reviewer, now, self.catalog, self.policies)
            return self.execute(dispute_roster_transaction, reviewer, dispute_entry, now, live, digest)

    def candidates_at(self, dispute_roster_transaction, dispute_entry_demand, as_of, now):
        dispute_roster_version, review_entries = self.catalog.at(dispute_roster_transaction, as_of)
        if as_of != now:
            # Grant history is usable only when the principal still has access.
            permitted = self.policies.covers(dispute_roster_transaction, dispute_entry_demand.actor, review_entries, now)
            review_entries = tuple(item for item in review_entries if item.review_reference in permitted)
            if self.settings['citations']:
                tariff_current = {item.review_reference: item for item in self.catalog.at(dispute_roster_transaction, now)[1]}
                review_entries = tuple(item for item in review_entries if tariff_current.get(item.review_reference) == item)
        return dispute_roster_version, review_entries

    def execute(self, journal, reviewer, form, received, live, fingerprint_):
        expected = form['at']
        parties = CaseEligibilityDemand.read(form,reviewer)
        past = ()
        source = form.get('from_request')
        if source:
            prior = self.receipts.retrieve(journal,reviewer,source,live)
            self.receipts.recheck(journal,prior,reviewer,received,self.catalog,self.policies)
            if expected < prior['as_of'] or prior['subject'] != form['subject']:
                raise Problem('invalid_conversation','prior result is outside the current question',409)
            past = prior['context_terms']
        dispute_roster, office_records = self.candidates_at(journal,parties,expected,received)
        parameters = self.rewrite.prepare(journal,form,expected,past)
        accepted = self.policies.apply(journal,office_records,parameters,parties,expected)
        paths = {'catalog':dispute_roster,'restrictions':accepted.edition,'lexicon':parameters.edition}
        discovered = self.finder.search(parameters,accepted.accepted,paths)
        index = {element.review_reference:element for element in accepted.accepted}
        possible = tuple(index[hit.review_reference] for hit in discovered.matches)
        epoch, review_clock_features = self.features.at(journal,possible,expected)
        versions = paths | {'observations':epoch}
        report = self.decide_live(journal, parties, form, live, versions, received, parameters, discovered, possible, review_clock_features)
        chain = AppealDispatchBinding(versions,live,discovered.context_key)
        return self.receipts.write(journal,reviewer,form,fingerprint_,parameters,discovered,accepted,report,chain)

    def decide_live(self, dispute_roster_transaction, dispute_entry_demand, dispute_entry, live, revisions, now, words, recall, review_entries, values):
        when = dispute_entry['at']
        escalation_events = self.receipts.history(dispute_roster_transaction, dispute_entry_demand.actor, dispute_entry['subject'], when)
        trial = self.experiments
        control = trial.assignment(dispute_roster_transaction, dispute_entry, dispute_entry_demand, when, now) if trial else None
        picked = self.decider.choose(review_entries,recall.matches,values,words,dispute_entry_demand,dispute_entry,when,escalation_events,control)
        if trial and picked.lines:
            revisions['experiments'] = live['experiments']
            trial.log_display(dispute_roster_transaction,control,picked.details['routing'],now)
        picked.details['signal_summary'] = selection_counts(values)
        picked.details['signal_freshness'] = freshness(values,self.settings['feature_ttl'])
        return picked

    def receipt(self, reviewer, request_id):
        with self.ledger.transaction() as dispute_roster_transaction:
            now = self.clock()
            billing_result = self.receipts.retrieve(dispute_roster_transaction, reviewer, key(request_id, 'request_id'), self._live(dispute_roster_transaction, now))
            return self.receipts.recheck(dispute_roster_transaction, billing_result, reviewer, now, self.catalog, self.policies)

    def feedback(self, reviewer, appeal_case_form):
        with self.ledger.transaction(writing=True) as dispute_roster_transaction:
            now = self.clock()
            return self.receipts.feedback(dispute_roster_transaction, reviewer, appeal_case_form, now, self._live(dispute_roster_transaction, now),
                                          lambda billing_result: self.receipts.recheck(dispute_roster_transaction, billing_result, reviewer, now, self.catalog, self.policies))

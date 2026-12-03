from collections import Counter
from dataclasses import asdict
import json

from ..storage import Problem, fingerprint
from .contracts import AppealDispatchBinding


OUTPUT = 'review_entry'


def assemble(dispute_entry, dispute_entry_terms, review_hits, appeal_review, appeal_case, binding, lookup):
    ledger = {review_name:dispute_entry[review_name] for review_name in ('request_id','subject')}
    ledger['as_of'] = dispute_entry['at']
    review_record = appeal_case.describe()
    tariff_status, office_records = review_record.pop('status'),review_record.pop('items')
    recorded = dict(normalized=dispute_entry_terms.text,anchors=dispute_entry_terms.anchors,replacements=dispute_entry_terms.replacements)
    recalled = dict(channels=review_hits.channels,diagnostics=review_hits.diagnostics,fallback=review_hits.reason)
    context = tuple(dict.fromkeys((*dispute_entry_terms.terms,*dispute_entry_terms.context_terms)))
    return ledger | {'review_entry':office_records,'outcome':tariff_status,'details':review_record,
                     'eligible_count':len(appeal_review.accepted),'rejected':appeal_review.reasons,
                     'query':recorded,'retrieval':recalled,'context_terms':context,
                     'referenced_receipt':dispute_entry.get('from_request') if dispute_entry_terms.continuation else None,
                     'selection':lookup(office_records,dispute_entry,review_record),'binding':binding.describe()}


def verified(billing_result, versions):
    appeal_case_form = billing_result['binding']
    holder = AppealDispatchBinding(appeal_case_form['query_editions'], appeal_case_form['live_editions'], appeal_case_form['retrieval_key'])
    outdated = holder.outdated(versions)
    if outdated:
        raise Problem('edition_changed', ', '.join(outdated), 409)
    return billing_result


def event_target(billing_result, item, kind):
    if kind == 'zero_results':
        if item or billing_result[OUTPUT]:
            raise Problem('unexpected_result_feedback', 'zero_results requires an empty result')
        return ''
    if item not in {line['identifier'] for line in billing_result[OUTPUT]}:
        raise Problem('item_not_presented', 'item is not part of this receipt')
    return billing_result['details'].get('delivery_keys', {}).get(item, item)


def occurrences(dispute_roster_transaction, reviewer, subject, at, window, kinds, global_events):
    billing_result = dispute_roster_transaction.sql.execute('SELECT kind,item_id,happened FROM actions '
                            'WHERE happened > :floor AND happened <= :ceiling '
                            "AND (:common OR (principal=:principal AND json_extract(extra,'$.subject')=:subject)) "
                            'ORDER BY happened DESC,action_id',
                            dict(floor=max(0,at-window),ceiling=at,common=global_events,principal=reviewer,subject=subject))
    from itertools import islice

    relevant = (dict(event) for event in billing_result if event['kind'] in kinds)
    return tuple(islice(relevant,4000))


def action_signature(action):
    return fingerprint(asdict(action))


def pick_totals(picks):
    appeal_case_chosen = Counter()
    allocated = 0
    for item in picks:
        appeal_case_chosen[item['source']] += 1
        allocated += item['quantity']
    return appeal_case_chosen, allocated


def outcome_view(picks, dispute_entry, dispute_roster_data):
    if not picks:
        return {'charge_route': None, 'recipient': None}
    appeal_case_issued = picks[0]
    return {'charge_route': appeal_case_issued['identifier'], 'recipient': appeal_case_issued['source'], 'estimate_h': appeal_case_issued['signals']['value']}

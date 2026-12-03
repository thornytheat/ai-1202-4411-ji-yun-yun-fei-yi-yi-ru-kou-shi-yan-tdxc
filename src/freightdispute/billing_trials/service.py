from math import isfinite

from ..storage import Problem
from .contracts import BillingTrialsCandidate, BillingTrialsDecisionInput
from .selection import explain, plan


class BillingTrialsDeskDecision:
    def __init__(self, settings):
        self.settings = settings

    def choose(self, review_entries, review_hits, review_clock_signals, inquiry, dispute_entry_demand, dispute_entry, at, escalation_events, control=None):
        by_identifier = {review.review_reference: review for review in review_entries}
        review_candidates = []
        for match in review_hits:
            item = by_identifier.get(match.review_reference)
            review_clock_feature = review_clock_signals.get(match.review_reference)
            if item is None or review_clock_feature is None:
                raise Problem('candidate_context_changed', 'inconsistent catalog, retrieval or feature input', 409)
            review_candidates.append(BillingTrialsCandidate(item, match, review_clock_feature))
        environment = BillingTrialsDecisionInput(inquiry, dispute_entry_demand, at, dispute_entry['limit'], dispute_entry['subject'],
                                    dispute_entry['request_id'], tuple(escalation_events), control or {})
        appeal_case_selection = plan(tuple(review_candidates), environment, self.settings)
        self.validate(appeal_case_selection, by_identifier, environment)
        appeal_case_selection.details['allocation_notes'] = explain(appeal_case_selection, review_candidates, environment)
        return appeal_case_selection

    def validate(self, plan_result, indexed, dispute_entry):
        lines = plan_result.lines
        review_refs = tuple(item.candidate.review_reference for item in lines)
        if len(set(review_refs)) != len(lines) or len(lines) > dispute_entry.limit:
            raise Problem('invalid_selection_count','candidate count outside limit',409)
        quantity = {item.candidate.review_reference:item.quantity for item in lines}
        if any(not 1 <= amount <= indexed[review_ref].daily_intake for review_ref,amount in quantity.items()) or any(
                not isfinite(pick.candidate.feature.value) for pick in lines):
            raise Problem('invalid_selection_quantity','out-of-range forecast or quantity',409)
        if self.settings.get('collective_amount') and sum(quantity.values()) > dispute_entry.demand.amount:
            raise Problem('invalid_selection_quantity','requested total exceeded',409)
        self.verify_evidence(plan_result,indexed)

    def verify_evidence(self, plan_result, indexed):
        identifiers = [line.candidate.review_reference for line in plan_result.lines]
        if not self.settings['citations']:
            return
        source_ids = []
        for span in plan_result.details.get('citations', ()):
            review_ref = span['identifier']
            review = indexed.get(review_ref)
            if review is None or review.billing_instructions[span['start']:span['end']] != span['quote']:
                raise Problem('citation_changed', 'citation no longer maps to its exact source', 409)
            source_ids.append(review_ref)
        if source_ids != identifiers:
            raise Problem('citation_missing', 'every answer must have the matching source span', 409)

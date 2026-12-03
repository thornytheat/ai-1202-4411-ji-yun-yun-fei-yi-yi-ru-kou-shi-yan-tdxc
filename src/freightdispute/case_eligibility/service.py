from dataclasses import asdict
from itertools import groupby

from ..storage import Problem, many
from .contracts import CaseEligibilityGate, CaseEligibilityReview
from .eligibility import prefilter


def compiled_gates(dispute_roster_rows):
    warnings = []
    parsed = []
    for position, dispute_roster_row in enumerate(many(dispute_roster_rows, 'rules'), 1):
        try:
            gate = CaseEligibilityGate.read(dispute_roster_row)
            if gate.kind == 'allow':
                parts = gate.subject.split(':')
                if len(parts) != 2 or not all(parts) or parts[0] == 'reader':
                    raise Problem('invalid_grant', 'grant subject must be principal:role')
            parsed.append(gate)
        except Problem as error:
            warnings.append({'row': position, 'reason': error.code})
    by_subject = lambda rule: (rule.kind, rule.selector, rule.subject, rule.reason)
    merged = []
    for _, group in groupby(sorted(parsed, key=lambda r: (*by_subject(r), r.intake_starts, r.intake_ends)), key=by_subject):
        ranges = iter(group)
        tariff_current = next(ranges)
        for item in ranges:
            if item.intake_starts <= tariff_current.intake_ends:
                tariff_current = CaseEligibilityGate(tariff_current.selector, tariff_current.subject, tariff_current.kind, tariff_current.intake_starts,
                               max(tariff_current.intake_ends, item.intake_ends), tariff_current.reason)
            else:
                merged.append(tariff_current)
                tariff_current = item
        merged.append(tariff_current)
    return merged, warnings


class CaseEligibilityRestrictions:
    def __init__(self, settings):
        self.settings = settings

    def update(self, dispute_roster_transaction, appeal_case_form):
        rules = appeal_case_form.get('rules')
        parsed, appeal_case_rejects = compiled_gates(rules)
        # An invalid replacement must never silently drop an active closure or ACL.
        if appeal_case_rejects:
            raise Problem('invalid_restrictions', f'invalid policy rows: {appeal_case_rejects}')
        dispute_roster_edition = dispute_roster_transaction.append('restrictions', appeal_case_form.get('expected_generation'), appeal_case_form.get('effective_at'),
                            [asdict(gate) for gate in parsed])
        return {'edition': dispute_roster_edition.marker, 'rules': len(parsed), 'rejected': appeal_case_rejects}

    def apply(self, dispute_roster_transaction, review_entries, dispute_entry_terms, dispute_entry_demand, at):
        dispute_roster_edition = dispute_roster_transaction.edition('restrictions', at=at)
        gates = tuple(CaseEligibilityGate(**rule) for rule in dispute_roster_edition.value or ())
        appeal_case_issued, appeal_case_rejects = prefilter(review_entries, gates, dispute_entry_terms, dispute_entry_demand, at, self.settings)
        return CaseEligibilityReview(appeal_case_issued, appeal_case_rejects, dispute_roster_edition.marker)

    def covers(self, dispute_roster_transaction, reviewer_principal, review_entries, at):
        from .eligibility import active_policy, blocked

        stored = dispute_roster_transaction.edition('restrictions', at=at)
        grants, suspended = active_policy(tuple(CaseEligibilityGate(**dispute_roster_row) for dispute_roster_row in stored.value or ()), at, reviewer_principal)
        return {review.review_reference for review in review_entries if review.intake_starts <= at < review.intake_ends and
                grants.intersection(review.customer_groups) and not blocked(review, suspended)}

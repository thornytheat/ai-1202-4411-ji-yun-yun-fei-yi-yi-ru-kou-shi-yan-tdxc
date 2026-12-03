from collections import Counter
from dataclasses import replace
from itertools import groupby
from math import log1p

from .contracts import BillingTrialsDecision, BillingTrialsLine


def ordered(review_candidates, penalty):
    return sorted(review_candidates, key=lambda item: (*penalty(item), -item.match.relevance, item.review_reference))


def allocate(review_candidates, limit, amount, reason):
    remaining = amount
    accepted = []
    for review_candidate in review_candidates:
        allocated = min(remaining, review_candidate.entry.daily_intake)
        if allocated > 0:
            accepted.append(BillingTrialsLine(review_candidate, allocated, reason))
            remaining -= allocated
        if remaining == 0 or len(accepted) == limit:
            break
    return tuple(accepted), remaining


def placed(office_records, limit, quantity, why):
    return tuple(BillingTrialsLine(item, quantity, why) for item in office_records[:limit])


def diversify(office_records, limit, per_group, attribute, penalty):
    remaining = list(office_records)
    used = Counter()
    appeal_case_issued = []
    while remaining and len(appeal_case_issued) < limit:
        valid = [item for item in remaining if used[getattr(item.entry, attribute)] < per_group]
        if not valid:
            break
        choice = min(valid, key=lambda c: (*penalty(c, used[getattr(c.entry, attribute)]),
                                           -c.match.relevance, c.review_reference))
        used[getattr(choice.entry, attribute)] += 1
        remaining.remove(choice)
        appeal_case_issued.append(choice)
    return appeal_case_issued, dict(used)


def plan(review_candidates, view, settings):
    if not review_candidates:
        return BillingTrialsDecision(reasons={'no_candidates': 1})
    return decide(review_candidates, view, settings)


variant_reason = 'charge_dispute_lane'


def variant_cost(item):
    return (item.feature.reason is not None, item.feature.value, -item.entry.parcel_limit)

def decide(review_candidates, view, settings):
    variant = view.control.get('variant', 'control')
    intended = [item for item in review_candidates if variant in item.entry.appeal_variants]
    reason = view.control.get('reason', 'no_active_experiment')
    if not intended and variant != 'control':
        variant, reason = 'control', 'variant_unavailable'
        intended = [item for item in review_candidates if 'control' in item.entry.appeal_variants]
    slots = ordered(intended, variant_cost)
    appeal_case = {'name': view.control.get('name'), 'variant': variant, 'reason': reason,
                'bucket': view.control.get('bucket'), 'diagnostics': view.control.get('diagnostics', {})}
    if not slots:
        return BillingTrialsDecision(status='no_safe_entry', reasons={'control_unavailable': 1}, details={'routing': appeal_case})
    return BillingTrialsDecision(placed(slots, 1, 1, variant_reason), 'routed', details={'routing': appeal_case})


def explain(plan, review_candidates, view):
    appeal_case_chosen = plan.details.get('routing',{})
    permitted = sum('control' in billing_result.entry.appeal_variants for billing_result in review_candidates)
    return {'decision_at':view.at,'available_control_lanes':permitted,'experiment_accepted':appeal_case_chosen.get('reason')=='assigned',
            'treatment_visible':any('treatment' in item.candidate.entry.appeal_variants for item in plan.lines)}

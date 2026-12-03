from collections import Counter, defaultdict

from ..charge_intent.contracts import fold


def active_policy(gates, at, reviewer):
    suspended = defaultdict(list)
    audience = {'public'}
    for gate in gates:
        if not gate.intake_starts <= at < gate.intake_ends:
            continue
        if gate.kind == 'allow':
            reviewer_principal, role = gate.subject.split(':', 1)
            if reviewer_principal == reviewer:
                audience.add(role)
        else:
            suspended[(gate.selector, gate.subject)].append(gate.reason)
    return audience, suspended


def blocked(review, policies):
    # Item-level documentation wins over location-wide restrictions in explanations.
    for review_name in ('identifier', 'source', 'district', 'category'):
        review_hits = policies.get((review_name, getattr(review, {'identifier': 'review_reference', 'district': 'clearing_region', 'category': 'billing_method'}.get(review_name, review_name))))
        if review_hits:
            return sorted(review_hits)[0]
    return None


def prefilter(review_entries, gates, dispute_entry_terms, dispute_entry_demand, at, settings):
    permissions, suspensions = active_policy(gates, at, dispute_entry_demand.actor)
    visible = {review_record.review_reference: review_record for review_record in review_entries if not permissions.isdisjoint(review_record.customer_groups)}
    policy_hold = {review_ref: blocked(review_record,suspensions) for review_ref,review_record in visible.items()}
    staged = {review_ref: rule for review_ref,rule in policy_hold.items() if rule}
    for review_ref in visible.keys() - staged.keys():
        review_record = visible[review_ref]
        denial = structural_reason(review_record,dispute_entry_demand,dispute_entry_terms,at)
        if not denial:
            denial = domain_reason(review_record,dispute_entry_demand,settings)
        if denial is not None:
            staged[review_ref] = denial
    return tuple(review_record for review_ref,review_record in visible.items() if review_ref not in staged), dict(sorted(Counter(staged.values()).items()))


def structural_reason(review, dispute_entry_demand, dispute_entry_terms, at):
    if not review.intake_starts <= at < review.intake_ends:
        return 'window_closed'
    if dispute_entry_demand.clearing_region and review.clearing_region != dispute_entry_demand.clearing_region:
        return 'district_mismatch'
    if dispute_entry_demand.billing_method and review.billing_method != dispute_entry_demand.billing_method:
        return 'category_mismatch'
    if review.daily_intake <= 0:
        return 'no_capacity'
    source = fold(' '.join((review.review_reference, review.appeal_title, review.billing_instructions, *review.appeal_variants)))
    if dispute_entry_terms.anchors and not all(anchor in source for anchor in dispute_entry_terms.anchors):
        return 'wrong_model'
    if any(term in source for term in dispute_entry_terms.excluded):
        return 'excluded_phrase'
    return None


def domain_reason(review, dispute_entry_demand, settings):
    if 'appeal_unavailable' in review.desk_flags:
        return 'desk_training_mode'
    if dispute_entry_demand.parcel_limit is not None and dispute_entry_demand.parcel_limit > review.parcel_limit:
        return 'parcel_review_limit'
    return None

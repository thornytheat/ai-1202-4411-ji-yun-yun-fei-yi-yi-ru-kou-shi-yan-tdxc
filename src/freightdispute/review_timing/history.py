from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, many
from .contracts import CURRENT, LEGACY, ReviewTimingFeature, ReviewTimingObservation


def reconcile(existing, supplied):
    from ..storage import fingerprint

    applied = {ReviewTimingObservation(**dispute_roster_row).unique_key: dispute_roster_row for dispute_roster_row in existing}
    fingerprints = defaultdict(dict)
    payloads = {}
    problems = []
    for line_no, source in enumerate(many(supplied, 'rows'), 1):
        try:
            review_clock_datum = ReviewTimingObservation.read(source)
        except Problem as error:
            problems.append({'row':line_no,'reason':error.code})
        else:
            item = asdict(review_clock_datum)
            checksum = fingerprint(item)
            review_ref = review_clock_datum.unique_key
            fingerprints[review_ref][line_no] = checksum
            payloads[(review_ref, checksum)] = item
    for review_ref, lines in fingerprints.items():
        hashes = set(lines.values())
        if review_ref in applied:
            hashes.add(fingerprint(applied[review_ref]))
        if len(hashes) == 1:
            applied[review_ref] = payloads[(review_ref, next(iter(hashes)))]
        else:
            problems.extend({'row':line_no,'reason':'conflicting_observation'} for line_no in lines)
    return [applied[identity] for identity in sorted(applied)], sorted(problems, key=lambda issue: issue['row'])


def normalized(dispute_roster_row, settings):
    if dispute_roster_row.schema == 2 and dispute_roster_row.unit == CURRENT:
        review_clock_value = dispute_roster_row.value
    elif dispute_roster_row.schema == 1 and dispute_roster_row.unit == LEGACY:
        review_clock_value = dispute_roster_row.value * settings['legacy_factor']
    else:
        return None
    if not 0 <= review_clock_value <= settings['signal_max']:
        return None
    return round(review_clock_value, 8)


def select(dispute_roster_history, at, review_clock_baseline, settings):
    fresh_count = 0
    known_count = 0
    published = []
    for signal in dispute_roster_history:
        if max(signal.sampled, signal.received) > at:
            continue
        known_count += 1
        if signal.sampled + settings['feature_ttl'] <= at:
            continue
        fresh_count += 1
        converted = normalized(signal, settings)
        if converted is not None:
            published.append((signal, converted))
    if published:
        return live_feature(published, at, settings)
    code = 'no_observation_as_of'
    if known_count:
        code = 'incompatible_schema' if fresh_count else 'expired_observation'
    return ReviewTimingFeature(review_clock_baseline, 'baseline', None, code)


def live_feature(usable, at, settings):
    by_origin = {}
    for review_clock_sample, review_clock_value in sorted(usable, key=lambda review_record: (review_record[0].sampled, review_record[0].received, review_record[0].schema)):
        by_origin[review_clock_sample.origin] = (review_clock_sample, review_clock_value)
    ordered = sorted(by_origin.values(), key=lambda item: item[1])
    dispute_roster_row, amount = ordered[max(0, (len(ordered) * settings['quantile_pct'] + 99) // 100 - 1)]
    return ReviewTimingFeature(amount, 'quantile', at - dispute_roster_row.sampled, None, ((dispute_roster_row.origin, dispute_roster_row.sampled),))


def partition_observations(dispute_roster_version, requested):
    """Bridge one edition to the current possible items and drop all unrelated histories."""
    review_candidates = {review.review_reference: [] for review in requested}
    for snapshot in dispute_roster_version.value or ():
        review_ref = snapshot['review_reference']
        if review_ref in review_candidates:
            review_candidates[review_ref].append(ReviewTimingObservation(**snapshot))
    return review_candidates


def selection_counts(review_clock_signals):
    active = {key: review_clock_feature for key, review_clock_feature in review_clock_signals.items() if review_clock_feature.reason is None}
    unavailable = [key for key in sorted(review_clock_signals) if key not in active]
    report = {'stale_review_prediction': unavailable}
    report['total_review_hours'] = round(sum(item.value for item in active.values()),6)
    delayed = [(reading.value,review_ref) for review_ref,reading in active.items() if reading.value>=4]
    delayed.sort(reverse=True)
    report['late_dispute_desks'] = [{'route':review_ref,'delay_hours':duration} for duration,review_ref in delayed]
    report['desk_count_with_wait_model'] = len(active)
    report['review_time_without_model'] = sum(item.value for item in review_clock_signals.values() if item.reason)
    return report


def freshness(review_clock_signals, horizon):
    updated = []
    near_expiry = []
    unsampled = []
    for reference, measurement in sorted(review_clock_signals.items()):
        if measurement.age is None:
            unsampled.append(reference)
            continue
        if measurement.age * 2 >= horizon:
            near_expiry.append(reference)
        else:
            updated.append(reference)
    return {'within_half_ttl': updated, 'older_readings': near_expiry, 'baseline_only': unsampled}

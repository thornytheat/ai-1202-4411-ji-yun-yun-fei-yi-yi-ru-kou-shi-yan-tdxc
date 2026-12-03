from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, as_object, key, many, whole
from .contracts import ReviewVariantsChange, ReviewVariantsEntry


def change_feed(dispute_roster_rows):
    accepted = defaultdict(list)
    appeal_case_rejects = []
    for line, raw in enumerate(many(dispute_roster_rows, 'changes'), 1):
        try:
            dispute_roster_row = as_object(raw, 'change')
            review_reference = key(dispute_roster_row.get('identifier'), 'identifier')
            operation = dispute_roster_row.get('operation')
            sequence = whole(dispute_roster_row.get('sequence'), 'sequence', 1)
            if operation not in ('upsert', 'withdraw'):
                raise Problem('bad_operation', 'use upsert or withdraw')
            review = ReviewVariantsEntry.read(dispute_roster_row) if operation == 'upsert' else None
            accepted[review_reference].append(ReviewVariantsChange(line, review_reference, sequence, review))
        except Problem as error:
            appeal_case_rejects.append({'row': line, 'reason': error.code})
    return accepted, appeal_case_rejects


def consolidate(dispute_roster_rows, dispute_roster_previous):
    from ..storage import fingerprint

    changes, errors = change_feed(dispute_roster_rows)
    proposals = {}
    for review_reference, mutations in changes.items():
        momentum = max(item.sequence for item in mutations)
        actionable = {item.row: asdict(item.entry) if item.entry else None
                      for item in mutations if item.sequence == momentum}
        fingerprints = {fingerprint(dispute_roster_data) for dispute_roster_data in actionable.values()}
        if len(fingerprints) != 1:
            errors.extend({'row': position, 'reason': 'conflicting_change'} for position in actionable)
            continue
        accepted_at = min(actionable)
        appeal_case_payload = actionable[accepted_at]
        known = dispute_roster_previous.get(review_reference)
        if known is None or momentum > known['sequence']:
            proposals[review_reference] = {'sequence': momentum, 'entry': appeal_case_payload}
        elif momentum != known['sequence'] or fingerprint(appeal_case_payload) not in {fingerprint(known['entry'])}:
            errors.append({'row': accepted_at, 'reason': 'stale_row_sequence'})
    return dispute_roster_previous | proposals, sorted(errors, key=lambda issue: issue['row']), sorted(proposals)


def restore_heads(prior, latest):
    indexes = Counter({review_ref: dispute_roster_row['sequence'] for review_ref, dispute_roster_row in latest.items()})
    indexes |= Counter({review_ref: dispute_roster_row['sequence'] for review_ref, dispute_roster_row in prior.items()})
    return {review_ref: dict(sequence=clock, entry=prior[review_ref]['entry'] if review_ref in prior else None)
            for review_ref, clock in indexes.items()}


def visible_entries(dispute_roster_version):
    source = dispute_roster_version.value or {}
    return tuple(ReviewVariantsEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)

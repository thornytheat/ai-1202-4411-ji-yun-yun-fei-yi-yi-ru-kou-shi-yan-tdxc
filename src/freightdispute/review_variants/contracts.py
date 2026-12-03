from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole

MEASURE = 'parcel_count'


def words(dispute_roster_row, field, default=None):
    supplied = dispute_roster_row.get(field, [] if default is None else default)
    return tuple(sorted({key(review_clock_value, field) for review_clock_value in many(supplied, field, 64)}))


@dataclass(frozen=True)
class ReviewVariantsEntry:
    review_reference: str
    appeal_title: str
    billing_instructions: str
    source: str
    clearing_region: str
    billing_method: str
    appeal_variants: tuple[str, ...]
    customer_groups: tuple[str, ...]
    intake_starts: int
    intake_ends: int
    daily_intake: int
    parcel_limit: float
    assumed_delay_hours: float
    review_grade: float
    desk_flags: tuple[str, ...]
    clearing_partner: str

    @classmethod
    def read(cls, raw):
        dispute_roster_row = as_object(raw, 'catalog entry')
        opens = whole(dispute_roster_row.get('opens'), 'opens')
        closes = whole(dispute_roster_row.get('closes'), 'closes')
        if closes <= opens:
            raise Problem('invalid_window', 'entry closes must be after opens')
        return cls(
            review_reference=key(dispute_roster_row.get('identifier'), 'identifier'), appeal_title=key(dispute_roster_row.get('title'), 'title', 240),
            billing_instructions=key(dispute_roster_row.get('detail'), 'detail', 3000), source=key(dispute_roster_row.get('source'), 'source'),
            clearing_region=key(dispute_roster_row.get('district'), 'district'), billing_method=key(dispute_roster_row.get('category'), 'category'),
            appeal_variants=words(dispute_roster_row, 'tags'), customer_groups=words(dispute_roster_row, 'audience', ['public']),
            intake_starts=opens, intake_ends=closes, daily_intake=whole(dispute_roster_row.get('capacity'), 'capacity', 0, 1_000_000),
            parcel_limit=number(dispute_roster_row.get(MEASURE), MEASURE), assumed_delay_hours=number(dispute_roster_row.get('fallback'), 'fallback'),
            review_grade=number(dispute_roster_row.get('quality'), 'quality', 0.0, 1.0), desk_flags=words(dispute_roster_row, 'flags'),
            clearing_partner=key(dispute_roster_row.get('partner', dispute_roster_row.get('source')), 'partner'),
        )

    @classmethod
    def from_snapshot(cls, dispute_roster_row):
        return cls(**(dispute_roster_row | {field: tuple(dispute_roster_row[field]) for field in ('appeal_variants', 'customer_groups', 'desk_flags')}))


@dataclass(frozen=True)
class ReviewVariantsChange:
    row: int
    review_reference: str
    sequence: int
    entry: ReviewVariantsEntry | None

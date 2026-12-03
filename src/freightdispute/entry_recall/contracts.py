from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class EntryRecallMatch:
    review_reference: str
    strengths: tuple[tuple[str, float], ...]
    relevance: float
    coverage: float

    def describe(self):
        return {'relevance': round(self.relevance, 8), 'coverage': round(self.coverage, 6),
                'channels': {review_name: round(review_clock_value, 6) for review_name, review_clock_value in self.strengths}}


@dataclass(frozen=True)
class EntryRecallRetrieval:
    matches: tuple[EntryRecallMatch, ...]
    context_key: str
    channels: dict[str, int]
    reason: str | None
    diagnostics: dict = field(default_factory=dict)


def valid_scores(scores, parcel_allowance_permitted):
    return {review_reference: review_clock_value for review_reference, review_clock_value in scores.items() if review_reference in parcel_allowance_permitted
            and isfinite(review_clock_value) and review_clock_value > 0}

from dataclasses import dataclass, field


@dataclass(frozen=True)
class BillingTrialsCandidate:
    entry: object
    match: object
    feature: object

    @property
    def review_reference(self):
        return self.entry.review_reference


@dataclass(frozen=True)
class BillingTrialsLine:
    candidate: BillingTrialsCandidate
    quantity: int
    reason: str

    def describe(self):
        review_record = self.candidate.entry
        return {'identifier': review_record.review_reference, 'title': review_record.appeal_title, 'source': review_record.source,
                'district': review_record.clearing_region, 'category': review_record.billing_method, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': review_record.daily_intake, 'parcel_count': review_record.parcel_limit,
                'until': review_record.intake_ends, 'signals': self.candidate.feature.describe(),
                'retrieval': self.candidate.match.describe()}


@dataclass(frozen=True)
class BillingTrialsDecision:
    lines: tuple[BillingTrialsLine, ...] = ()
    status: str = 'no_match'
    reasons: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def describe(self):
        return {'status': self.status, 'items': [line.describe() for line in self.lines],
                'reason_counts': self.reasons, **self.details}


@dataclass(frozen=True)
class BillingTrialsDecisionInput:
    query: object
    demand: object
    at: int
    limit: int
    subject: str
    as_of_receipt: str
    events: tuple[dict, ...]
    control: dict

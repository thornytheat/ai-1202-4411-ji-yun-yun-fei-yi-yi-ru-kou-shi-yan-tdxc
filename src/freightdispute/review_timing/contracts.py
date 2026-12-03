from dataclasses import dataclass

from ..storage import Problem, as_object, key, number, whole

LABEL = 'delay_hours'
CURRENT = 'h'
LEGACY = 'min'


@dataclass(frozen=True)
class ReviewTimingObservation:
    review_reference: str
    sampled: int
    received: int
    schema: int
    unit: str
    value: float
    origin: str

    @classmethod
    def read(cls, raw):
        dispute_roster_row = as_object(raw, 'observation')
        if dispute_roster_row.get('field') != LABEL:
            raise Problem('unknown_feature', LABEL)
        sampled = whole(dispute_roster_row.get('sampled'), 'sampled')
        received = whole(dispute_roster_row.get('received'), 'received')
        if received < sampled:
            raise Problem('observation_clock_order', 'received before sampling')
        unit = key(dispute_roster_row.get('unit'), 'unit')
        schema = whole(dispute_roster_row.get('schema'), 'schema', 1, 100)
        review_clock_value = number(dispute_roster_row.get('value'), 'value')
        return cls(key(dispute_roster_row.get('identifier'), 'identifier'), sampled, received,
                   schema, unit, review_clock_value, key(dispute_roster_row.get('origin'), 'origin'))

    @property
    def unique_key(self):
        return self.review_reference, self.sampled, self.received, self.schema, self.origin


@dataclass(frozen=True)
class ReviewTimingFeature:
    value: float
    source: str
    age: int | None
    reason: str | None
    observations: tuple[tuple[str, int], ...] = ()

    def describe(self):
        return {'field': LABEL, 'value': self.value, 'unit': CURRENT, 'source': self.source,
                'age': self.age, 'reason': self.reason, 'observations': self.observations}

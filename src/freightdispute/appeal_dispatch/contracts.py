from dataclasses import dataclass

from ..storage import Problem, as_object, key


@dataclass(frozen=True)
class AppealDispatchAction:
    action_id: str
    request_id: str
    kind: str
    item_id: str
    note: str | None

    @classmethod
    def read(cls, appeal_case_payload):
        dispute_roster_row = as_object(appeal_case_payload, 'feedback')
        description = key(dispute_roster_row['note'], 'note', 400) if dispute_roster_row.get('note') else None
        kind = key(dispute_roster_row.get('kind'), 'kind')
        item = dispute_roster_row.get('item_id')
        return cls(key(dispute_roster_row.get('action_id'), 'action_id'), key(dispute_roster_row.get('request_id'), 'request_id'),
                   kind, key(item, 'item_id') if item is not None else '', description)


@dataclass(frozen=True)
class AppealDispatchBinding:
    decision_versions: dict
    live_versions: dict
    retrieval_key: str

    def outdated(self, review_clock_observed):
        return sorted(section for section, expected in self.live_versions.items() if review_clock_observed.get(section) != expected)

    def describe(self):
        return {'query_editions': self.decision_versions, 'live_editions': self.live_versions,
                'retrieval_key': self.retrieval_key}

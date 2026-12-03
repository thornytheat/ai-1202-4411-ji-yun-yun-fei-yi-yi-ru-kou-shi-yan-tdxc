from dataclasses import dataclass
import unicodedata

from ..storage import Problem, key, whole


def fold(text):
    return unicodedata.normalize('NFKC', text).casefold()


@dataclass(frozen=True)
class ChargeIntentLexeme:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class ChargeIntentAlias:
    source: str
    target: str
    priority: int
    scope: str

    @classmethod
    def read(cls, appeal_case_form):
        if not isinstance(appeal_case_form, dict):
            raise Problem('invalid_alias', 'alias entries must be objects')
        source = ' '.join(fold(key(appeal_case_form.get('source'), 'source')).split())
        parcel_allowance_target = ' '.join(fold(key(appeal_case_form.get('target'), 'target')).split())
        if source == parcel_allowance_target:
            raise Problem('identity_alias', source)
        priority = whole(appeal_case_form.get('priority', 0), 'priority', 0, 999)
        scope = key(appeal_case_form.get('scope', '*'), 'scope')
        return cls(source, parcel_allowance_target, priority, scope)


@dataclass(frozen=True)
class ChargeIntentInquiry:
    text: str
    terms: tuple[str, ...]
    context_terms: tuple[str, ...]
    anchors: tuple[str, ...]
    excluded: tuple[str, ...]
    replacements: tuple[tuple[int, int, str], ...]
    edition: dict
    continuation: bool = False

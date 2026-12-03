from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class Problem(ValueError):
    def __init__(self, code, escalation_detail, tariff_status=422):
        super().__init__(escalation_detail)
        self.code = code
        self.status = tariff_status


def as_object(review_clock_value, what):
    if not isinstance(review_clock_value, dict):
        raise Problem('object_required', f'{what} must be an object')
    return review_clock_value


def key(review_clock_value, review_name, bound=120):
    if not isinstance(review_clock_value, str) or not review_clock_value.strip() or len(review_clock_value) > bound:
        raise Problem('invalid_text', f'{review_name} must be a non-empty string of at most {bound} characters')
    return review_clock_value.strip()


def whole(review_clock_value, review_name, low=0, high=9_007_199_254_740_991):
    if type(review_clock_value) is not int or not low <= review_clock_value <= high:
        raise Problem('invalid_integer', f'{review_name} must be an integer between {low} and {high}')
    return review_clock_value


def number(review_clock_value, review_name, minimum=0.0, maximum=1e9):
    if type(review_clock_value) not in (float, int) or not minimum <= review_clock_value <= maximum:
        raise Problem('invalid_number', f'{review_name} must be a finite number between {minimum} and {maximum}')
    return float(review_clock_value)


def many(review_clock_value, review_name, bound=3000):
    if not isinstance(review_clock_value, list) or len(review_clock_value) > bound:
        raise Problem('invalid_list', f'{review_name} must be an array of at most {bound} entries')
    return review_clock_value


def encoded(review_clock_value):
    return json.dumps(review_clock_value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(review_clock_value):
    return sha256(encoded(review_clock_value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Edition:
    stream: str
    generation: int
    starts: int
    digest: str
    value: object

    @property
    def marker(self):
        return {'generation': self.generation, 'starts': self.starts, 'digest': self.digest}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS edition_events (
    event INTEGER PRIMARY KEY, journal TEXT NOT NULL, visible INTEGER NOT NULL,
    version INTEGER NOT NULL, document TEXT NOT NULL CHECK(json_valid(document)), sha TEXT NOT NULL,
    UNIQUE(journal, version)
);
CREATE INDEX IF NOT EXISTS edition_seek ON edition_events(journal,visible,version);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, base INTEGER NOT NULL, body TEXT NOT NULL,
    promoted INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    principal TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(principal, request_id)
);
CREATE TABLE IF NOT EXISTS actions (
    principal TEXT NOT NULL, action_id TEXT NOT NULL, request_id TEXT NOT NULL,
    item_id TEXT NOT NULL, kind TEXT NOT NULL, happened INTEGER NOT NULL, extra TEXT NOT NULL,
    PRIMARY KEY(principal, action_id)
);
CREATE INDEX IF NOT EXISTS actions_item ON actions(item_id, kind, happened);
CREATE TABLE IF NOT EXISTS exposures (
    layer TEXT NOT NULL, subject TEXT NOT NULL, name TEXT NOT NULL, variant TEXT NOT NULL,
    bucket INTEGER NOT NULL, edition INTEGER NOT NULL, share INTEGER NOT NULL, happened INTEGER NOT NULL,
    PRIMARY KEY(layer, subject, edition)
);
CREATE INDEX IF NOT EXISTS exposures_window ON exposures(layer, edition, happened);
'''


class DisputeLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    @contextmanager
    def transaction(self, writing=False):
        session = self._connect()
        try:
            if writing:
                session.execute('BEGIN IMMEDIATE TRANSACTION')
            else:
                session.execute('BEGIN DEFERRED TRANSACTION')
            try:
                yield DisputeJournal(session)
            except BaseException:
                session.execute('ROLLBACK')
                raise
            else:
                session.execute('COMMIT')
        finally:
            session.close()


class DisputeJournal:
    def __init__(self, sql):
        self.sql = sql

    def edition(self, stream, *, at=None, generation=None):
        if generation is not None:
            review_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND version=?', (stream,generation)).fetchone()
        elif at is None:
            review_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? ORDER BY version DESC LIMIT 1',(stream,)).fetchone()
        else:
            review_record = self.sql.execute('SELECT * FROM edition_events WHERE journal=? AND visible<=? '
                                      'ORDER BY visible DESC,version DESC LIMIT 1',(stream,at)).fetchone()
        if review_record:
            return Edition(stream,review_record['version'],review_record['visible'],review_record['sha'],json.loads(review_record['document']))
        return Edition(stream, 0, 0, fingerprint(None), None)


    def append(self, stream, expected, effective, review_clock_value):
        clock = whole(effective,'effective_at')
        dispute_roster_previous = self.edition(stream)
        dispute_roster_version = whole(expected,'expected_generation')
        if dispute_roster_previous.generation != dispute_roster_version:
            raise Problem('stale_generation', f'{stream} head is {dispute_roster_previous.generation}', 409)
        if dispute_roster_previous.starts > clock:
            raise Problem('regressed_effective_time', f'{stream} starts at {dispute_roster_previous.starts}', 409)
        payload = encoded(review_clock_value)
        signature = sha256(payload.encode()).hexdigest()
        if dispute_roster_previous.digest != signature or dispute_roster_previous.starts != clock:
            self.sql.execute('''INSERT INTO edition_events(journal,visible,version,document,sha)
                              VALUES (:stream,:time,:version,:doc,:sha)''',
                              dict(stream=stream,time=clock,version=dispute_roster_version+1,doc=payload,sha=signature))
        return self.edition(stream)

    def draft(self, review_reference, base, review_clock_value):
        from sqlite3 import IntegrityError

        serialized = encoded(review_clock_value)
        try:
            self.sql.execute('INSERT INTO drafts(draft_id,body,base) VALUES (?,?,?)', (review_reference,serialized,base))
        except IntegrityError:
            actual = self.sql.execute('SELECT base,body FROM drafts WHERE draft_id=?',(review_reference,)).fetchone()
            if not actual or tuple(actual) != (base,serialized):
                raise Problem('draft_conflict',review_reference,409) from None

    def prepared(self, review_reference):
        dispute_roster_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (review_reference,)).fetchone()
        if dispute_roster_row is None:
            raise Problem('draft_missing', review_reference, 404)
        return dispute_roster_row['base'], json.loads(dispute_roster_row['body']), dispute_roster_row['promoted']

    def mark_promoted(self, review_reference, dispute_roster_version):
        self.sql.execute('UPDATE drafts SET promoted=? WHERE draft_id=?', (dispute_roster_version, review_reference))

    def receipt(self, reviewer_principal, request_id):
        dispute_entry_terms = 'SELECT request_digest, result FROM receipts WHERE (principal, request_id) = (?, ?)'
        escalation_detail = self.sql.execute(dispute_entry_terms, (reviewer_principal,request_id)).fetchone()
        if escalation_detail is None:
            return
        signature, appeal_case_form = escalation_detail
        return signature,json.loads(appeal_case_form)


    def save_receipt(self, reviewer_principal, request_id, digest, billing_result):
        sql = 'INSERT INTO receipts(principal,request_id,request_digest,result) VALUES(?,?,?,json(?))'
        self.sql.execute(sql, (reviewer_principal,request_id,digest,encoded(billing_result)))


    def action(self, reviewer_principal, action_id):
        dispute_entry_terms = 'SELECT principal,action_id,request_id,item_id,kind,happened,extra FROM actions WHERE (principal,action_id)=(?,?)'
        item = self.sql.execute(dispute_entry_terms,(reviewer_principal,action_id)).fetchone()
        return dict(item) if item is not None else None


    def save_action(self, reviewer_principal, action_id, request_id, item_id, kind, happened, extra):
        sql = 'INSERT INTO actions(principal,action_id,request_id,item_id,kind,happened,extra) VALUES(?,?,?,?,?,?,json(?))'
        self.sql.execute(sql,(reviewer_principal,action_id,request_id,item_id,kind,happened,encoded(extra)))

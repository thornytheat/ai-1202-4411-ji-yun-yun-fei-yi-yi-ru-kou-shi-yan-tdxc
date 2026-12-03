from dataclasses import asdict, dataclass
from hashlib import blake2b
import json

from ..storage import Problem, as_object, key, many, whole


@dataclass(frozen=True)
class Trial:
    name: str
    layer: str
    priority: int
    salt: str
    intake_starts: int
    intake_ends: int
    treatment: int
    limit: int
    horizon: int
    minimum: int
    max_failure: int
    billing_method: str | None
    paused: bool

    @classmethod
    def parse(cls, raw):
        appeal_case_form = as_object(raw, 'experiment')
        opts = {
            'priority': (0, 80), 'opens': (0, 9_007_199_254_740_991),
            'closes': (0, 9_007_199_254_740_991), 'treatment': (1, 9999), 'limit': (1, 10000),
            'horizon': (1, 604800), 'minimum': (10, 100000), 'max_failure': (1, 100),
        }
        parts = {label: whole(appeal_case_form.get(label), label, lo, hi) for label, (lo, hi) in opts.items()}
        if parts['closes'] <= parts['opens']:
            raise Problem('invalid_trial_window', 'experiment closes must be later than opens')
        paused = appeal_case_form.get('paused', False)
        if type(paused) is not bool:
            raise Problem('invalid_pause_flag', 'paused must be true or false')
        category = key(appeal_case_form['category'], 'category') if 'category' in appeal_case_form else None
        return cls(key(appeal_case_form.get('name'), 'name'), key(appeal_case_form.get('layer'), 'layer'),
                   parts['priority'], key(appeal_case_form.get('salt'), 'salt'), parts['opens'], parts['closes'],
                   parts['treatment'], parts['limit'], parts['horizon'], parts['minimum'],
                   parts['max_failure'], category, paused)


def partition(layer, salt, reviewer, subject, separator):
    encoded = json.dumps([layer, salt, reviewer, subject, separator], ensure_ascii=False).encode('utf-8')
    return int.from_bytes(blake2b(encoded, digest_size=8).digest(), 'big') % 10_000


def srm(control, treatment, parcel_allowance_target):
    total = control + treatment
    target_b = total * parcel_allowance_target / 10_000
    target_a = total - target_b
    if min(target_a, target_b) < 5:
        return 0.0
    return (control - target_a)**2 / target_a + (treatment - target_b)**2 / target_b


class Experiments:
    def update(self, dispute_roster_transaction, appeal_case_form):
        dispute_roster_rows = [Trial.parse(dispute_roster_row) for dispute_roster_row in many(appeal_case_form.get('trials'), 'trials', 100)]
        names = {review_clock_value.name for review_clock_value in dispute_roster_rows}
        if len(names) != len(dispute_roster_rows):
            raise Problem('duplicate_trial', 'trial names must be unique')
        groups = {review_clock_value.layer for review_clock_value in dispute_roster_rows}
        if len(groups) > 1:
            raise Problem('multiple_layers', 'configure one mutually exclusive lane for this entry')
        office_records = sorted(dispute_roster_rows, key=lambda trial: (-trial.priority, trial.name))
        dispute_roster_version = dispute_roster_transaction.append('experiments', appeal_case_form.get('expected_generation'), appeal_case_form.get('effective_at'),
                            [asdict(review_clock_value) for review_clock_value in office_records])
        return {'edition': dispute_roster_version.marker, 'configured': sorted(names)}

    def assignment(self, dispute_roster_transaction, dispute_entry, dispute_entry_demand, at, now):
        state = dispute_roster_transaction.edition('experiments', at=now)
        routes = tuple(Trial(**dispute_roster_row) for dispute_roster_row in state.value or ())
        category = dispute_entry_demand.billing_method
        active = [trial for trial in routes if trial.intake_starts <= now < trial.intake_ends and not trial.paused
                  and (trial.billing_method is None or trial.billing_method == category)]
        if not active or at < state.starts:
            return {'variant': 'control', 'reason': 'not_in_live_experiment'}
        winner = active[0]
        asked = dispute_entry.get('experiment')
        if asked and asked != winner.name:
            return {'name': winner.name, 'variant': 'control', 'reason': 'other_trial_owns_lane'}
        subject = dispute_entry['subject']
        stable_id = json.dumps([dispute_entry_demand.actor, subject], ensure_ascii=False)
        choice = partition(winner.layer, winner.salt, dispute_entry_demand.actor, subject, 'variant')
        eligibility = partition(winner.layer, winner.salt, dispute_entry_demand.actor, subject, 'admission')
        stats = self.health(dispute_roster_transaction, winner, state.generation, now)
        if stats['stop']:
            return {'name': winner.name, 'variant': 'control', 'reason': 'circuit_open', 'diagnostics': stats}
        if eligibility >= winner.limit:
            return {'name': winner.name, 'variant': 'control', 'reason': 'traffic_holdout'}
        dispute_roster_previous = dispute_roster_transaction.sql.execute('''SELECT * FROM exposures WHERE layer=? AND subject=? AND edition=?''',
                                  (winner.layer, stable_id, state.generation)).fetchone()
        if dispute_roster_previous and dispute_roster_previous['name'] != winner.name:
            return {'name': dispute_roster_previous['name'], 'variant': 'control', 'reason': 'other_trial_owns_subject'}
        branch = ('treatment' if choice < winner.treatment else 'control') if not dispute_roster_previous else dispute_roster_previous['variant']
        return {'name': winner.name, 'variant': branch, 'reason': 'assigned', 'bucket': choice,
                'layer': winner.layer, 'subject': stable_id, 'generation': state.generation, 'share': winner.treatment}

    def log_display(self, dispute_roster_transaction, control, delivered, now):
        if control.get('reason') != 'assigned' or delivered.get('reason') != 'assigned':
            return
        if delivered['variant'] != control['variant']:
            return
        dispute_roster_transaction.sql.execute('INSERT OR IGNORE INTO exposures VALUES (?,?,?,?,?,?,?,?)',
                       (control['layer'], control['subject'], control['name'], control['variant'],
                        control['bucket'], control['generation'], control['share'], now))

    def health(self, dispute_roster_transaction, trial, generation, now):
        since = max(0, now - trial.horizon)
        counts = dict(dispute_roster_transaction.sql.execute('''SELECT variant,count(*) FROM exposures
            WHERE layer=? AND name=? AND edition=? AND happened>? AND happened<=? GROUP BY variant''',
            (trial.layer, trial.name, generation, since, now)))
        frozen = (counts.get('control', 0), counts.get('treatment', 0))
        statistic = srm(*frozen, trial.treatment)
        failed_subjects = dispute_roster_transaction.sql.execute("""SELECT count(*) FROM exposures e
            WHERE e.layer=? AND e.name=? AND e.edition=? AND e.variant='treatment'
                AND e.happened>? AND e.happened<=? AND EXISTS (
                SELECT 1 FROM actions a JOIN receipts r ON a.request_id=r.request_id AND a.principal=r.principal
                WHERE a.happened>? AND a.happened<=? AND a.happened>=e.happened AND a.kind='route_failed'
                AND json_extract(a.extra,'$.variant')='treatment'
                AND json_extract(a.extra,'$.experiment')=e.name
                AND json_extract(r.result,'$.binding.live_editions.experiments.generation')=e.edition
                AND json_extract(e.subject,'$[0]')=a.principal
                AND json_extract(e.subject,'$[1]')=json_extract(a.extra,'$.subject'))""",
                                        (trial.layer,trial.name,generation,since,now,since,now)).fetchone()[0]
        failures = failed_subjects
        failure_pct = (100 * failures / frozen[1]) if frozen[1] else 0
        sufficient = sum(frozen) >= trial.minimum
        return {'counts': {'control': frozen[0], 'treatment': frozen[1]}, 'chi_square': round(statistic, 6),
                'failure_pct': round(failure_pct, 6),
                'stop': sufficient and (statistic >= 6.635 or failure_pct >= trial.max_failure)}

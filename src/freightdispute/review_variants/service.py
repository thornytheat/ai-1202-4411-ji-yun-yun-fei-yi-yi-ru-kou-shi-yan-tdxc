from ..read_catalog import SnapshotReaders
from ..storage import Problem, key, whole
from .changes import consolidate, restore_heads, visible_entries


class ReviewVariantsCatalog:
    def __init__(self):
        self.snapshots = SnapshotReaders(visible_entries)

    def stage(self, dispute_roster_transaction, appeal_case_form):
        batch = key(appeal_case_form.get('draft'),'draft')
        cursor = whole(appeal_case_form.get('expected_generation'),'expected_generation')
        live = dispute_roster_transaction.edition('catalog')
        base = live if live.generation == cursor else dispute_roster_transaction.edition('catalog',generation=cursor)
        if cursor and not base.generation:
            raise Problem('unknown_generation',str(cursor),404)
        if live.generation != cursor:
            exists = dispute_roster_transaction.sql.execute('SELECT 1 FROM drafts WHERE draft_id=?',(batch,)).fetchone()
            if not exists:
                raise Problem('stale_generation',f'catalog head is {live.generation}',409)
        amended, refused, good = consolidate(appeal_case_form.get('changes'),base.value or {})
        dispute_roster_transaction.draft(batch,cursor,{'snapshot':amended,'updates':good,'refused':refused})
        return {'draft':batch,'base':cursor,'updated':good,'rejected':refused}

    def publish(self, dispute_roster_transaction, appeal_case_form):
        review_ref = key(appeal_case_form.get('draft'),'draft')
        valid_from = whole(appeal_case_form.get('effective_at'),'effective_at')
        baseline, queued, confirmed = dispute_roster_transaction.prepared(review_ref)
        if confirmed is not None:
            committed = dispute_roster_transaction.edition('catalog',generation=confirmed)
            same_schedule = committed.starts == valid_from
            if not same_schedule:
                raise Problem('publication_conflict',review_ref,409)
            return {'draft':review_ref,'edition':committed.marker}
        changes = queued['updates']
        if len(changes) == 0:
            raise Problem('no_catalog_changes','catalog checkpoint must advance to publish',409)
        stamped = dispute_roster_transaction.append('catalog',baseline,valid_from,queued['snapshot'])
        dispute_roster_transaction.mark_promoted(review_ref,stamped.generation)
        return {'draft':review_ref,'edition':stamped.marker}

    def restore(self, dispute_roster_transaction, appeal_case_form):
        desired = whole(appeal_case_form.get('target_generation'), 'target_generation', 1)
        baseline = dispute_roster_transaction.edition('catalog', generation=desired)
        if baseline.generation == 0:
            raise Problem('unknown_generation', str(desired), 404)
        latest = dispute_roster_transaction.edition('catalog')
        head = restore_heads(baseline.value, latest.value)
        dispute_roster_edition = dispute_roster_transaction.append('catalog', appeal_case_form.get('expected_generation'), appeal_case_form.get('effective_at'), head)
        return {'restored_from': desired, 'edition': dispute_roster_edition.marker}

    def at(self, dispute_roster_transaction, at):
        dispute_roster_version = dispute_roster_transaction.edition('catalog', at=at)
        return dispute_roster_version.marker, self.snapshots.load(dispute_roster_version)

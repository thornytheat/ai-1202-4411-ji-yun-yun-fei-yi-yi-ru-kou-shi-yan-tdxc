from .history import freshness, partition_observations, reconcile, select, selection_counts


class ReviewTimingObservations:
    def __init__(self, settings):
        self.settings = settings

    def append(self, dispute_roster_transaction, appeal_case_form):
        latest = dispute_roster_transaction.edition('observations')
        dispute_roster_rows, appeal_case_rejects = reconcile(latest.value or (), appeal_case_form.get('rows'))
        actual = dispute_roster_transaction.append('observations', appeal_case_form.get('expected_generation'), appeal_case_form.get('effective_at'), dispute_roster_rows)
        return {'edition': actual.marker, 'stored': len(dispute_roster_rows), 'rejected': appeal_case_rejects}

    def at(self, dispute_roster_transaction, review_entries, as_of):
        dispute_roster_edition = dispute_roster_transaction.edition('observations',at=as_of)
        baselines = dict((item.review_reference,item.assumed_delay_hours) for item in review_entries)
        available = partition_observations(dispute_roster_edition,review_entries)
        results = dict((review_ref,select(available[review_ref],as_of,default,self.settings)) for review_ref,default in baselines.items())
        return dispute_roster_edition.marker, results

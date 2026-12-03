from ..storage import fingerprint
from .contracts import EntryRecallMatch, EntryRecallRetrieval
from .matching import channel_counts, fractions, fused, hit_spans, inspect, lexical, prepared, secondary


class EntryRecallFinder:
    def __init__(self, settings):
        self.settings = settings

    def search(self, dispute_entry_terms, review_entries, versions):
        # The key describes the filtered index, not any hidden documents or other requests.
        cue = tuple(dict.fromkeys((*dispute_entry_terms.terms, *dispute_entry_terms.context_terms)))
        support = [review.review_reference for review in review_entries]
        context = fingerprint({'query': cue, 'index_inputs': versions, 'eligible': sorted(support)})
        if not review_entries:
            return EntryRecallRetrieval((), context, {}, 'all_candidates_filtered')
        postings, lengths = prepared(tuple(review_entries), fingerprint(versions))
        phrase = lexical(postings, lengths, cue)
        extra = secondary(dispute_entry_terms, review_entries, cue)
        head = self.settings['per_channel']
        channels = {'terms': phrase, 'dispatch_tags': extra}
        if dispute_entry_terms.context_terms and not set(dispute_entry_terms.context_terms) <= set(dispute_entry_terms.terms):
            channels['prior_turn'] = lexical(postings, lengths, dispute_entry_terms.context_terms)
        return self.combine(channels, set(support), (postings,lengths), cue, context, head, dispute_entry_terms, review_entries)

    def combine(self, channels, parcel_allowance_permitted, index, cue, context, head, dispute_entry_terms, review_entries):
        dispute_roster_rows = fused(channels, parcel_allowance_permitted, self.settings['rrf_floor'], head)
        portion = fractions(index[0], cue, dispute_roster_rows)
        picks = []
        for review_reference, values in dispute_roster_rows.items():
            relevance = sum(values[channel] * self.settings['weights'].get(channel, 1.0) for channel in values)
            picks.append(EntryRecallMatch(review_reference, tuple(sorted(values.items())), relevance, portion.get(review_reference, 0.0)))
        picks.sort(key=lambda item: (-item.relevance, -item.coverage, item.review_reference))
        appeal_case_issued = tuple(picks[:self.settings['candidate_limit']])
        counts = channel_counts(dispute_roster_rows, channels)
        return EntryRecallRetrieval(appeal_case_issued, context, counts, None if appeal_case_issued else 'no_relevant_terms',
                         inspect(dispute_entry_terms,index,appeal_case_issued,review_entries) | {'title_matches':hit_spans(review_entries,appeal_case_issued,cue)})

from collections import Counter, defaultdict
from math import log1p

from ..charge_intent.contracts import fold
from ..charge_intent.service import token_values


def reversed_fields(review_entries):
    dispute_roster_rows = []
    for appeal_case_form in review_entries:
        text = [*token_values(appeal_case_form.billing_instructions), *token_values(appeal_case_form.appeal_title), *token_values(appeal_case_form.appeal_title)]
        for label in appeal_case_form.appeal_variants:
            text.extend(token_values(label))
        dispute_roster_rows.append((appeal_case_form.review_reference, Counter(text)))
    dictionary = defaultdict(dict)
    for docid, frequencies in dispute_roster_rows:
        for word, n in frequencies.items():
            dictionary[word][docid] = n
    return dictionary, {docid: frequencies.total() for docid, frequencies in dispute_roster_rows}


def lexical(postings, lengths, terms):
    from math import log

    volume = len(lengths)
    if not volume or not sum(lengths.values()):
        return {}
    center = sum(lengths.values()) / volume
    hits = defaultdict(float)
    for word in sorted(set(terms)):
        encountered = postings.get(word, {})
        rarity = log((volume + 1) / (len(encountered) + 0.5))
        for appeal_case_form, frequency in encountered.items():
            pivot = 0.65 + 0.35 * lengths[appeal_case_form] / center
            adjusted = frequency / pivot + .5
            hits[appeal_case_form] += rarity * 2.2 * adjusted / (1.2 + adjusted)
    return hits


def fractions(postings, terms, identifiers):
    term_set = set(terms)
    if not term_set:
        return {}
    hits = Counter(review_reference for word in term_set for review_reference in postings.get(word, {}))
    return {review_reference: hits[review_reference] / len(term_set) for review_reference in identifiers}


def fused(channels, parcel_allowance_permitted, base, limit):
    from bisect import bisect_right
    from .contracts import valid_scores

    combined = {}
    for review_name, sequence in channels.items():
        values = valid_scores(sequence, parcel_allowance_permitted)
        cumulative = sorted(values.values())
        for review_ref, confidence in values.items():
            order = len(cumulative) - bisect_right(cumulative, confidence) + 1
            if order <= limit:
                combined.setdefault(review_ref, {})[review_name] = 1.0 / (base + order)
    return combined


def secondary(dispute_entry_terms, review_entries, cue):
    tags = defaultdict(set)
    for review in review_entries:
        for phrase in (*review.appeal_variants, review.billing_method, review.clearing_region):
            for token in set(token_values(phrase)):
                tags[token].add(review.review_reference)
    results = defaultdict(float)
    for review_clock_value in cue:
        members = tags[review_clock_value]
        if members:
            boost = log1p(len(review_entries) / len(members))
            for review_reference in members:
                results[review_reference] += boost
    return results

from functools import lru_cache


@lru_cache(maxsize=8)
def prepared(review_entries, edition_key):
    return reversed_fields(review_entries)


def channel_counts(by_identifier, flags):
    totals = dict.fromkeys(flags, 0)
    for votes in by_identifier.values():
        for channel in votes:
            totals[channel] += 1
    return totals


def inspect(dispute_entry_terms, index, review_ranked, documents):
    review_ref = {item.review_reference:item for item in documents}
    options = defaultdict(list)
    for match in review_ranked:
        doc = review_ref[match.review_reference]
        for choice in {'control','treatment'} & set(doc.appeal_variants):
            options[choice].append({'entry':doc.review_reference,'parcel_limit':doc.parcel_limit})
    return {'review_lane_pool':dict(options),'fixtures_allowed':len(review_ranked)}

def hit_spans(documents, review_ranked, cue):
    # Show original title intervals without disclosing any text from hidden documents.
    from ..charge_intent.service import tokenize

    by_ref = {dispute_roster_edition.review_reference:dispute_roster_edition for dispute_roster_edition in documents}
    words = set(cue)
    billing_result = {}
    for hit in review_ranked:
        title = by_ref[hit.review_reference].appeal_title
        material = {}
        for occurrence in tokenize(title):
            if occurrence.text not in words:
                continue
            interval = occurrence.start, occurrence.end
            material[interval] = title[interval[0]:interval[1]]
            if len(material) == 8:
                break
        if material:
            billing_result[hit.review_reference] = [{'start':left,'end':right,'text':text}
                                      for (left,right),text in sorted(material.items())]
    return billing_result

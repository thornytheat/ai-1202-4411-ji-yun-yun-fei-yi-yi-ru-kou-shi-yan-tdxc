from collections import defaultdict
from unicodedata import category

from .contracts import ChargeIntentLexeme, fold


def tokenize(text):
    from itertools import groupby

    letters = []
    start = 0
    output = []
    for right in range(1,len(text)+1):
        if right < len(text) and (category(text[right]).startswith('M') or text[right:right+1] == '\u200d'):
            continue
        letters.extend((start,right,char) for char in fold(text[start:right]))
        start = right
    for connected, stream in groupby(letters,key=lambda item: item[-1].isascii() and item[-1].isalnum()):
        segment = tuple(stream)
        if connected:
            output.append(ChargeIntentLexeme(''.join(item[-1] for item in segment),segment[0][0],segment[-1][1]))
        else:
            output.extend(ChargeIntentLexeme(ch,i,j) for i,j,ch in segment if ch.isalnum() or category(ch)[0]=='S')
    return tuple(output)


def token_values(text):
    return tuple(token.text for token in tokenize(text))


def match_table(tokens, rules):
    available = tuple(term.text for term in tokens)
    boundaries = [True] + [left.end <= right.start for left,right in zip(tokens,tokens[1:])] + [True]
    classes = defaultdict(dict)
    for rule in rules:
        phrase = token_values(rule.source)
        classes[len(phrase)].setdefault(phrase, []).append(rule)
    output = defaultdict(list)
    for width, phrases in classes.items():
        if not width:
            continue
        for start in range(len(available) - width + 1):
            stop = start + width
            if boundaries[start] and boundaries[stop]:
                output[start].extend((stop,rule) for rule in phrases.get(available[start:stop], ()))
    return {start:edges for start,edges in output.items() if edges}


def compile_rules(dispute_roster_rows):
    active = {}
    for rule in dispute_roster_rows:
        signature = (rule.scope, token_values(rule.source))
        old = active.get(signature)
        if old is None or (-rule.priority, rule.target, rule.source) < (-old.priority, old.target, old.source):
            active[signature] = rule
    return tuple(active[k] for k in sorted(active))


def rewrite_spans(tokens, rules):
    """Give the longest contiguous local phrase precedence at its first occurrence."""
    table = match_table(tokens, rules)
    spans = []
    position = 0
    while position < len(tokens):
        choices = table.get(position)
        if not choices:
            position += 1
            continue
        tail, alias = min(choices, key=lambda pair: (-pair[0], -pair[1].priority, pair[1].target))
        spans.append((tokens[position].start, tokens[tail - 1].end, alias.target))
        position = tail
    return spans

import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher

from agents.chat_schemas import Intent
from data_sources.models import IPO


STOP = frozenset("""
a an the to of by is in on it its this that their them and or i my me our both companies company
one two three four five first second third fourth fifth ipo ipos ltd limited private public stock
sme mainboard board list listed listing upcoming open recently latest compare versus vs analyse
analysis review assess full show tell what which how why with about for between risk risks gmp
mkt market demand score low high target strategy investment price return subscription financial
current valuation sell buying calculate rank top refresh data demo at information details
""".split())
SUFFIXES = {"limited", "ltd", "pvt", "private", "plc"}
ORDINALS = {"first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4}


def tokens(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


def aliases(issues: dict[str, IPO]):
    exact, partial = defaultdict(set), defaultdict(set)
    for key, ipo in issues.items():
        name = tokens(ipo.name)
        short = name
        while short and short[-1] in SUFFIXES:
            short = short[:-1]
        for label in (name, short, tokens(ipo.symbol or ""), tokens(ipo.slug or ""),
                      tokens(key) if ipo.slug else ()):
            if any(word not in STOP for word in label):
                exact[label].add(key)
        initials = "".join(word[0] for word in short if word not in STOP)
        if len(initials) >= 3:
            partial[(initials,)].add(key)
        for start in range(len(short)):
            for end in range(start + 1, len(short) + 1):
                piece = short[start:end]
                if any(len(word) >= 3 and word not in STOP for word in piece):
                    partial[piece].add(key)
    return exact, partial


def find_issues(query: str, issues: dict[str, IPO], *, fuzzy: bool = True) -> tuple[list[str], list[str]]:
    exact, partial = aliases(issues)
    words = tokens(query)
    matches, ambiguous = [], []
    max_span = min(max(map(len, exact), default=1), len(words))
    index = 0
    while index < len(words):
        for width in range(min(max_span, len(words) - index), 0, -1):
            window = words[index:index + width]
            candidates = exact.get(window) or partial.get(window)
            if candidates:
                (matches if len(candidates) == 1 else ambiguous).extend(sorted(candidates))
                index += width
                break
        else:
            index += 1
    if not matches and not ambiguous and fuzzy:
        # Editorial stop words never become fuzzy company matches.
        vocabulary = {word for word in words if len(word) >= 4 and word not in STOP and word.isalpha()}
        for word in vocabulary:
            scored = defaultdict(float)
            for label, candidates in partial.items():
                if len(label) != 1 or abs(len(label[0]) - len(word)) > 2:
                    continue
                similarity = SequenceMatcher(None, word, label[0], autojunk=False).ratio()
                if similarity >= .82:
                    for key in candidates:
                        scored[key] = max(scored[key], similarity)
            if scored:
                best = max(scored.values())
                ambiguous.extend(key for key, strength in scored.items() if strength >= best - .055)
        ambiguous = sorted(set(ambiguous))
        if len(ambiguous) == 1:
            matches, ambiguous = ambiguous, []
    ambiguous = [key for key in ambiguous if key not in matches]
    return list(dict.fromkeys(matches)), list(dict.fromkeys(ambiguous))


def references(query: str, intents: list[Intent], focus: list[str], selected: str | None) -> list[str]:
    q = query.casefold()
    for label, index in ORDINALS.items():
        if re.search(rf"\b(?:the )?{label}\s+(?:one|ipo|company)\b", q):
            return focus[index:index + 1]
    if re.search(r"\b(?:both|them|their|these ipos|those ipos)\b", q):
        return focus
    if re.search(r"\b(?:its|it|this ipo|that ipo|this company)\b", q):
        return [selected] if selected else focus if len(focus) == 1 else []
    if Intent.COMPARE_IPOS in intents and re.search(r"\b(?:previous|same) comparison\b", q):
        return focus
    return []

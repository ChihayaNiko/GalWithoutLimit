"""Local two-stage retrieval. Input rows are already scoped, oldest first."""

import re
from collections import Counter
from math import log1p

from .story_text import KANA, normalize, terms


def bm25(query, texts, lexicon=None, cached=None):
    keys = set(terms(query))
    if lexicon:
        keys.update(lexicon.expand(query))
    frequencies = []
    for i, text in enumerate(texts):
        normalized = normalize(text)
        # Chinese search terms are literal substrings. Only Japanese forms need
        # morphological analysis of the candidate as well as the query.
        counts = Counter()
        if cached and cached[i] is not None:
            counts.update({k: n for k, n in cached[i].items() if k in keys})
        elif KANA.search(normalized):
            counts.update(k for k in terms(normalized) if k in keys)
        # Preserve repeated exact matches and add game terms without modifying Jieba.
        for key in keys:
            if key in normalized:
                counts[key] = max(counts[key], normalized.count(key))
        frequencies.append(counts)
    df = Counter(k for row in frequencies for k in row)
    size = len(texts)
    avg = max(1, sum(map(len, texts)) / size)
    idf = {k: log1p((size - n + 0.5) / (n + 0.5)) for k, n in df.items()}
    for t, row in zip(texts, frequencies):
        norm = 1.2 * (0.25 + 0.75 * len(t) / avg)
        yield sum(idf[k] * n * 2.2 / (n + norm) for k, n in row.items())


EARLY = re.compile("最初|第一次|最早|初次|当初|初遇|起初|初めて|一番最初|出会った頃")
LATE = re.compile("现在|目前|最新|最近|如今|后来|最终|今の|現在|今では|最後|その後")
RELATION = re.compile(
    "关系|朋友|同伴|恋人|家人|师徒|搭档|婚约|和好|决裂|信任|疏远|约定|告白|約束|信頼|仲直り|友達|関係"
)


def rank(query, rows, limit, names=(), threshold=0, *, lexicon=None):
    """Rows contain (public result dict, cosine or None). RRF then feature rerank."""
    if not rows or limit <= 0:
        return []
    query = query.strip().lower()
    texts = [r["text"].lower() for r, _ in rows]
    lexical = list(bm25(query, texts, lexicon, [r.get("_terms") for r, _ in rows]))
    dense = [d if d is not None and d >= threshold else 0 for _, d in rows]
    # E5 cosine scores cluster tightly. Keep the original order for RRF,
    # but use distance from the best match for the semantic bonus.
    peak = max(dense)
    early = bool(EARLY.search(query))
    late = bool(LATE.search(query)) and not early
    names = {n.lower() for n in names if n and n.lower() in query and n != "旁白"}
    relation = bool(RELATION.search(query)) or len(names) >= 2
    fused = Counter()
    for scores in (lexical, dense):
        order = sorted(
            (i for i, v in enumerate(scores) if v > 0),
            key=lambda i: (scores[i], -i if early else i),
            reverse=True,
        )
        for pos, i in enumerate(order[: max(32, limit * 4)]):
            fused[i] += 20 / (20 + pos)

    def rerank(i):
        text = texts[i]
        matched = sum(n in text for n in names)
        time = i / max(1, len(rows) - 1)
        similarity = dense[i]
        if peak >= 0.7 and similarity > 0:
            similarity = max(0.0, 1 - (peak - similarity) / 0.025)
        score = fused[i] + 1.5 * similarity + lexical[i] / (2 + lexical[i])
        score += 2 * bool(query and query in text)
        score += 1.4 * matched / max(1, len(names))
        if relation and (matched or not names):
            score += 0.6 * bool(RELATION.search(text))
        if early or late:
            score += 0.9 * (1 - time if early else time)
            score += 0.4 * bool((EARLY if early else LATE).search(text))
        return score, -i if early else i

    return [rows[i][0] for i in sorted(fused, key=rerank, reverse=True)[:limit]]

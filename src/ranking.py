"""Local two-stage retrieval. Input rows are already scoped, oldest first."""

import re
from collections import Counter
from math import log1p


def terms(text):
    for word in re.findall(r"[一-鿿]+|[a-z0-9_]+", text.lower()):
        if word.isascii() or len(word) == 1:
            yield word
        else:
            for i in range(len(word) - 1):
                yield word[i : i + 2]


def bm25(query, texts):
    keys = dict.fromkeys(terms(query))
    # Count only query terms. Use character length as a proxy for bigram length.
    if len(keys) <= 32:
        frequencies = [{k: n for k in keys if (n := t.count(k))} for t in texts]
    else:
        singles = {k for k in keys if len(k) == 1}
        frequencies = []
        for t in texts:
            counts = Counter(k for k in terms(t) if k in keys)
            counts.update(
                {k: t.count(k) for k in singles if k in t and k not in counts}
            )
            frequencies.append(counts)
    df = Counter(k for row in frequencies for k in row)
    size = len(texts)
    avg = max(1, sum(map(len, texts)) / size)
    idf = {k: log1p((size - n + 0.5) / (n + 0.5)) for k, n in df.items()}
    for t, row in zip(texts, frequencies):
        norm = 1.2 * (0.25 + 0.75 * len(t) / avg)
        yield sum(idf[k] * n * 2.2 / (n + norm) for k, n in row.items())


EARLY = re.compile("最初|第一次|最早|初次|当初|初遇|起初")
LATE = re.compile("现在|目前|最新|最近|如今|后来|最终")
RELATION = re.compile(
    "关系|朋友|同伴|恋人|家人|师徒|搭档|婚约|和好|决裂|信任|疏远|约定|告白"
)


def rank(query, rows, limit, names=(), threshold=0):
    """Rows contain (public result dict, cosine or None). RRF then feature rerank."""
    if not rows or limit <= 0:
        return []
    query = query.strip().lower()
    texts = [r["text"].lower() for r, _ in rows]
    lexical = list(bm25(query, texts))
    dense = [d if d is not None and d >= threshold else 0 for _, d in rows]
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
        score = fused[i] + 1.5 * dense[i] + lexical[i] / (2 + lexical[i])
        score += 2 * bool(query and query in text)
        score += 1.4 * matched / max(1, len(names))
        if relation and (matched or not names):
            score += 0.6 * bool(RELATION.search(text))
        if early or late:
            score += 0.9 * (1 - time if early else time)
            score += 0.4 * bool((EARLY if early else LATE).search(text))
        return score, -i if early else i

    return [rows[i][0] for i in sorted(fused, key=rerank, reverse=True)[:limit]]

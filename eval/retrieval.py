"""Local open-corpus retrieval. No cloud calls or model downloads."""

import argparse
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid4
from src.rag import RagEngine
from .open_data import LANGS, aligned, load, pools


def questions(lang, limit=None):
    engine = RagEngine(None)
    for target, pool in pools(load("qa-" + lang)):
        book = {str(i): [["旁白", p["text"]]] for i, p in enumerate(pool)}
        ranges = [(k, 1, 1) for k in book]
        for q in target["qas"]:
            if limit == 0:
                return
            hits = engine.search(book, ranges, [], q["query"], limit=3)
            ids = [pool[int(h["scene"])]["id"] for h in hits]
            rank = ids.index(target["id"]) + 1 if target["id"] in ids else 0
            yield dict(id=q["id"], expected=target["id"], hits=ids, rank=rank)
            if limit is not None:
                limit -= 1


def parallel():
    """Identify the translated story among all paired texts using the project's E5."""
    from src.story_index import Encoder, activate_runtime

    activate_runtime()
    import numpy as np

    encoder = Encoder()
    pairs = aligned()

    def encode(rows, fn):
        data = [" ".join(r["lines"]) for r in rows]
        vectors = [
            np.frombuffer(v, dtype="<f4")
            for i in range(0, len(data), 4)
            for v in fn(data[i : i + 4])
        ]
        return np.stack(vectors)

    for i in (0, 1):
        scores = (
            encode([r[i] for r in pairs], encoder.queries)
            @ encode([r[1 - i] for r in pairs], encoder).T
        )
        for j, order in enumerate(np.argsort(-scores, axis=1)):
            gold = pairs[j][0]["id"]
            ids = [pairs[k][0]["id"] for k in order[:3]]
            yield dict(
                direction=LANGS[i] + "-" + LANGS[1 - i],
                id=gold,
                expected=gold,
                hits=ids,
                rank=ids.index(gold) + 1 if gold in ids else 0,
            )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=["zh", "ja", "parallel"])
    p.add_argument("--limit", type=int)
    p.add_argument("--out", type=Path, default=Path("runs/evaluations"))
    args = p.parse_args()
    if args.limit is not None and (args.limit <= 0 or args.task == "parallel"):
        p.error("limit is for QA only and must be positive")
    start = perf_counter()
    rows = list(
        parallel() if args.task == "parallel" else questions(args.task, args.limit)
    )
    stats = {}
    for name in sorted({r.get("direction", args.task) for r in rows}):
        ranks = [r["rank"] for r in rows if r.get("direction", args.task) == name]
        stats[name] = dict(
            n=len(ranks),
            top1=ranks.count(1),
            top3=sum(bool(x) for x in ranks),
            mrr3=round(sum(1 / x for x in ranks if x) / len(ranks), 4),
        )
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / f"open-{args.task}-{uuid4().hex[:8]}.json"
    out.write_text(
        json.dumps(dict(task=args.task, summary=stats, rows=rows), ensure_ascii=False),
        "utf8",
    )
    print(out, stats, round(perf_counter() - start, 2))


if __name__ == "__main__":
    main()

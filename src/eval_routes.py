"""Offline, non-exporting evaluation for real script folders and long synthetic routes."""

import argparse
import json
import tempfile
import statistics
import time
from contextlib import closing
from pathlib import Path
from .game_sources import scan
from .rag import RagEngine
from .story_index import StoryIndex
from . import rag_store
import sqlite3


def evaluate(book, cases, dense=False, compare=False):
    if not cases:
        raise ValueError("评测集不能为空")
    with tempfile.TemporaryDirectory() as folder:
        idx = StoryIndex(Path(folder) / "test.sqlite3")
        t = time.perf_counter()
        if dense:
            idx.build(book)
            if not idx.ready:
                raise RuntimeError("E5 未就绪")
        else:
            with closing(sqlite3.connect(idx.path)) as db:
                rag_store.build(db, book, None, idx.state, "lexical", 12, False)
            idx.available = True
        result = dict(
            lines=sum(map(len, book.values())),
            build_ms=round(1000 * (time.perf_counter() - t)),
            dense=dense,
            fts=idx.state["fts5"],
        )
        for enabled in [False, True] if compare else [True]:
            idx.query_cache.clear()
            idx.lexicon_cache.clear()
            engine = RagEngine(idx, accelerate=enabled)
            times = []
            selected = []
            ranks = []
            leaks = neg = false_positive = 0
            for case in cases:
                ranges = case["ranges"]

                def allowed(s, i, j):
                    return any(s == k and a <= i <= j <= b for k, a, b in ranges)

                if not ranges or not all(
                    1 <= a <= b <= len(book[s]) for s, a, b in ranges
                ):
                    raise ValueError("无效可见范围")
                gold = case["gold"]
                if not all(allowed(s, n, n) for s, n in gold):
                    raise ValueError("目标超出可见范围")
                start = time.perf_counter()
                hits = engine.search(book, ranges, [], case["query"])
                times.append((time.perf_counter() - start) * 1000)
                selected.append(engine.stats["selected"])
                leaks += sum(
                    not allowed(h["scene"], h["first"], h["last"]) for h in hits
                )
                if not gold:
                    neg += 1
                    false_positive += bool(hits)
                    continue
                ranks.append(
                    next(
                        (
                            i
                            for i, h in enumerate(hits, 1)
                            if any(
                                s == h["scene"] and h["first"] <= n <= h["last"]
                                for s, n in gold
                            )
                        ),
                        0,
                    )
                )
            result["indexed" if enabled else "baseline"] = dict(
                queries=len(cases),
                positives=len(ranks),
                top1=ranks.count(1),
                top3=sum(0 < r <= 3 for r in ranks),
                mrr=round(sum(1 / r for r in ranks if r) / max(1, len(ranks)), 3),
                negatives=neg,
                false_positive=false_positive,
                leaks=leaks,
                mean_candidates=round(statistics.mean(selected)),
                median_ms=round(statistics.median(times), 2),
                p95_ms=round(sorted(times)[(95 * len(times) - 1) // 100], 2),
            )
        return result


def synthetic(n):
    if n < 3000:
        raise ValueError("至少需要 3000 行")
    lines = [["旁白", f"放学以后一起回家，经过第{i % 80}个街角。"] for i in range(n)]
    cases = []
    for i in range(6):
        number = n * (i + 1) // 8
        marker = "ZK" + str(82195 + i)
        lines[number - 1] = ["小林", "旧车票的编号是 " + marker]
        cases.append(dict(query=marker, ranges=[["s", 1, n - 2]], gold=[["s", number]]))
    lines[-1] = ["旁白", "未读 ZK99177"]
    cases.append(dict(query="ZK99177", ranges=[["s", 1, n - 2]], gold=[]))
    return {"s": lines}, cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", type=Path)
    parser.add_argument("--cases", type=Path)
    parser.add_argument("--dense", action="store_true")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--lines", type=int, default=10000)
    parser.add_argument("--min-top3", type=float, default=0.0)
    parser.add_argument("--max-false-positive", type=int)
    args = parser.parse_args()
    if not 0 <= args.min_top3 <= 1:
        parser.error("--min-top3 应在 0 到 1 之间")
    if bool(args.game) != bool(args.cases):
        parser.error("--game 与 --cases 需同时指定")
    if args.game:
        book, _ = scan(args.game)
        cases = json.loads(args.cases.read_text(encoding="utf8"))
    else:
        book, cases = synthetic(args.lines)
    result = evaluate(book, cases, args.dense, args.compare)
    print(json.dumps(result, ensure_ascii=False))
    report = result["indexed"]
    if report["top3"] < args.min_top3 * report["positives"] or (
        args.max_false_positive is not None
        and report["false_positive"] > args.max_false_positive
    ):
        raise SystemExit(1)
    if any(v.get("leaks") for v in result.values() if isinstance(v, dict)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

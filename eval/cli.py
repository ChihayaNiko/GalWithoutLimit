"""Run with python -m eval.cli. Only explicit live mode may contact DeepSeek."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from html import escape
import json
import math
import os
from pathlib import Path
import sqlite3
from statistics import median
from uuid import uuid4

from src.deepseek import MODEL
from src.play_agents import ROLES, config
from .metrics import compare
from .performance import performance, validate_price
from . import retention
from .runner import cases, evaluate, LIVE
from .tracing import Budget, digest


def summary(rows):
    times = sorted(r["ms"] for r in rows)
    spans = [s for r in rows for s in r["spans"]]
    usage = [u for s in spans for u in s["usage"]]
    gen = [u for s in spans if s["role"] != "judge" for u in s["usage"]]
    scores = [r["judge"] for r in rows if r["judge"]]
    completed = sorted(t for r in rows for t in r["completed_turn_ms"])
    passed = {}
    for r in rows:
        passed[r["id"]] = passed.get(r["id"], True) and r["passed"]
    return dict(
        n=len(rows),
        passed=sum(r["passed"] for r in rows),
        all_trials_passed=sum(passed.values()),
        distinct=len(passed),
        p50_ms=round(median(times), 2),
        p95_ms=times[math.ceil(0.95 * len(times)) - 1],
        completed_turns=len(completed),
        turn_p50_ms=round(median(completed), 2) if completed else None,
        turn_p95_ms=completed[math.ceil(0.95 * len(completed)) - 1]
        if completed
        else None,
        calls=len(spans),
        http=sum(s["http"] for s in spans),
        usage_records=len(usage),
        input_tokens=sum(u.get("prompt_tokens", 0) for u in usage) if usage else None,
        output_tokens=sum(u.get("completion_tokens", 0) for u in usage)
        if usage
        else None,
        generation_input_tokens=sum(u.get("prompt_tokens", 0) for u in gen)
        if gen
        else None,
        generation_output_tokens=sum(u.get("completion_tokens", 0) for u in gen)
        if gen
        else None,
        judge_count=len(scores),
        judge_mean={
            k: round(sum(s[k] for s in scores) / len(scores), 2)
            for k in ("continuity", "agency")
        }
        if scores
        else None,
        roles=dict(Counter(s["role"] for s in spans)),
    )


def report(folder, meta, rows, delta):
    with closing(sqlite3.connect(folder / "results.sqlite3")) as db, db:
        db.execute(
            "CREATE TABLE trials(id TEXT, trial INTEGER, passed INTEGER, ms REAL, errors TEXT, PRIMARY KEY(id,trial))"
        )
        db.execute(
            "CREATE TABLE spans(id TEXT, trial INTEGER, span INTEGER, turn INTEGER, role TEXT, ms REAL, details TEXT, PRIMARY KEY(id,trial,span))"
        )
        for r in rows:
            db.execute(
                "INSERT INTO trials VALUES(?,?,?,?,?)",
                (
                    r["id"],
                    r["trial"],
                    r["passed"],
                    r["ms"],
                    json.dumps(r["errors"], ensure_ascii=False),
                ),
            )
            db.executemany(
                "INSERT INTO spans VALUES(?,?,?,?,?,?,?)",
                [
                    (
                        r["id"],
                        r["trial"],
                        s["id"],
                        s["turn"],
                        s["role"],
                        s["ms"],
                        json.dumps(s, ensure_ascii=False),
                    )
                    for s in r["spans"]
                ],
            )
    stats = summary(rows)
    stats.update(
        performance=performance(rows, meta.get("rates")),
        retention=retention.summary(rows),
    )
    data = dict(meta=meta, summary=stats, comparison=delta, results=rows)
    (folder / "report.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), "utf8"
    )
    stats = data["summary"]
    body = [
        "<!doctype html><meta charset=utf-8><title>GWL-Eval</title><style>body{font:16px system-ui;color:#19354a;margin:4% auto;max-width:1000px}table{width:100%;border-collapse:collapse}td,th{padding:9px;text-align:left;border-bottom:1px solid #dedede}pre{white-space:pre-wrap}b{color:#08776c}em{color:#ab342a}</style>",
        f"<h1>GWL-Eval · {meta['mode']}</h1><p>通过 {stats['passed']} / {stats['n']}　全部重复均通过 {stats['all_trials_passed']} / {stats['distinct']}　逻辑调用 {stats['calls']}　HTTP 尝试 {stats['http']}</p>",
        f"<p>用例 P50 {stats['p50_ms']} ms　P95 {stats['p95_ms']} ms　包含沙箱初始化与检查。模拟、回放耗时不代表在线生成速度。</p>",
        "<pre>"
        + escape(
            json.dumps(
                dict(summary=stats, comparison=delta), ensure_ascii=False, indent=2
            )
        )
        + "</pre>",
        "<table><tr><th>案例</th><th>轮次</th><th>结果</th><th>耗时 ms</th><th>轨迹与问题</th></tr>",
    ]
    for r in rows:
        status = "<b>通过</b>" if r["passed"] else "<em>失败</em>"
        details = [
            f"{s['turn']} · {s['role']} {s['actor']} {s['ms']} ms {s['status']}"
            for s in r["spans"]
        ]
        body.append(
            f"<tr><td>{escape(r['id'])}</td><td>{r['trial']}</td><td>{status}</td><td>{r['ms']}</td><td>{escape(' / '.join(r['errors']))}<details><summary>{len(details)} 次调用</summary><pre>"
            + escape("\n".join(details))
            + "</pre>"
            + escape(str(r["judge"] or ""))
            + "</details></td></tr>"
        )
    (folder / "index.html").write_text("".join(body) + "</table>", "utf8")
    return stats


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode", choices=["mock", "replay", "live"], default="mock")
    p.add_argument(
        "--split", choices=["dev", "validation", "holdout", "all"], default=None
    )
    p.add_argument(
        "--suite", choices=["core", "open", "combined", "retention"], default="core"
    )
    p.add_argument("--case", help="exact ID within the selected split")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--out", type=Path, default=Path("runs/evaluations"))
    p.add_argument("--tape", type=Path)
    p.add_argument("--baseline", type=Path)
    p.add_argument("--judge", action="store_true")
    p.add_argument("--allow-send", action="store_true")
    p.add_argument("--max-requests", type=int, default=0)
    p.add_argument(
        "--rates", type=Path, help="currency, input, cached, output per million tokens"
    )
    args = p.parse_args()
    rates = None
    if args.rates:
        if args.mode != "live":
            p.error("rates require live mode")
        try:
            rates = validate_price(json.loads(args.rates.read_text("utf8")))
        except (ValueError, OSError) as exc:
            p.error(str(exc))
    if not 1 <= args.repeat <= 100:
        p.error("repeat must be 1..100")
    key = None
    if args.mode == "live":
        key = os.getenv("DEEPSEEK_API_KEY")
        if not (args.allow_send and args.max_requests > 0 and key):
            p.error("live needs DEEPSEEK_API_KEY, --allow-send and --max-requests > 0")
    elif args.mode == "mock" and args.judge:
        p.error("judge needs live or recorded responses")
    if (args.mode == "replay") != bool(args.tape):
        p.error("use --tape only with replay")
    source = json.loads(args.tape.read_text("utf8")) if args.tape else None
    if args.mode == "live" and args.suite not in ("core", "retention"):
        p.error("external corpora are offline only")
    if args.split is None:
        args.split = "dev" if args.suite == "core" else "all"
    all_cases = cases() if args.suite != "open" else []
    if args.suite == "retention":
        all_cases = retention.cases()
    elif args.suite != "core":
        from .open_data import pipeline

        all_cases.extend(pipeline())
    selected = [
        c
        for c in all_cases
        if args.split in ("all", c["split"]) and (not args.case or args.case == c["id"])
    ]
    if args.mode == "live" or (source and source["origin"] == "live"):
        selected = [c for c in selected if c["scenario"] in LIVE]
    if not selected:
        p.error("empty selection or fixture-only scenario")
    dataset = digest(selected)
    tapes = {}
    origin = args.mode
    if args.tape:
        if (
            source["dataset"] != dataset
            or source["repeat"] != args.repeat
            or source["judge"] != args.judge
        ):
            p.error("replay needs matching selection, repeats and judge")
        tapes = source["records"]
        origin = source["origin"]
    old = None
    if args.baseline:
        old = json.loads(args.baseline.read_text("utf8"))
        if (
            old["meta"]["origin"] != origin
            or old["meta"]["dataset"] != dataset
            or old["meta"]["repeat"] != args.repeat
            or old["meta"]["judge"] != args.judge
        ):
            p.error("different origin, cases, repeat or judge")
    folder = args.out / (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    )
    folder.mkdir(parents=True, mode=0o700)
    meta = dict(
        suite=args.suite,
        rates=rates,
        origin=origin,
        mode=args.mode,
        model=MODEL if key else None,
        dataset=dataset,
        repeat=args.repeat,
        judge=args.judge,
        revisions={r: config(r)[-1] for r in (*ROLES, "scene-writer")},
    )
    rows = []
    records = {}
    budget = Budget(args.max_requests)
    for c in selected:
        for trial in range(1, args.repeat + 1):
            label = f"{c['id']}:{trial}"
            r = evaluate(
                c,
                args.mode,
                key=key,
                budget=budget,
                tape=tapes.get(label),
                judge=args.judge,
                origin=origin,
            )
            r["trial"] = trial
            records[label] = r.pop("tape")
            rows.append(r)
            if not r["passed"]:
                print(label, r["errors"])
            if key and budget.remaining <= 0:
                break
        if key and budget.remaining <= 0:
            break

    def statuses(items):
        return {f"{r['id']}:{r['trial']}": r["passed"] for r in items}

    delta = compare(statuses(old["results"]), statuses(rows)) if old else {}
    meta["expected"] = len(selected) * args.repeat
    if args.mode != "replay":
        (folder / "tape.json").write_text(
            json.dumps(
                dict(
                    origin=origin,
                    dataset=dataset,
                    repeat=args.repeat,
                    judge=args.judge,
                    records=records,
                ),
                ensure_ascii=False,
            ),
            "utf8",
        )
    stats = report(folder, meta, rows, delta)
    print(folder.resolve())
    print(json.dumps(stats, ensure_ascii=False))
    if delta:
        print(delta)
    if (
        len(rows) < meta["expected"]
        or stats["passed"] != len(rows)
        or delta.get("missing")
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

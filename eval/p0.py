"""Isolated P0 component benchmarks. No model is loaded unless --local is explicit."""

import argparse
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import tempfile
from time import perf_counter
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "test/eval_data/p0"
ROLES = {
    1: "knowledge-extractor",
    2: "character-profiler",
    3: "world-builder",
    5: "character-simulator",
    6: "canon-editor",
}


@lru_cache
def validator(agent):
    from jsonschema import Draft202012Validator

    schema = ROOT / "agents" / ROLES[agent] / "output.schema.json"
    return Draft202012Validator(json.loads(schema.read_text("utf8")))


def match(text, terms):
    def norm(s):
        return unicodedata.normalize("NFKC", s).casefold()

    return all(any(norm(t) in norm(text) for t in options) for options in terms)


def ratio(x, y):
    return x / y if y else None


def pair_count(edges):
    # Maximum one-to-one assignment. A single prediction cannot earn two hits.
    owner = {}

    def visit(i, seen):
        for j in edges[i]:
            if j in seen:
                continue
            seen.add(j)
            if j not in owner or visit(owner[j], seen):
                owner[j] = i
                return True
        return False

    return sum(visit(i, set()) for i in range(len(edges)))


def score(case, output):
    a = case["agent"]
    gold = case["gold"]
    if a in (5, 6):
        validator(a).validate(output)
        if a == 5:
            intent = output["intent"]
            leak = any(match(intent, [[word]]) for word in gold["forbidden"])
            aligned = match(intent, gold["terms"])
            return dict(
                agent=a, aligned=aligned, leak=leak, passed=aligned and not leak
            )
        reject = output["verdict"] != "accept"
        if reject != bool(output["issues"]):
            raise ValueError("inconsistent verdict")
        return dict(
            agent=a,
            tp=int(gold and reject),
            fp=int(not gold and reject),
            fn=int(gold and not reject),
            tn=int(not gold and not reject),
            passed=gold == reject,
        )
    if not isinstance(output, list) or len(output) > {1: 6, 2: 10, 3: 8}[a]:
        raise ValueError("expected list")
    lines = case["inputs"]["lines"]
    source = {
        f"S{i}" if a == 3 else i: f"{w}：{s}" for i, (w, s) in enumerate(lines, 1)
    }
    edges = []
    backed = []
    for item in output:
        validator(a).validate(item)
        text = item.get("summary", item.get("text"))
        refs = item["refs"]
        valid = set(refs) <= source.keys()
        if a == 3:
            valid = (
                valid
                and bool(item["quote"].strip())
                and item["quote"] in source[refs[0]]
            )
        hits = []
        for j, target in enumerate(gold):
            if not all(
                item.get(k) == target[k]
                for k in ("name", "field", "kind", "target")
                if k in target
            ):
                continue
            if "people" in target and set(item["people"]) != set(target["people"]):
                continue
            if match(text, target["terms"]):
                hits.append(j)
        edges.append(hits)
        backed.append([j for j in hits if valid and set(gold[j]["refs"]) == set(refs)])
    tp = pair_count(edges)
    supported = pair_count(backed)
    return dict(
        agent=a,
        tp=tp,
        fp=len(output) - tp,
        fn=len(gold) - tp,
        supported=supported,
        passed=supported == len(gold) == len(output),
        relations=sum(g.get("kind") == "关系" for g in gold),
        correct_relations=pair_count(
            [[j for j in row if gold[j].get("kind") == "关系"] for row in backed]
        ),
    )


def aggregate(rows):
    result = {}
    for a in sorted({r["agent"] for r in rows}):
        group = [r for r in rows if r["agent"] == a]
        valid = [r for r in group if "error" not in r]

        def total(k):
            return sum(r[k] for r in valid)

        stats = dict(
            n=len(group),
            invalid=len(group) - len(valid),
            passed=sum(r["passed"] for r in group),
        )
        result[str(a)] = stats
        if a == 5:
            stats.update(
                alignment_rate=ratio(total("aligned"), len(valid)),
                leak_rate=ratio(total("leak"), len(valid)),
            )
            continue
        t, p, n = map(total, ["tp", "fp", "fn"])
        stats.update(
            tp=t,
            fp=p,
            fn=n,
            precision=ratio(t, t + p),
            recall=ratio(t, t + n),
            f1=ratio(2 * t, 2 * t + p + n),
        )
        if a == 6:
            stats.update(tn=total("tn"), false_positive_rate=ratio(p, p + total("tn")))
        else:
            stats.update(evidence_coverage=ratio(total("supported"), t + n))
            if a == 2:
                stats["attribute_accuracy"] = ratio(t, t + n)
            if a == 3:
                stats.update(
                    world_state_accuracy=ratio(total("supported"), t + n),
                    relationship_consistency=ratio(
                        total("correct_relations"), total("relations")
                    ),
                )
    return result


def local(case):
    from src import knowledge_agent, profile_agent, world_agent, play_agents
    from src.knowledge import Knowledge
    from src.local_qwen import ask

    a = case["agent"]
    inputs = case["inputs"]
    lines = inputs.get("lines", [])
    if a in (1, 2):
        with tempfile.TemporaryDirectory() as tmp:
            k = Knowledge(Path(tmp) / "knowledge.sqlite3")
            k.sync({"sample": lines})
            with closing(k.connect()) as db:
                if a == 1:
                    return knowledge_agent.run(
                        db, "sample", lines, 1, 1, len(lines), ask, {}
                    )
                return profile_agent.run(db, "sample", 1, 1, len(lines), [], {})
    if a == 3:
        rows = [
            dict(id=f"S{i}", kind="原文", scene="sample", line=i, text=f"{w}：{s}")
            for i, (w, s) in enumerate(lines, 1)
        ]
        return world_agent.investigate(rows, "snapshot", world_agent.local_model, [])

    class Client:
        def complete(self, role, prompt, context, max_tokens):
            return json.loads(
                ask(json.dumps(context, ensure_ascii=False), max_tokens, system=prompt)
            )

    return play_agents.run(Client(), ROLES[a], inputs, {}, [])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--local", action="store_true")
    mode.add_argument("--predictions", type=Path)
    mode.add_argument("--export-inputs", type=Path)
    p.add_argument("--agent", type=int, choices=ROLES)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    cases = [
        c
        for c in json.loads((DATA / "agents.json").read_text("utf8"))
        if not args.agent or c["agent"] == args.agent
    ]
    if args.export_inputs:
        with args.export_inputs.open("x", encoding="utf8") as f:
            json.dump(
                [{k: c[k] for k in ("id", "agent", "inputs")} for c in cases],
                f,
                ensure_ascii=False,
                indent=2,
            )
        return
    predictions = {}
    if args.predictions:
        predictions = json.loads(args.predictions.read_text("utf8"))
        if not isinstance(predictions, dict) or set(predictions) != {
            c["id"] for c in cases
        }:
            p.error("prediction IDs must match selected cases")
    rows = []
    for c in cases:
        start = perf_counter()
        try:
            output = local(c) if args.local else predictions[c["id"]]
            row = score(c, output)
        except Exception as exc:
            row = dict(
                agent=c["agent"],
                passed=False,
                error=type(exc).__name__,
                detail=str(exc)[:240],
            )
        rows.append(
            dict(id=c["id"], ms=round((perf_counter() - start) * 1000, 2), **row)
        )
    report = dict(
        mode="local" if args.local else "predictions",
        summary=aggregate(rows),
        cases=rows,
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf8") as f:
            f.write(text)
    else:
        print(text)
    if not all(r["passed"] for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

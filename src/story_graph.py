"""A temporary SQLite graph projected from confirmed, visible evidence only."""

import re
import sqlite3
from contextlib import closing
from .story_query import features
from .story_text import normalize, in_scope, named_terms

CAUSE = re.compile(
    r"因为(.{1,100}?)所以(.{1,100})|由于(.{1,100}?)[，,](.{1,100})|(.{1,100}?)导致(.{1,100})|(.{1,100}?)(?:のため[、,]|ので[、,]?)(.{1,100})"
)
KINDS = {
    "事件",
    "变化",
    "关系",
    "约定",
    "事实",
    "选择",
    "知情",
    "物品",
    "地点",
    "终幕",
    "线索",
}
PRIORITY = {"原因": 0, "关联": 1, "同一主题": 2, "共同线索": 3, "参与": 4}


def traverse(rows, ranges, actors, query, limit=8):
    """Return evidence-backed paths up to two hops. Never infer causes from proximity."""
    keys = features(query)
    scoped = {}
    seeds = []
    facts = {}
    edges = []
    previous = {}
    causal = {}
    for r in rows:
        if r["kind"] == "原文":
            if not any(
                t in r["text"][:320] for t in ("因为", "由于", "导致", "のため", "ので")
            ):
                continue
        elif r["kind"] not in KINDS:
            continue
        if "known" in r and not set(actors).issubset(r["known"]):
            continue
        if r.get("origin") != "ledger" and not in_scope(r, ranges):
            continue
        rid = r["id"]
        scoped[rid] = r
        if r.get("fact_id") is not None:
            facts[r["scene"], r["fact_id"]] = rid
        text = normalize(r["text"])
        people = r.get("people") or r.get("pair") or []
        weight = sum(k in text for k in keys) + sum(n in query for n in people)
        if weight:
            seeds.append((weight, rid))
        match = CAUSE.search(r["text"].split("：", 1)[-1][:320])
        if match and not re.search(
            r"可能|是否|也许|推测|并非|未必|没有导致|未导致|不会导致|并未|如果|假如|仮に|もし|[?？]|かもしれ|でしょう",
            r["text"],
        ):
            cause, effect = [x.strip("、，。 ") for x in match.groups() if x]
            if cause and effect:
                causal[rid] = dict(cause=cause, effect=effect)
                edges.append((rid, rid, "原因"))
        entities = [("参与", p) for p in people] + [
            ("共同线索", t) for t in named_terms(text)
        ]
        if r.get("topic"):
            entities.append(("同一主题", (r.get("owner"), r["topic"])))
        for kind, entity in entities:
            old = previous.get((kind, entity))
            if old and old != rid:
                edges.append((old, rid, kind))
            previous[kind, entity] = rid
    if not seeds:
        return []
    for rid, r in scoped.items():
        parent = r.get("related_id") or facts.get((r["scene"], r.get("related")))
        if parent in scoped and parent != rid and scoped[parent]["scene"] == r["scene"]:
            edges.append((parent, rid, "关联"))
    if not edges:
        return []
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""CREATE TABLE links(a,b,kind,PRIMARY KEY(a,b,kind));
        CREATE INDEX by_dest ON links(b);CREATE TABLE seeds(id PRIMARY KEY,score);""")
        db.executemany("INSERT OR IGNORE INTO links VALUES(?,?,?)", edges)
        db.executemany(
            "INSERT INTO seeds VALUES(?,?)",
            [(rid, w) for w, rid in sorted(seeds, reverse=True)[:8]],
        )
        paths = db.execute("""WITH RECURSIVE walk(id,depth,score) AS (
           SELECT id,0,score FROM seeds UNION
           SELECT CASE WHEN a=id THEN b ELSE a END,depth+1,score
           FROM walk JOIN links ON a=id OR b=id WHERE depth<1)
           SELECT a,b,kind,min(depth),max(score) FROM walk JOIN links ON a=id OR b=id
           GROUP BY a,b,kind""").fetchall()
    results = []
    for a, b, kind, depth, _ in sorted(
        paths, key=lambda x: (PRIORITY[x[2]], x[3], -x[4], x[0], x[1])
    )[:limit]:
        refs = list(dict.fromkeys([a, b]))
        results.append(
            dict(
                type=kind,
                refs=refs,
                hops=depth + 1,
                **(causal[a] if kind == "原因" else {}),
                text=" / ".join(scoped[x]["text"][:200] for x in refs),
            )
        )
    return results

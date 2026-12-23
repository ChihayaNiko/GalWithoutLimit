"""Project only visited slices. The source graph itself must never enter prompts."""

import hashlib
import json
from contextlib import closing

from .knowledge_agent import dump
from .profiles import EXCLUDED


def digest(value):
    return hashlib.sha256(dump(value).encode()).hexdigest()


def collect(world, knowledge, *, people=None):
    groups = []

    def add(kind, line, text, **fields):
        rows.append(
            dict(
                id=f"S{i + 1}.{len(rows) + 1}",
                kind=kind,
                scene=scene,
                line=line,
                text=text,
                **fields,
            )
        )

    tags = {}
    if knowledge.path.exists():
        with closing(knowledge.connect()) as db:
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='agent1_facts'"
            ).fetchone():
                for scene, lo, end in world.ranges:
                    for fid, body in db.execute(
                        "SELECT id,body FROM agent1_facts JOIN blocks USING(scene,start) "
                        "WHERE scene=? AND first>=? AND last<=? AND confirmed=1 AND state='done'"
                        + knowledge._history_guard(db),
                        (scene, lo, end),
                    ):
                        f = json.loads(body)
                        tags[scene, tuple(f["refs"]), f["summary"]] = (
                            f.get("tag"),
                            fid,
                            f.get("related"),
                        )
    for i, (scene, lo, end) in enumerate(world.ranges):
        visit = world.visits[i]
        rows = []
        groups.append(rows)

        add("路径", lo, f"{scene} 第{lo}–{end}行")
        if visit.get("edge"):
            add("选择", lo, visit["label"])
        for f in world.nodes[visit["node"]]["facts"]:
            if lo <= f["line"] <= end:
                add(
                    "关系" if "pair" in f else "事实",
                    f["line"],
                    f["text"],
                    known=f["known"],
                    pair=sorted(f.get("pair", [])),
                    origin="graph",
                )
        lines = world.book[scene][lo - 1 : end]
        for j, (name, text) in enumerate(lines, lo):
            add("原文", j, name + "：" + text)
        for note in knowledge.read(scene, end, limit=-1, lower=lo, book=world.book):
            tag, fid, related = tags.get(
                (scene, tuple(note["refs"]), note["summary"]), (None, None, None)
            )
            add(
                {"promise": "约定", "disclosure": "知情"}.get(tag, note["kind"]),
                max(note["refs"]),
                note["summary"],
                lines=note["refs"],
                people=note["people"],
                origin="agent1",
                fact_id=fid,
                related=related,
            )
        rows.sort(key=lambda x: x["line"])

    # Knowledge.profile enforces partial-route guards and alias visibility.
    names = (
        people
        if people is not None
        else sorted(
            {
                world.view.canonical(w)
                for s, a, b in world.ranges
                for w, _ in world.book[s][a - 1 : b]
                if w not in EXCLUDED
            }
        )
    )
    recorded = set()
    for name in names:
        profile = knowledge.profile(world.key, world.end, name, world.view, world.book)
        for section, fields in profile.items():
            for field, entries in fields.items():
                if field == "姓名":
                    continue
                for entry in entries:
                    scene = entry["scene"]
                    signature = (name, field, dump(entry))
                    if signature in recorded:
                        continue
                    recorded.add(signature)
                    i = next(
                        (
                            j
                            for j, (s, a, b) in enumerate(world.ranges)
                            if s == scene and all(a <= n <= b for n in entry["refs"])
                        ),
                        None,
                    )
                    if i is None:
                        continue
                    rows = groups[i]
                    kind = {"人物关系": "关系", "认知边界": "知情"}.get(section, "档案")
                    add(
                        "约定" if field == "重要约定" else kind,
                        max(entry["refs"]),
                        f"{name} · {field} · {entry['target']} {entry['text']}",
                        lines=entry["refs"],
                        origin="agent2",
                    )
    i = len(groups)
    scene = "续写"
    rows = []
    for j, t in enumerate(world.turns, 1):
        if t.get("selected"):
            add("选择", j, t["selected"])
        for p in t["paragraphs"]:
            add("续写", j, p)
        for e in t["events"]:
            add(
                "变化",
                j,
                e["name"] + "：" + e["text"],
                origin="ledger",
                owner=e["name"],
                topic=e.get("topic"),
                people=[e["name"]],
            )
    if rows:
        groups.append(rows)
    # Never export database primary keys or links to unvisited evidence.
    projected = {
        (r["scene"], r["fact_id"]): r["id"]
        for group in groups
        for r in group
        if r.get("fact_id") is not None
    }
    for group in groups:
        for r in group:
            if r.get("origin") != "agent1":
                continue
            r.pop("fact_id", None)
            link = projected.get((r["scene"], r.pop("related", None)))
            if link:
                r["related_id"] = link
        group.sort(key=lambda r: r["line"])
    return groups

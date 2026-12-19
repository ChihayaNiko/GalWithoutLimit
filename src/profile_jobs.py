"""Persistent per-character jobs and append-only, progress-scoped revisions."""

import json

from . import profile_agent, profiles
from .knowledge_agent import dump, load_agent
from .local_qwen import MODEL

DDL = """
CREATE TABLE IF NOT EXISTS agent2_runs(
 scene TEXT,start INTEGER,person TEXT,state TEXT,facts TEXT,trace TEXT,
 PRIMARY KEY(scene,start,person),FOREIGN KEY(scene,start) REFERENCES blocks(scene,start) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS agent2_tasks(
 scene TEXT,start INTEGER,person TEXT,state TEXT,reason TEXT,
 PRIMARY KEY(scene,start,person),FOREIGN KEY(scene,start) REFERENCES blocks(scene,start) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS agent2_queue ON agent2_tasks(state,scene,start);
"""


def exists(db):
    return bool(
        db.execute("SELECT 1 FROM sqlite_master WHERE name='agent2_runs'").fetchone()
    )


def snapshot(db, key, start):
    return db.execute(
        "SELECT start,digest FROM blocks WHERE scene=? AND start<=? ORDER BY start",
        (key, start),
    ).fetchall()


def enqueue(db, key, start, end, facts):
    thresholds = load_agent(profile_agent.ROOT)[0]["thresholds"]
    last = not db.execute(
        "SELECT 1 FROM blocks WHERE scene=? AND start>?", (key, start)
    ).fetchone()
    names = {
        w
        for (w,) in db.execute(
            "SELECT DISTINCT speaker FROM source_lines WHERE scene=? AND num BETWEEN ? AND ?",
            (key, 1 if last else start, end),
        )
    } - profiles.EXCLUDED
    names.update(f["name"] for f in facts)
    for name in sorted(names):
        since = db.execute(
            """SELECT coalesce(max(last),0) FROM agent2_tasks JOIN blocks USING(scene,start)
            WHERE scene=? AND person=? AND start<?""",
            (key, name, start),
        ).fetchone()[0]
        count = db.execute(
            "SELECT count(*) FROM source_lines WHERE scene=? AND num>? AND num<=? AND speaker=?",
            (key, since, end, name),
        ).fetchone()[0]
        rows = [
            f
            for (raw,) in db.execute(
                "SELECT facts FROM agent2_runs WHERE scene=? AND person='' AND start>? AND start<=? AND state='done'",
                (key, since, start),
            )
            for f in json.loads(raw)
            if f["name"] == name
        ]
        reasons = []
        if count >= thresholds["dialogues"]:
            reasons.append("dialogues")
        if len(rows) >= thresholds["observations"]:
            reasons.append("observations")
        if sum(f["field"] == "行为观察" for f in rows) >= thresholds["behaviors"]:
            reasons.append("behavior")
        if any(
            f["status"] == "disputed"
            or f["field"] == "认知观察"
            or profiles.FIELDS.get(f["field"]) in ("认知边界", "人物关系")
            for f in rows
        ):
            reasons.append("review")
        if last and (rows or count >= 2):
            reasons.append("scene_end")
        if reasons:
            db.execute(
                "INSERT OR IGNORE INTO agent2_tasks VALUES(?,?,?,'pending',?)",
                (key, start, name, dump(reasons)),
            )


def consolidate(db, priority):
    db.execute("BEGIN")
    task = db.execute(
        """SELECT scene,start,person,last,reason FROM agent2_tasks JOIN blocks USING(scene,start)
        WHERE agent2_tasks.state='pending' ORDER BY scene=? DESC,agent2_tasks.rowid LIMIT 1""",
        (priority,),
    ).fetchone()
    if not task:
        return False
    key, start, name, end, reason = task
    before = snapshot(db, key, start)
    trace = {"model": MODEL, "reason": json.loads(reason)}
    try:
        facts = profile_agent.run(db, key, 1, 1, end, [], trace, name)
        state = "done"
    except ValueError:
        facts, state = [], "failed"
    db.commit()
    with db:
        db.execute("BEGIN IMMEDIATE")
        if before != snapshot(db, key, start):
            return True
        changed = db.execute(
            "UPDATE agent2_tasks SET state=? WHERE scene=? AND start=? AND person=? AND state='pending'",
            (state, key, start, name),
        ).rowcount
        if changed:
            db.execute(
                "INSERT OR REPLACE INTO agent2_runs VALUES(?,?,?,?,?,?)",
                (key, start, name, state, dump(facts), dump(trace)),
            )
    return True


def revisions(db, scene, end, resolve, who):
    # Consolidation may use any prior line, so only expose it on full prefixes.
    current = {}
    for name, raw in db.execute(
        """SELECT person,facts FROM agent2_runs a JOIN blocks USING(scene,start)
        WHERE scene=? AND last<=? AND a.state='done' AND person<>'' ORDER BY start""",
        (scene, end),
    ):
        if resolve(name) != who:
            continue
        for fact in json.loads(raw):
            # A topic identifies a revisable trait. Independent traits must coexist.
            field = fact["field"]
            identity = fact.get("topic") if field in profile_agent.STABLE else None
            k = (field, fact["target"], identity or fact["text"])
            if fact["status"] == "disputed":
                current.pop(k, None)
            elif profile_agent.visible([fact]):
                current[k] = fact
    return current.values()

"""Resumable, on-demand world projections, local unless explicitly confirmed."""

import json
import sqlite3
import threading
from contextlib import closing
from time import monotonic

from .knowledge_agent import dump, load_agent
from .world_agent import ROOT, investigate, local_model
from .world_snapshot import snapshot
from .world_state import collect, digest

LOCK = threading.Lock()
DDL = """
CREATE TABLE IF NOT EXISTS agent3_tasks(
 world TEXT, task TEXT, phase TEXT, state TEXT, result TEXT, PRIMARY KEY(world,task));
CREATE TABLE IF NOT EXISTS agent3_runs(
 world TEXT, task TEXT, duration REAL, trace TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS world_snapshots(
 world TEXT, revision INTEGER, dependency TEXT, body TEXT, PRIMARY KEY(world,dependency));
"""


def batches(rows):
    batch = []
    size = 0
    for row in rows:
        # Full text stays in the local archive. Bound the excerpt sent to a model.
        piece = dict(row, text=row["text"][:600])
        cost = len(dump(piece))
        if batch and size + cost > 2600:
            yield batch
            batch = []
            size = 0
        size += cost
        batch.append(piece)
    if batch:
        yield batch


def run_phase(db, world, phase, rows, history, model, version):
    verify(world)
    task = digest([phase, version, rows, history])
    args = (world.id, task)
    hit = db.execute(
        "SELECT result FROM agent3_tasks WHERE world=? AND task=? AND state='done'",
        args,
    ).fetchone()
    if hit:
        return json.loads(hit[0])
    with db:
        db.execute(
            "INSERT OR REPLACE INTO agent3_tasks VALUES(?,?,?,'running',NULL)",
            (*args, phase),
        )
    trace = []
    start = monotonic()
    state = "failed"
    result = []
    try:
        result = investigate(rows, phase, model, trace, history)
        state = "done"
        return result
    finally:
        with db:
            db.execute(
                "UPDATE agent3_tasks SET state=?,result=? WHERE world=? AND task=?",
                (state, dump(result), *args),
            )
            db.execute(
                "INSERT INTO agent3_runs VALUES(?,?,?,?,?)",
                (*args, monotonic() - start, dump(trace), state),
            )


def verify(world):
    with closing(world.connect()) as db:
        if not db.execute(
            "SELECT 1 FROM worlds WHERE id=? AND revision=?", (world.id, world.rev)
        ).fetchone():
            raise ValueError("世界线已变化，请重新载入。")


def build(world, knowledge, mode="offline", model=None, confirmed=None):
    if mode not in ("offline", "local", "cloud"):
        raise ValueError("无效的整合模式")
    if not LOCK.acquire(blocking=False):
        raise ValueError("另一项世界整合正在进行，请稍后重试。")
    try:
        verify(world)
        groups = collect(world, knowledge)
        rows = [r for g in groups for r in g]
        # Cloud analysis is limited to the exact reviewed records, including tool lookups.
        review = [dict(r, text=r["text"][:300]) for r in rows if r["kind"] != "原文"][
            -24:
        ]
        if mode == "cloud" and (not model or not confirmed or confirmed != review):
            raise ValueError("云端资料已变化或未确认，请重新查看。")
        version = "offline-v1"
        if mode != "offline":
            try:
                import mcp  # noqa: F401

                version = load_agent(ROOT)[-1] + mode
            except ImportError as exc:
                raise RuntimeError("模型整合需要安装 jsonschema 和 mcp") from exc
        dep = digest([world.rev, version, rows, bool(world.graph.get("epilogue"))])
        with closing(
            sqlite3.connect(world.path.with_name("world_state.sqlite3"), timeout=10)
        ) as db:
            db.executescript(DDL)
            hit = db.execute(
                "SELECT body FROM world_snapshots WHERE world=? AND dependency=?",
                (world.id, dep),
            ).fetchone()
            if hit:
                verify(world)
                return json.loads(hit[0])
            proposals = []
            if mode != "offline":
                model = model or local_model
                if mode == "local":
                    for group in groups:
                        earlier = []
                        for batch in batches(group):
                            proposals.extend(
                                run_phase(
                                    db, world, "scene", batch, earlier, model, version
                                )
                            )
                            earlier.extend(batch)
                materials = (
                    review
                    if mode == "cloud"
                    else [r for r in rows if r["kind"] != "原文"]
                )
                # Feed scene inferences as explicitly provisional leads, retaining original IDs.
                leads = {}
                for p in proposals:
                    leads.setdefault(p["refs"][0], []).append(
                        {"kind": p["kind"], "text": p["text"]}
                    )
                route = [
                    dict(r, 候选=leads[r["id"]][:2]) if r["id"] in leads else r
                    for r in (rows if mode == "local" else review)
                    if r["kind"] != "原文" or r["id"] in leads
                ]
                prior = []
                for batch in batches(route):
                    proposals.extend(
                        run_phase(db, world, "route", batch, prior, model, version)
                    )
                    prior.extend(batch)
                if mode == "cloud":
                    focus = list(batches(materials))[-1]
                    proposals.extend(
                        run_phase(
                            db, world, "snapshot", focus, materials, model, version
                        )
                    )
            result = snapshot(world, rows, proposals, mode)
            result["review"] = review
            result["dependency"] = dep
            if mode != "offline" and digest(collect(world, knowledge)) != digest(
                groups
            ):
                raise ValueError("上游知识已变化，请重新整合。已完成的相同任务可复用。")
            verify(world)
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO world_snapshots VALUES(?,?,?,?)",
                    (world.id, world.rev, dep, dump(result)),
                )
            return result
    finally:
        LOCK.release()


def handle(world, knowledge, data, api_key):
    mode = data.get("mode", "offline")
    model = None
    if mode == "cloud":
        if not api_key or data.get("send") is not True:
            raise ValueError("请先确认云端分析并配置 DeepSeek。")
        from .deepseek import DeepSeek

        def model(system, task, budget):
            return DeepSeek(api_key).complete(
                "世界整合", system, task, budget["max_output_tokens"]
            )

    try:
        return build(world, knowledge, mode, model, data.get("confirmed"))
    except sqlite3.Error as exc:
        raise RuntimeError("无法读取或保存世界状态，请稍后重试。") from exc

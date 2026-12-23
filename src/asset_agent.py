"""Agent 10. Deterministic, read-only selection with no model dependency."""

import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from . import media_rules as rules
from .knowledge_agent import load_agent
from .knowledge_mcp import call_tools
from .media import digest, safe, stamp
from .storage import readonly

ROOT = Path(__file__).resolve().parents[1] / "agents" / "asset-manager"
KINDS = {
    "sprite": "sprite",
    "background": "background",
    "cg": "cg",
    "bgm": "bgm",
    "se": "sfx",
    "voice": "voice",
}
FIELDS = {
    "sprite": {"character", "expression", "outfit", "pose", "tags"},
    "background": {"location", "time", "weather", "mood", "season", "lighting", "tags"},
    "bgm": {"mood", "tags"},
    "se": {"effect", "tags"},
    "voice": set(),
    "cg": set(),
}


@dataclass
class Scope:
    items: dict
    current: set
    speaker: str
    text: str
    status: str
    hashes: dict = field(default_factory=dict)
    vectors: dict = field(default_factory=dict)
    recipes: dict = field(default_factory=dict)
    scores: dict = field(default_factory=dict)
    previous: dict = field(default_factory=dict)
    visual_path: Path | None = None


def scope(game, scene, line, lower=1):
    """Freeze an authorized scene range before opening the in-process server."""
    lines = game.book.get(scene) if isinstance(scene, str) else None
    if (
        not lines
        or type(line) is not int
        or type(lower) is not int
        or not 1 <= lower <= line <= len(lines)
    ):
        raise ValueError("请指定有效的已读场景区间")
    result = Scope({}, set(), *lines[line - 1], "unindexed")
    path = game.folder / "assets.sqlite3"
    if not path.is_file():
        return result
    checked = {}

    def fresh(source, version):
        key = (source, version)
        if key not in checked:
            p = game.root / source
            try:
                checked[key] = (
                    p.resolve().is_relative_to(game.root.resolve())
                    and p.is_file()
                    and safe(p)
                    and stamp(p) == version
                )
            except OSError:
                checked[key] = False
        return checked[key]

    with closing(readonly(path)) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT value FROM settings WHERE key='scripts'").fetchone()
        proof = json.loads(row[0]).get(scene) if row else None
        if (
            not proof
            or not fresh(*proof[:2])
            or proof[2] != digest(json.dumps(lines).encode())
        ):
            result.status = "rescan"
            return result
        from .gwl_media import annotations

        imported = annotations(game, scene, lines, lower, line)
        result.status = "ready"
        rows = db.execute(
            """SELECT a.id,a.kind,a.source,a.stamp,a.labels,a.tags,a.meta,l.line,l.speaker,a.hash,
        EXISTS(SELECT 1 FROM bindings b WHERE b.id=a.id AND b.hash=a.hash)
        FROM links l JOIN assets a ON a.id=l.id AND a.kind=l.kind
        WHERE l.scene=? AND l.line BETWEEN ? AND ? ORDER BY l.line DESC,a.id""",
            (scene, lower, line),
        )
        for ident, kind, source, version, labels, tags, meta, n, who, h, manual in rows:
            if kind in ("voice", "cg") and (n != line or who != result.speaker):
                continue
            if not fresh(source, version):
                result.status = "rescan"
                continue
            result.hashes[ident] = h
            if n == line:
                result.current.add(ident)
            if ident not in result.items:
                effective = json.loads(labels)
                if not manual:
                    effective.update(imported.get((n, kind, h), {}))
                result.items[ident] = {
                    "id": ident,
                    "kind": kind,
                    "labels": effective,
                    "manual": bool(manual),
                    "tags": json.loads(tags),
                    "meta": json.loads(meta),
                }
    for item in result.items.values():
        if item["labels"].get("layer") in ("body", "face"):
            item["layer"] = item["labels"]["layer"]
            item["group"] = item["labels"].get("group")
    from . import visual

    # Enrich a separate snapshot so an unreadable optional index cannot break playback.
    if (game.folder / "visual.sqlite3").is_file():
        enriched = Scope(
            {k: v.copy() for k, v in result.items.items()},
            result.current,
            result.speaker,
            result.text,
            result.status,
            result.hashes.copy(),
        )
        try:
            visual.enrich(game, enriched)
            visual.compose_options(enriched)
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            return result
        return enriched
    return result


def validate(req):
    if not isinstance(req, dict) or set(req) - {
        "kind",
        "query",
        "original",
        "speaker",
        "text",
    }:
        raise ValueError("素材需求字段无效")
    kind = req.get("kind")
    query = req.get("query", {})
    if (
        not isinstance(kind, str)
        or kind not in FIELDS
        or not isinstance(query, dict)
        or set(query) - FIELDS[kind]
    ):
        raise ValueError("素材类别或查询条件无效")
    if not all(
        isinstance(v, str) and 0 < len(v.strip()) <= 100 for v in query.values()
    ):
        raise ValueError("素材标签无效")
    if type(req.get("original", False)) is not bool or (
        kind not in ("voice", "cg") and "original" in req
    ):
        raise ValueError("原作回放标记无效")
    for k, limit in (("speaker", 100), ("text", 2000)):
        if k in req and (
            kind != "voice" or not isinstance(req[k], str) or len(req[k]) > limit
        ):
            raise ValueError("原句参数无效")


def evaluate(view, req):
    validate(req)
    kind = req["kind"]
    items = [x for x in view.items.values() if x["kind"] == kind]
    if kind in ("voice", "cg"):
        if not req.get("original") or len(items) != 1:
            items = []
        if kind == "voice" and (req.get("speaker"), req.get("text")) != (
            view.speaker,
            view.text,
        ):
            items = []
    if kind in ("sprite", "background") and view.vectors:
        from .visual import rank

        match = rank(view, kind, req.get("query", {}), items)
    else:
        match = rules.rank(items, kind, req.get("query", {}), view.current)
    result = {
        "kind": kind,
        "decision": match["decision"],
        "score": match["score"],
        "asset_id": (match["item"] or {}).get("id"),
    }
    load_agent(ROOT)[3].validate(result)
    return result


def server_for(view, allowed=None):
    from .asset_mcp import build

    cfg = load_agent(ROOT)[0]
    tools = set(cfg["core_tools"]).union(*cfg["optional"].values())
    if allowed is not None:
        tools.intersection_update(allowed)
    return build(view, tools, cfg["max_results"])


def plan(game, data):
    cfg, _, _, validator, revision = load_agent(ROOT)
    requests = data.get("requests")
    if not isinstance(requests, list) or not 1 <= len(requests) <= cfg["max_tools"]:
        raise ValueError("每批需要 1 至 16 项素材需求")
    calls = []
    for req in requests:
        validate(req)
        name = "asset.get_" + KINDS[req["kind"]]
        args = {k: v for k, v in req.items() if k not in ("kind", "query")}
        if req.get("query"):
            args["filters"] = req["query"]
        calls.append((name, args))
    names = {name for name, _ in calls}
    active = [k for k, tools in cfg["optional"].items() if names.intersection(tools)]
    view = scope(game, data.get("scene"), data.get("line"), data.get("lower", 1))
    from .visual import prepare

    for req in requests:
        prepare(view, req)
    results = asyncio.run(call_tools(server_for(view, names), calls))
    output = []
    for rows in results:
        if len(rows) != 1:
            raise ValueError("素材工具未返回唯一决策")
        validator.validate(rows[0])
        output.append(rows[0])
    return {
        "agent": cfg["id"],
        "revision": revision,
        "skills": cfg["required"] + active,
        "status": view.status,
        "results": output,
    }

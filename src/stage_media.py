"""Resolve Agent 8 cues against Agent 10's read-only, route-scoped catalogue."""

import sqlite3
import zlib
from pathlib import PurePosixPath

from . import asset_agent
from .media import Library

MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
}


def route_view(game, w):
    if not game or not (game.folder / "assets.sqlite3").is_file():
        return asset_agent.Scope({}, set(), "", "", "unindexed")
    view = asset_agent.Scope({}, set(), "", "", "unindexed")
    for scene, lo, hi in w.ranges:
        if game.book.get(scene) != w.book.get(scene):
            return asset_agent.Scope({}, set(), "", "", "rescan")
        part = asset_agent.scope(game, scene, hi, lo)
        if part.status != "ready":
            return asset_agent.Scope({}, set(), "", "", part.status)
        view.status = part.status
        view.current = part.current
        view.hashes.update(part.hashes)
        view.items.update(
            {
                k: v
                for k, v in part.items.items()
                if v["kind"] in ("background", "sprite", "bgm", "se")
            }
        )
    return view


def resolve(game, w, turn, *, view=None):
    view = view or route_view(game, w)
    if view.status != "ready":
        return {"status": view.status}
    restored = set()
    hashes = {}
    stage = turn["presentation"]
    allowed = set()
    fallback = set()

    def pick(slot, kind, **query):
        if not all(
            isinstance(v, str) and 0 < len(v.strip()) <= 100 for v in query.values()
        ):
            return None
        request = {"kind": kind, "query": query}
        preferred = turn.get("media", {}).get(slot)
        if preferred:
            # A file fingerprint is a preference, never permission to widen the scene.
            matches = {
                i: x
                for i, x in view.items.items()
                if x["kind"] == kind and view.hashes[i] == preferred
            }
            if matches:
                sub = asset_agent.Scope(matches, view.current, "", "", "ready")
                picked = asset_agent.evaluate(sub, request)["asset_id"]
                if picked:
                    restored.add(picked)
                    allowed.add(picked)
                    hashes[slot] = preferred
                    return picked
        result = asset_agent.evaluate(view, request)
        ident = result["asset_id"]
        if ident:
            hashes[slot] = view.hashes[ident]
            allowed.add(ident)
            if result["decision"] == "fallback":
                fallback.add(ident)
        return ident

    background = pick("background", "background", location=stage["scene"])
    bgm = pick("bgm", "bgm", mood=stage["mood"])
    sprites = {}
    effects = []
    for i, (row, cue) in enumerate(zip(turn["lines"], stage["cues"], strict=True)):
        who = row["speaker"]
        expression = cue["expression"]
        if who != "旁白":
            variants = sprites.setdefault(who, {})
            if expression not in variants:
                variants[expression] = pick(
                    f"sprite{i}", "sprite", character=who, expression=expression
                )
        effects.append(
            pick(f"se{i}", "se", effect=cue["effect"]) if cue.get("effect") else None
        )
    for i, who in enumerate(turn.get("actors", [])):
        if who not in sprites:
            default = pick(f"actor{i}", "sprite", character=who)
            if default:
                sprites[who] = {"": default}
    return {
        "status": view.status,
        "hashes": hashes,
        "restored": sorted(restored),
        "background": background,
        "bgm": bgm,
        "effects": effects,
        "sprites": sprites,
        "assets": sorted(allowed),
        "fallback": sorted(fallback),
    }


def handle(game, w, data, count):
    back = data.get("back")
    if type(back) != int or not 0 <= back < count:
        raise ValueError("演出回合不存在")
    turn = w.turns[-1 - back]
    if not turn.get("presentation"):
        raise ValueError("本回合没有演出")
    try:
        if data["action"] == "play-voice":
            from .voice import render
            return render(game, w, turn, data)
        plan = resolve(game, w, turn)
        plan.pop("hashes", None)
        if data["action"] == "play-media":
            return plan
        ident = data.get("asset")
        if not isinstance(ident, str) or ident not in plan.get("assets", []):
            raise ValueError("当前演出没有此素材")
        lib = Library(game.root, game.folder)
        rows = lib.listing(ident=ident)
        if not rows:
            raise ValueError("素材已移除")
        row = rows[0]
        mime = MIME.get(PurePosixPath(row["member"] or row["source"]).suffix.lower())
        if not mime:
            raise ValueError("不支持此素材格式")
        return mime, lib.read(ident)
    except (OSError, sqlite3.Error, zlib.error) as exc:
        raise ValueError("素材读取失败，请重新扫描") from exc

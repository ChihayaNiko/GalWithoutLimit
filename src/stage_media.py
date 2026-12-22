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


def resolve(game, w, turn):
    if not game or not (game.folder / "assets.sqlite3").is_file():
        return {"status": "unindexed"}
    view = asset_agent.Scope({}, set(), "", "", "unindexed")
    for scene, lo, hi in w.ranges:
        if game.book.get(scene) != w.book.get(scene):
            return {"status": "rescan"}
        part = asset_agent.scope(game, scene, hi, lo)
        if part.status != "ready":
            return {"status": part.status}
        view.status = part.status
        view.current = part.current
        view.items.update(
            {
                k: v
                for k, v in part.items.items()
                if v["kind"] in ("background", "sprite", "bgm", "se")
            }
        )
    stage = turn["presentation"]
    allowed = set()
    fallback = set()

    def pick(kind, **query):
        if not all(
            isinstance(v, str) and 0 < len(v.strip()) <= 100 for v in query.values()
        ):
            return None
        result = asset_agent.evaluate(view, {"kind": kind, "query": query})
        ident = result["asset_id"]
        if ident:
            allowed.add(ident)
            if result["decision"] == "fallback":
                fallback.add(ident)
        return ident

    background = pick("background", location=stage["scene"])
    bgm = pick("bgm", mood=stage["mood"])
    sprites = {}
    effects = []
    for row, cue in zip(turn["lines"], stage["cues"], strict=True):
        who = row["speaker"]
        expression = cue["expression"]
        if who != "旁白":
            variants = sprites.setdefault(who, {})
            if expression not in variants:
                variants[expression] = pick(
                    "sprite", character=who, expression=expression
                )
        effects.append(pick("se", effect=cue["effect"]) if cue.get("effect") else None)
    for who in turn.get("actors", []):
        if who not in sprites:
            default = pick("sprite", character=who)
            if default:
                sprites[who] = {"": default}
    return {
        "status": view.status,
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
        plan = resolve(game, w, turn)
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

"""Portable references only. Local IDs, paths and media bytes never cross devices."""

import json
import re
import sqlite3
from contextlib import closing

from .gwl import check, shape
from .storage import readonly

HASH = re.compile(r"[0-9a-f]{64}")
EFFECT = re.compile(r"[\w -]{1,32}")
LABEL = re.compile(r"[\w ·（）()、，-]{1,100}")
FIELDS = {
    "background": {"location", "time", "weather", "season", "mood", "tags"},
    "sprite": {"character", "expression", "pose", "outfit", "tags"},
    "bgm": {"mood", "tags"},
    "se": {"effect", "tags"},
}


EXTRA = {"background": {"lighting"}, "sprite": {"hair", "eyes", "layer", "group"}}
SCENE = {"weather", "time", "lighting", "season"}
CUE = {"pose", "outfit"}


def safe_label(value):
    return (
        isinstance(value, str)
        and bool(value.strip())
        and bool(LABEL.fullmatch(value))
        and not re.search(r"[A-Za-z0-9]{60}", value)
    )


def collect(game, book, knowledge_db):
    from .media import digest, safe, stamp

    if game is None or not (game.folder / "assets.sqlite3").is_file():
        return []
    records = {}
    items = {}
    hashes = {}
    valid = {}

    def fresh(source, version):
        if source not in valid:
            path = game.root / source
            try:
                valid[source] = (
                    path.resolve().is_relative_to(game.root.resolve())
                    and path.is_file()
                    and safe(path)
                    and stamp(path) == version
                )
            except OSError:
                valid[source] = False
        return valid[source]

    with closing(readonly(game.folder / "assets.sqlite3")) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT value FROM settings WHERE key='scripts'").fetchone()
        if not row:
            return []
        scripts = json.loads(row[0])
        approved = {
            scene
            for scene, (source, version, h) in scripts.items()
            if scene in book
            and fresh(source, version)
            and digest(json.dumps(book[scene]).encode()) == h
        }
        previous = None
        imported = {}
        rows = db.execute("""SELECT l.scene,l.line,a.kind,a.hash,a.labels,a.source,a.stamp,a.id,
            EXISTS(SELECT 1 FROM bindings b WHERE b.id=a.id AND b.hash=a.hash)
            FROM links l JOIN assets a ON a.id=l.id AND a.kind=l.kind
            WHERE a.kind IN ('sprite','background','bgm','se') ORDER BY l.scene,l.line,a.id""")
        for scene, n, kind, h, raw, source, version, ident, manual in rows:
            if scene not in approved or not fresh(source, version):
                continue
            if previous != scene:
                imported = _annotations(
                    knowledge_db, scene, book[scene], 1, len(book[scene])
                )
                previous = scene
            effective = json.loads(raw)
            if not manual:
                effective.update(imported.get((n, kind, h), {}))
            labels = {
                k: v
                for k, v in effective.items()
                if k in FIELDS[kind] | EXTRA.get(kind, set()) and safe_label(v)
            }
            key = (scene, n, kind, h)
            if kind in EXTRA:
                items[key] = dict(id=ident, kind=kind, labels=effective, manual=manual)
                hashes[key] = h
            records[key] = {
                "scene": scene,
                "line": n,
                "kind": kind,
                "hash": h,
                "labels": labels,
            }
            check(len(records) <= 100000, "素材映射过多，可关闭映射后导出。")
    if items and (game.folder / "visual.sqlite3").is_file():
        from . import visual
        from .asset_agent import Scope

        view = Scope(items, set(), "", "", "ready", hashes)
        try:
            visual.enrich(game, view, labels_only=True)
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            return list(records.values())
        for key, item in items.items():
            kind = item["kind"]
            labels = dict(item["labels"])
            if item.get("layer"):
                labels.update(layer=item["layer"], group=item.get("group"))
            records[key]["labels"] = {
                k: v
                for k, v in labels.items()
                if k in FIELDS[kind] | EXTRA[kind] and safe_label(v)
            }
    return list(records.values())


def library_version(records):
    return 3 if any(set(r["labels"]) - FIELDS[r["kind"]] for r in records) else 2


def validate_library(records, scenes, book, version=2):
    check(isinstance(records, list) and 0 < len(records) <= 100000)
    seen = set()
    for row in records:
        shape(row, "scene line kind hash labels")
        scene, n, kind, h, labels = (
            row[k] for k in ("scene", "line", "kind", "hash", "labels")
        )
        check(
            isinstance(scene, str)
            and scene in scenes
            and type(n) is int
            and 1 <= n <= len(book[scene])
        )
        check(
            isinstance(kind, str)
            and kind in FIELDS
            and isinstance(h, str)
            and HASH.fullmatch(h)
        )
        check(
            isinstance(labels, dict)
            and set(labels)
            <= (FIELDS[kind] | (EXTRA.get(kind, set()) if version == 3 else set()))
            and labels.get("layer", "complete") in ("body", "face", "complete")
            and all(safe_label(v) for v in labels.values())
        )
        key = (scene, n, kind, h)
        check(key not in seen)
        seen.add(key)


def store(db, records, scenes):
    if not records:
        return 0
    db.execute("""CREATE TABLE IF NOT EXISTS gwl_media(
    scene TEXT, script TEXT, line INTEGER, kind TEXT, hash TEXT, labels TEXT,
    PRIMARY KEY(scene,script,line,kind,hash))""")
    return db.executemany(
        """INSERT INTO gwl_media VALUES(?,?,?,?,?,?)
        ON CONFLICT(scene,script,line,kind,hash) DO UPDATE SET labels=excluded.labels
        WHERE gwl_media.labels='{}' AND excluded.labels<>'{}' """,
        [
            (
                r["scene"],
                scenes[r["scene"]],
                r["line"],
                r["kind"],
                r["hash"],
                json.dumps(r["labels"]),
            )
            for r in records
        ],
    ).rowcount


def annotations(game, scene, lines, lo, hi):
    knowledge = getattr(game, "knowledge", None)
    if not knowledge or not knowledge.path.is_file():
        return {}
    with closing(readonly(knowledge.path)) as db:
        return _annotations(db, scene, lines, lo, hi)


def _annotations(db, scene, lines, lo, hi):
    from .gwl_knowledge import fingerprint

    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='gwl_media'"
    ).fetchone():
        return {}
    return {
        (n, k, h): json.loads(labels)
        for n, k, h, labels in db.execute(
            "SELECT line,kind,hash,labels FROM gwl_media WHERE scene=? AND script=? AND line BETWEEN ? AND ?",
            (scene, fingerprint(lines), lo, hi),
        )
    }


def pack(turns, game=None, w=None):
    from .stage_media import resolve, route_view

    view = route_view(game, w) if game and w else None
    result = []
    for turn in turns:
        hashes = turn.get("media", {})
        if not hashes and view and view.status == "ready":
            hashes = resolve(game, w, turn, view=view)["hashes"]
        effects = {
            str(i): c["effect"]
            for i, c in enumerate(turn["presentation"]["cues"])
            if c.get("effect")
        }
        stage = turn["presentation"]
        info = {k: stage[k] for k in SCENE if safe_label(stage.get(k))}
        cues = {
            str(i): {k: c[k] for k in CUE if safe_label(c.get(k))}
            for i, c in enumerate(stage["cues"])
        }
        if any(cues.values()):
            info["cues"] = {k: v for k, v in cues.items() if v}
        row = {"hashes": hashes, "effects": effects}
        if info:
            row["visual"] = info
        result.append(row)
    return (
        result
        if any(r["hashes"] or r["effects"] or "visual" in r for r in result)
        else []
    )


def unpack(records, turns, version=2):
    check(isinstance(records, list) and len(records) == len(turns))
    count = 0
    for row, turn in zip(records, turns, strict=True):
        if version == 3 and isinstance(row, dict) and "visual" in row:
            shape(row, "hashes effects visual")
            info = row["visual"]
            check(isinstance(info, dict) and info and set(info) <= SCENE | {"cues"})
            stage = turn["presentation"]
            for k in SCENE.intersection(info):
                check(safe_label(info[k]) and len(info[k]) <= 40)
                stage[k] = info[k]
                count += 1
            extra = info.get("cues", {})
            check(
                isinstance(extra, dict)
                and set(extra) <= {str(i) for i in range(len(stage["cues"]))}
            )
            for i, fields in extra.items():
                check(
                    isinstance(fields, dict)
                    and fields
                    and set(fields) <= CUE
                    and all(safe_label(v) and len(v) <= 40 for v in fields.values())
                )
                stage["cues"][int(i)].update(fields)
                count += len(fields)
        else:
            shape(row, "hashes effects")
        hashes, effects = row["hashes"], row["effects"]
        check(isinstance(hashes, dict) and isinstance(effects, dict))
        cues = turn["presentation"]["cues"]
        slots = {"background", "bgm"} | {
            f"actor{i}" for i in range(len(turn["actors"]))
        }
        for i, cue in enumerate(cues):
            slots.add(f"sprite{i}")
            if str(i) in effects:
                tag = effects[str(i)]
                check(isinstance(tag, str) and EFFECT.fullmatch(tag) and tag.strip())
                cue["effect"] = tag
                slots.add(f"se{i}")
        check(set(effects) <= {str(i) for i in range(len(cues))})
        check(
            set(hashes) <= slots
            and all(isinstance(v, str) and HASH.fullmatch(v) for v in hashes.values())
        )
        turn["media"] = hashes
        count += len(hashes) + len(effects)
    check(count > 0)
    return count

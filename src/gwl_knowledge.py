"""Portable derived notes and dossiers. Evidence is resolved from local scripts."""

import base64
import gzip
import hashlib
import json
from contextlib import closing

from . import gwl_media, profiles
from .gwl import LIMIT, check, file_content, maximum, shape, text, unique
from .knowledge import KINDS, PORTRAIT_VERSION, windows
from .worldlines import dump

MAGIC = b"GWLK1\n"
PREFIX = base64.b64encode(MAGIC).decode()
EXPANDED = 32 * 1024 * 1024
FIELDS = "name field target text refs"


def fingerprint(lines):
    return hashlib.sha256(dump(lines).encode()).hexdigest()


def verify_source(db, book, hashes):
    for scene, digest in hashes.items():
        rows = db.execute(
            "SELECT speaker,body FROM source_lines WHERE scene=? ORDER BY num", (scene,)
        )
        check(
            scene in book and fingerprint(book[scene]) == digest,
            "资料包与当前游戏或脚本版本不匹配，请选择对应游戏。",
        )
        check(
            fingerprint(rows.fetchall()) == digest,
            "本机脚本索引尚未同步，请在扫描完成后重试。",
        )


def facts(raw, revision=False):
    keep = FIELDS.split() + ["topic"] + (["status"] if revision else [])
    return [
        {k: f[k] for k in keep if k in f and (k != "topic" or f[k])}
        for f in json.loads(raw)
        if f.get("field") in profiles.FIELDS
        and (not revision or f.get("status") in ("observed", "supported", "disputed"))
    ]


def export(db, book, game=None):
    blocks, hashes = [], {}
    for scene, start in db.execute(
        "SELECT scene,start FROM blocks WHERE state='done' ORDER BY scene,start"
    ):
        if scene not in book:
            continue
        if scene not in hashes:
            hashes[scene] = fingerprint(book[scene])
        key = (scene, start)
        tags = {}
        for (raw,) in db.execute(
            "SELECT body FROM agent1_facts WHERE scene=? AND start=? AND confirmed=1",
            key,
        ):
            f = json.loads(raw)
            tags[f["summary"], tuple(f["refs"])] = f.get("tag")
        notes = []
        for kind, people, summary, refs in db.execute(
            "SELECT kind,people,summary,refs FROM notes WHERE scene=? AND start=? ORDER BY rowid",
            key,
        ):
            refs = json.loads(refs)
            notes.append(
                {
                    "kind": kind,
                    "people": json.loads(people),
                    "summary": summary,
                    "refs": refs,
                    "tag": tags.get((summary, tuple(refs))),
                }
            )
        portrait = db.execute(
            "SELECT facts FROM portraits WHERE scene=? AND start=? AND state='done'",
            key,
        ).fetchone()
        history = any(
            row[0]
            for row in db.execute(
                """SELECT json_extract(trace,'$.history') FROM agent1_runs WHERE scene=? AND start=?
          UNION ALL SELECT json_extract(trace,'$.history') FROM agent2_runs WHERE scene=? AND start=? AND person=''""",
                key + key,
            )
        )
        revisions = [
            f
            for (raw,) in db.execute(
                "SELECT facts FROM agent2_runs WHERE scene=? AND start=? AND person<>'' AND state='done'",
                key,
            )
            for f in facts(raw, True)
        ]
        blocks.append(
            {
                "scene": scene,
                "start": start,
                "history": history,
                "notes": notes,
                "portrait": facts(portrait[0]) if portrait else None,
                "revisions": revisions,
            }
        )
    media = gwl_media.collect(game, book, db)
    check(blocks or media, "还没有可导出的资料，请先扫描游戏素材或完成剧情分析。")
    for scene in {m["scene"] for m in media}:
        hashes[scene] = fingerprint(book[scene])
    verify_source(db, book, hashes)
    obj = {"kind": "knowledge", "version": 1, "scenes": hashes, "blocks": blocks}
    if media:
        obj.update(version=gwl_media.library_version(media), media=media)
    validate(obj, book)
    raw = dump(obj).encode()
    maximum("资料包解压字节数", len(raw), EXPANDED)
    blob = MAGIC + gzip.compress(raw, mtime=0)
    maximum("资料包字节数", len(blob), LIMIT)
    return {
        "file": base64.b64encode(blob).decode(),
        "count": len(blocks),
        "mediaCount": len(media),
    }


def validate(obj, book):
    check(isinstance(obj, dict))
    extended = obj.get("version") in (2, 3)
    shape(obj, "kind version scenes blocks" + (" media" if extended else ""))
    check(
        obj["kind"] == "knowledge"
        and type(obj["version"]) is int
        and obj["version"] in (1, 2, 3)
    )
    hashes, blocks = obj["scenes"], obj["blocks"]
    check(
        isinstance(hashes, dict) and isinstance(blocks, list) and (blocks or extended)
    )
    ranges = {}
    for scene in hashes:
        check(scene in book, "请先选择与资料包对应的原作。")
        ranges[scene] = {s: (lo, end) for s, lo, end, _ in windows(book[scene])}
    if extended:
        gwl_media.validate_library(obj["media"], hashes, book, obj["version"])
    seen = set()
    for b in blocks:
        shape(b, "scene start history notes portrait revisions")
        scene, start = b["scene"], b["start"]
        check(
            isinstance(scene, str)
            and scene in ranges
            and type(start) is int
            and start in ranges[scene]
        )
        check((scene, start) not in seen and type(b["history"]) is bool)
        seen.add((scene, start))
        lo, end = ranges[scene][start]
        for field in ("notes", "portrait", "revisions"):
            rows = b[field]
            if rows is None and field == "portrait":
                continue
            check(isinstance(rows, list) and len(rows) <= 256)
            for f in rows:
                check(isinstance(f, dict))
                refs = f.get("refs")
                check(
                    isinstance(refs, list)
                    and 0 < len(refs) <= 128
                    and all(type(i) is int and 1 <= i <= end for i in refs)
                )
                check(refs == sorted(set(refs)))
                if field != "revisions":
                    check(refs[-1] >= start and (refs[0] >= lo or b["history"]))
                if field == "notes":
                    shape(f, "kind people summary refs tag")
                    check(
                        f["kind"] in KINDS
                        and f["tag"] in (None, "promise", "disclosure", "event")
                    )
                    text(f["summary"], 256)
                    check(isinstance(f["people"], list) and len(f["people"]) <= 64)
                    for name in f["people"]:
                        text(name, 128)
                else:
                    shape(
                        f,
                        FIELDS
                        + (" topic" if "topic" in f else "")
                        + (" status" if field == "revisions" else ""),
                    )
                    text(f["name"], 128)
                    text(f["text"], 512)
                    check(isinstance(f["target"], str) and len(f["target"]) <= 128)
                    check(isinstance(f["field"], str) and f["field"] in profiles.FIELDS)
                    if "topic" in f:
                        text(f["topic"], 128)
                    if field == "revisions":
                        check(f["status"] in ("observed", "supported", "disputed"))
    check(
        {s for s, _ in seen} | {r["scene"] for r in obj.get("media", [])} == set(hashes)
    )


def apply(db, blocks):
    added = 0
    for b in blocks:
        key = (b["scene"], b["start"])
        row = db.execute(
            "SELECT state FROM blocks WHERE scene=? AND start=?", key
        ).fetchone()
        check(row, "本机索引尚未就绪。")
        changed = row[0] != "done"
        trace = dump({"history": b["history"], "source": "gwl"})
        if changed:
            db.execute("UPDATE blocks SET state='done' WHERE scene=? AND start=?", key)
            db.execute(
                "INSERT OR REPLACE INTO agent1_runs VALUES(?,?,?)", (*key, trace)
            )
            for n in b["notes"]:
                db.execute(
                    "INSERT INTO notes VALUES(?,?,?,?,?,?,?)",
                    (
                        *key,
                        n["kind"],
                        dump(n["people"]),
                        n["summary"],
                        dump(n["refs"]),
                        "gwl",
                    ),
                )
                db.execute(
                    "INSERT INTO agent1_facts(scene,start,body,confirmed) VALUES(?,?,?,1)",
                    (*key, dump(dict(n, certainty="observed"))),
                )
        if (
            b["portrait"] is not None
            and not db.execute(
                "SELECT 1 FROM portraits WHERE scene=? AND start=?", key
            ).fetchone()
        ):
            changed = True
            db.execute(
                "INSERT OR IGNORE INTO agent2_runs VALUES(?,?,'','done','[]',?)",
                (*key, trace),
            )
            db.execute(
                "INSERT INTO portraits(scene,start,state,facts,revision) VALUES(?,?,'done',?,?)",
                (*key, dump(b["portrait"]), PORTRAIT_VERSION),
            )
        by_name = {}
        for f in b["revisions"]:
            by_name.setdefault(f["name"], []).append(f)
        for name, rows in by_name.items():
            changed |= bool(
                db.execute(
                    "INSERT OR IGNORE INTO agent2_runs VALUES(?,?,?,'done',?,?)",
                    (*key, name, dump(rows), trace),
                ).rowcount
            )
        added += int(changed)
    return added


def handle(data, book, knowledge, game=None):
    check(knowledge.path.exists(), "请先选择对应游戏，等待本机剧本扫描完成。")
    action = data["action"]
    with closing(knowledge.connect()) as db, db:
        if action == "gwl-knowledge-export":
            db.execute("BEGIN")
            return export(
                db, book, game if data.get("includeMedia", True) is True else None
            )
        raw = file_content(data, magic=MAGIC, expanded=EXPANDED)
        try:
            obj = json.loads(raw, object_pairs_hook=unique)
            dump(obj).encode(
                "utf-8"
            )  # Reject unpaired escaped surrogates before SQLite.
            validate(obj, book)
        except (RecursionError, UnicodeError) as exc:
            raise ValueError("资料包内容无效。") from exc
        db.execute("BEGIN IMMEDIATE" if action == "gwl-import" else "BEGIN")
        verify_source(db, book, obj["scenes"])
        blocks = obj["blocks"]
        result = {
            "kind": "knowledge",
            "compatible": True,
            "mediaCount": len(obj.get("media", [])),
            "count": len(blocks),
            "notes": sum(len(b["notes"]) for b in blocks),
            "profiles": sum(b["portrait"] is not None for b in blocks),
        }
        if action == "gwl-import":
            result["added"] = apply(db, blocks)
            result["mediaAdded"] = gwl_media.store(
                db, obj.get("media", []), obj["scenes"]
            )
        return result

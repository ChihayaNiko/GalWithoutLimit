"""Local save schema, copy-on-branch history and verified backup bundles."""

import hashlib
import json
import logging
import shutil
import sqlite3
import tempfile
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

VERSION = 1
LOCK = threading.RLock()
DB = "worldlines.sqlite3"
FILES = {
    DB,
    "source.json",
    "cursor.json",
    "observations.jsonl",
    "paused",
    "identity.json",
}
DDL = [
    """CREATE TABLE IF NOT EXISTS worlds(id TEXT PRIMARY KEY,name TEXT,parent TEXT,graph TEXT,revision INTEGER)""",
    """CREATE TABLE payloads(id INTEGER PRIMARY KEY, item TEXT NOT NULL)""",
    """CREATE TABLE history(world TEXT REFERENCES worlds(id) ON DELETE CASCADE,seq INTEGER NOT NULL,payload INTEGER NOT NULL REFERENCES payloads(id),PRIMARY KEY(world,seq))""",
    "CREATE INDEX history_refs ON history(payload)",
    """CREATE TABLE vectors(payload INTEGER REFERENCES payloads(id) ON DELETE CASCADE, paragraph INTEGER,version TEXT,vector BLOB,PRIMARY KEY(payload,paragraph))""",
    """CREATE VIEW log AS SELECT h.world,h.seq,p.item FROM history h JOIN payloads p ON p.id=h.payload""",
    """CREATE VIEW embeddings AS SELECT h.world,h.seq,v.paragraph,v.version,v.vector FROM history h JOIN vectors v ON h.payload=v.payload""",
    """CREATE TRIGGER add_log INSTEAD OF INSERT ON log BEGIN
 INSERT INTO payloads(item) VALUES(NEW.item);
 INSERT INTO history VALUES(NEW.world,NEW.seq,last_insert_rowid());
END""",
    """CREATE TRIGGER add_vector INSTEAD OF INSERT ON embeddings BEGIN
 INSERT INTO vectors VALUES((SELECT payload FROM history WHERE world=NEW.world AND seq=NEW.seq),NEW.paragraph,NEW.version,NEW.vector);
END""",
    """CREATE TRIGGER release_payload AFTER DELETE ON history BEGIN
 DELETE FROM payloads WHERE id=OLD.payload AND NOT EXISTS(SELECT 1 FROM history WHERE payload=OLD.payload);
END""",
    """CREATE TABLE reading_positions(world TEXT PRIMARY KEY REFERENCES worlds(id) ON DELETE CASCADE, revision INTEGER, cursor INTEGER, stamp INTEGER)""",
    """CREATE TABLE receipts(world TEXT REFERENCES worlds(id) ON DELETE CASCADE,request TEXT,digest TEXT,seq INTEGER,PRIMARY KEY(world,request))""",
    """CREATE TABLE editor_state(key TEXT PRIMARY KEY, body TEXT NOT NULL, version INTEGER NOT NULL, owner TEXT REFERENCES worlds(id) ON DELETE CASCADE)""",
    "CREATE TABLE cleanup_queue(world TEXT PRIMARY KEY)",
    """CREATE TABLE checkpoints(world TEXT PRIMARY KEY REFERENCES worlds(id) ON DELETE CASCADE,turns INTEGER,signature TEXT,body TEXT)""",
    """CREATE TABLE event_index(payload INTEGER REFERENCES payloads(id) ON DELETE CASCADE,ordinal INTEGER,person TEXT,kind TEXT,PRIMARY KEY(payload,ordinal))""",
    "CREATE INDEX by_person ON event_index(person,kind,payload)",
    """CREATE TRIGGER index_events AFTER INSERT ON payloads BEGIN
 INSERT INTO event_index SELECT NEW.id,e.key,json_extract(e.value,'$.name'),json_extract(e.value,'$.kind') FROM json_each(NEW.item,'$.turn.events') e;
END""",
]


def verify(db):
    if (
        db.execute("PRAGMA quick_check").fetchone() != ("ok",)
        or db.execute("PRAGMA foreign_key_check").fetchone()
    ):
        raise ValueError("存档完整性验证失败。")
    if db.execute("""SELECT w.id FROM worlds w LEFT JOIN log l ON l.world=w.id GROUP BY w.id
    HAVING w.revision<1 OR count(l.seq)<>w.revision OR min(l.seq)<>1 OR max(l.seq)<>w.revision OR min(json_valid(l.item))<>1 OR json_valid(w.graph)<>1""").fetchone():
        raise ValueError("存档版本或历史记录不连续，未执行升级。")


def checksum(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)


def backup(folder, prefix="manual"):
    """Capture authoritative data. Model caches and derived indices can be rebuilt."""
    with LOCK:
        base = folder / "backups"
        base.mkdir(parents=True, exist_ok=True)
        dest = base / (
            prefix
            + "-"
            + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
            + "-"
            + uuid.uuid4().hex[:8]
        )
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "bundle"
            stage.mkdir(mode=0o700)
            if not (folder / DB).is_file():
                raise ValueError("尚无存档数据库。")
            with (
                closing(readonly(folder / DB)) as src,
                closing(sqlite3.connect(stage / DB)) as out,
            ):
                src.backup(out)
                verify(out)
            for name in FILES - {DB}:
                p = folder / name
                if p.is_file() and not p.is_symlink():
                    shutil.copyfile(p, stage / name)
            hashes = {p.name: checksum(p) for p in stage.iterdir()}
            (stage / "manifest.json").write_text(
                json.dumps(
                    dict(
                        version=1,
                        files=hashes,
                        game=folder.name if "source.json" in hashes else None,
                    )
                ),
                encoding="utf8",
            )
            stage.rename(dest)
        return dest


def daily(path):
    # Post-commit housekeeping must not turn a successful turn into a failed request.
    if path.name != DB:
        return
    try:
        with LOCK:
            today = datetime.now(timezone.utc).strftime("%Y%m%d")
            if not any(
                (path.parent / "backups").glob(f"daily-{today}T*/manifest.json")
            ):
                backup(path.parent, "daily")
    except (OSError, ValueError, sqlite3.Error):
        logging.exception("自动备份失败，剧情已提交，下次追加将重试")


def remap_editor(stage, old, new):
    if not old or old == new:
        return
    with closing(sqlite3.connect(stage / DB)) as db, db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='editor_state'"
        ).fetchone():
            return
        for (key,) in db.execute("SELECT key FROM editor_state").fetchall():
            replacement = key
            if key in (
                prefix + old
                for prefix in ("gal.routes.", "gal.activeWorld.", "gal.reader.last")
            ):
                replacement = key[: -len(old)] + new
            elif key.startswith("gal.reader.v2."):
                info = json.loads(key[len("gal.reader.v2.") :])
                if info.get("game") == old:
                    info["game"] = new
                    replacement = "gal.reader.v2." + json.dumps(
                        info, ensure_ascii=False, separators=(",", ":")
                    )
            if replacement != key:
                db.execute(
                    "UPDATE editor_state SET key=? WHERE key=?", (replacement, key)
                )
        verify(db)
    identity = stage / "identity.json"
    if identity.exists():
        obj = json.loads(identity.read_text("utf8"))
        obj["id"] = new
        identity.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")


def restore(bundle, target):
    """Publish only to a new directory. Never restore over a live game."""
    meta = json.loads((bundle / "manifest.json").read_text("utf8"))
    files = meta.get("files")
    if (
        target.exists()
        or target.is_symlink()
        or meta.get("version") != 1
        or not isinstance(files, dict)
        or DB not in files
        or set(files) - FILES
    ):
        raise ValueError("备份清单无效或恢复目标已存在。")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "verified"
        stage.mkdir(mode=0o700)
        for name, expected in files.items():
            p = bundle / name
            if not p.is_file() or p.is_symlink():
                raise ValueError("备份缺少文件。")
            shutil.copyfile(p, stage / name)
            if checksum(stage / name) != expected:
                raise ValueError("备份校验失败。")
        with closing(readonly(stage / DB)) as db:
            verify(db)
            if db.execute("PRAGMA user_version").fetchone()[0] > VERSION:
                raise ValueError("备份版本过新。")
        remap_editor(stage, meta.get("game"), target.name)
        if target.exists():
            raise ValueError("目标目录已存在。")
        stage.rename(target)
    return target


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
            with LOCK:
                migrate(db, path)
        return db
    except BaseException:
        db.close()
        raise


def migrate(db, path):
    with db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == VERSION:
            return
        if version != 0:
            raise ValueError("存档版本过新，未修改数据库。")
        old = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='worlds'"
        ).fetchone()
        if old:
            if path.name != DB:
                raise ValueError("无法识别旧存档路径。")
            backup(path.parent, "before")
            db.execute("ALTER TABLE embeddings RENAME TO old_vectors")
            db.execute("ALTER TABLE log RENAME TO old_log")
        for sql in DDL:
            db.execute(sql)
        if old:
            db.execute("INSERT INTO log SELECT world,seq,item FROM old_log")
            db.execute("INSERT INTO embeddings SELECT * FROM old_vectors")
            db.execute("DROP TABLE old_vectors")
            db.execute("DROP TABLE old_log")
        verify(db)
        db.execute(f"PRAGMA user_version={VERSION}")


def cleanup(path):
    from .world_jobs import LOCK as job_lock

    if not job_lock.acquire(blocking=False):
        return
    try:
        with closing(connect(path)) as db, db:
            pending = db.execute("SELECT world FROM cleanup_queue").fetchall()
            if not pending:
                return
            cache = path.with_name("world_state.sqlite3")
            if cache.exists():
                with closing(sqlite3.connect(cache, timeout=1)) as aux, aux:
                    tables = {
                        r[0]
                        for r in aux.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    }
                    for name in ("agent3_tasks", "agent3_runs", "world_snapshots"):
                        if name in tables:
                            aux.executemany(
                                f"DELETE FROM {name} WHERE world=?", pending
                            )
            db.executemany("DELETE FROM cleanup_queue WHERE world=?", pending)
    finally:
        job_lock.release()


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description="本地游戏档案备份与恢复")
    sub = cli.add_subparsers(dest="action", required=True)
    sub.add_parser("backup").add_argument("folder", type=Path)
    cmd = sub.add_parser("restore")
    cmd.add_argument("bundle", type=Path)
    cmd.add_argument("target", type=Path)
    args = cli.parse_args()
    print(
        backup(args.folder)
        if args.action == "backup"
        else restore(args.bundle, args.target)
    )


def retry(folder, data):
    request = data.get("requestId")
    if not isinstance(data.get("world"), str) or type(data.get("revision")) is not int:
        raise ValueError("存档标识无效。")
    if not isinstance(request, str) or not 1 <= len(request) <= 100:
        raise ValueError("请求标识无效。")
    body = {k: data.get(k) for k in ("world", "revision", "actors", "wish", "brief")}
    key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    with closing(connect(folder / DB)) as db:
        row = db.execute(
            """SELECT digest,r.seq,l.item,w.revision FROM receipts r
          JOIN log l USING(world,seq) JOIN worlds w ON w.id=r.world
          WHERE r.world=? AND r.request=?""",
            (data.get("world"), request),
        ).fetchone()
    if not row:
        return (request, key), None
    if key != row[0] or row[1] != row[3]:
        raise ValueError("操作已提交或存档已变化，请重新载入。")
    return None, dict(
        turn=json.loads(row[2])["turn"], ref=dict(world=data["world"], revision=row[1])
    )


def position(db, world, revision, cursor):
    db.execute(
        "INSERT OR REPLACE INTO reading_positions VALUES(?,?,?,strftime('%s','now'))",
        (world, revision, cursor),
    )


def editor(path, data):
    key = data.get("key")
    if (
        not isinstance(key, str)
        or not key.startswith(
            (
                "gal.routes.",
                "gal.world.",
                "gal.reader.v2.",
                "gal.reader.last",
                "gal.activeWorld.",
            )
        )
        or len(key) > 32000
    ):
        raise ValueError("无效的编辑记录。")
    with closing(connect(path)) as db, db:
        if data["action"] == "editor-get":
            row = db.execute(
                "SELECT body,version FROM editor_state WHERE key=?", (key,)
            ).fetchone()
            return (
                dict(body=row[0], version=row[1]) if row else dict(body=None, version=0)
            )
        body = data.get("body")
        version = data.get("version")
        if (
            type(version) != int
            or not isinstance(body, str)
            or len(body.encode()) > 6 * 1024 * 1024
        ):
            raise ValueError("编辑数据过大或版本无效。")
        db.execute("BEGIN IMMEDIATE")
        owner = None
        if key.startswith("gal.world."):
            info = json.loads(key[len("gal.world.") :])
            if (
                not isinstance(info, dict)
                or not db.execute(
                    "SELECT 1 FROM worlds WHERE id=? AND revision=?",
                    (info.get("world"), info.get("revision")),
                ).fetchone()
            ):
                raise ValueError("草稿对应的存档版本已变化。")
            owner = info["world"]
        if key.startswith("gal.activeWorld."):
            owner = body or None
            if (
                owner
                and not db.execute(
                    "SELECT 1 FROM worlds WHERE id=?", (owner,)
                ).fetchone()
            ):
                raise ValueError("存档不存在。")
        elif body:
            obj = json.loads(body)
            if not isinstance(obj, list if key.startswith("gal.routes.") else dict):
                raise ValueError("编辑记录格式错误。")
        row = db.execute(
            "SELECT version,body FROM editor_state WHERE key=?", (key,)
        ).fetchone()
        if row and row[1] == body:
            return dict(version=row[0])
        if key.startswith(("gal.activeWorld.", "gal.reader.last")):
            version = row[0] if row else 0
        if (row[0] if row else 0) != version:
            raise ValueError("另一页面修改了草稿或路线，请先保留当前输入并刷新。")
        db.execute(
            "INSERT OR REPLACE INTO editor_state VALUES(?,?,?,?)",
            (key, body, version + 1, owner),
        )
        return dict(version=version + 1)


def handle(folder, data):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / DB
    action = data["action"]
    if action == "storage-backup":
        return dict(path=str(backup(folder)))
    if action.startswith("editor-"):
        return editor(path, data)
    world, revision = data.get("world"), data.get("revision")
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE" if action == "reading-position" else "BEGIN")
        if (
            not isinstance(world, str)
            or type(revision) != int
            or not db.execute(
                "SELECT 1 FROM worlds WHERE id=? AND revision=?", (world, revision)
            ).fetchone()
        ):
            raise ValueError("存档已变化，请重新打开。")
        if action == "reading-position":
            cursor = data.get("cursor")
            size = db.execute(
                "SELECT coalesce(sum(json_array_length(item,'$.turn.lines')),0) FROM log WHERE world=?",
                (world,),
            ).fetchone()[0]
            if type(cursor) != int or not 0 <= cursor < size:
                raise ValueError("阅读位置超出范围。")
            position(db, world, revision, cursor)
            return dict(cursor=cursor)
        after = data.get("after", 0)
        if type(after) != int or after < 0:
            raise ValueError("无效页码。")
        if action == "world-events":
            name = data.get("person")
            if not isinstance(name, str) or not name:
                raise ValueError("请选择人物。")
            rows = db.execute(
                """SELECT h.seq,e.ordinal,json_extract(p.item,'$.turn.events['||e.ordinal||']')
             FROM history h JOIN payloads p ON p.id=h.payload JOIN event_index e ON e.payload=h.payload
             WHERE h.world=? AND e.person=? AND h.seq>? ORDER BY h.seq,e.ordinal LIMIT 501""",
                (world, name, after),
            ).fetchall()
            if len(rows) > 500:
                rows = [r for r in rows if r[0] != rows[-1][0]]
            return dict(events=[dict(seq=i, event=json.loads(x)) for i, _, x in rows])
        rows = db.execute(
            "SELECT seq,item FROM log WHERE world=? AND seq>? ORDER BY seq LIMIT 50",
            (world, after),
        )
        return dict(items=[dict(seq=i, item=json.loads(x)) for i, x in rows])

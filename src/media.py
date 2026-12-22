"""Per-game local media catalogue. Only content hashes are used as cache names."""

import hashlib
import json
import os
import sqlite3
import tempfile
import zlib
from collections import defaultdict
from contextlib import closing
from pathlib import Path, PurePosixPath

from . import media_rules as rules
from . import xp3
from .gal_import import SKIP, decode_text

DDL = """
CREATE TABLE IF NOT EXISTS assets(
 id TEXT PRIMARY KEY, source TEXT, member TEXT, stamp TEXT, hash TEXT,
 kind TEXT, meta TEXT, labels TEXT, tags TEXT, UNIQUE(source,member));
CREATE INDEX IF NOT EXISTS media_kind ON assets(kind);
CREATE INDEX IF NOT EXISTS media_hash ON assets(hash);
CREATE TABLE IF NOT EXISTS links(scene TEXT,line INTEGER,speaker TEXT,kind TEXT,id TEXT REFERENCES assets ON DELETE CASCADE,PRIMARY KEY(scene,line,kind,id));
CREATE TABLE IF NOT EXISTS bindings(id TEXT PRIMARY KEY,hash TEXT,kind TEXT,labels TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
PRAGMA user_version=1;
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe(path):
    return (
        not path.is_symlink()
        and not getattr(path.stat(), "st_file_attributes", 0) & 1024
    )


def stamp(path):
    st = path.stat()
    return f"{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def entries(path, stats):
    if path.suffix.lower() != ".xp3":
        if 0 < path.stat().st_size <= 64 * 1024 * 1024:
            yield "", path.read_bytes()
        else:
            stats["skipped"] += 1
        return
    with path.open("rb") as f:
        seen = set()
        for body in xp3.entries(f):
            try:
                name, flags, size, packed, fields = xp3.metadata(body)
                if flags:
                    stats["protected"] += 1
                    continue
                if name.suffix.lower() not in SUPPORTED:
                    continue
                if name in seen or not 0 < size <= xp3.MAX_FILE:
                    raise ValueError
                seen.add(name)
                yield str(name), xp3.contents(f, size, packed, fields)
            except (ValueError, zlib.error):
                stats["skipped"] += 1


SUPPORTED = rules.IMAGES | rules.AUDIO | {".ks", ".rpy"}


class Library:
    def __init__(self, root, folder):
        self.root = Path(root).resolve()
        self.folder = Path(folder).resolve()
        self.cache = self.folder / "assets" / "original"
        self.path = self.folder / "assets.sqlite3"

    def connect(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            db.close()
            raise ValueError("素材库版本过新，请升级程序")
        if version == 0:
            db.executescript(DDL)
        return db

    def save(self, h, raw):
        self.cache.mkdir(parents=True, exist_ok=True)
        p = self.cache / h
        if not p.is_symlink() and p.is_file() and digest(p.read_bytes()) == h:
            return
        with tempfile.NamedTemporaryFile(dir=self.cache, delete=False) as f:
            tmp = Path(f.name)
            try:
                f.write(raw)
                f.close()
                os.replace(tmp, p)
            finally:
                tmp.unlink(missing_ok=True)

    def paths(self):
        if not self.root.is_dir() or self.root == self.folder:
            raise ValueError("游戏目录不可用")

        def fail(exc):
            raise exc

        for folder, dirs, files in os.walk(self.root, onerror=fail):
            base = Path(folder)
            dirs[:] = sorted(
                d
                for d in dirs
                if d not in SKIP
                and not d.startswith(".")
                and base / d != self.folder
                and safe(base / d)
            )
            for name in sorted(files):
                p = base / name
                if (
                    not name.startswith(".")
                    and p.suffix.lower() in SUPPORTED | {".xp3"}
                    and safe(p)
                    and p.is_file()
                ):
                    yield p

    def scan(self, mode="cache"):
        if mode not in ("index", "cache", "full"):
            raise ValueError("无效缓存模式")
        stats = {"count": 0, "skipped": 0, "protected": 0, "unresolved": 0, "linked": 0}
        scripts = {}
        refs = []
        lookup = defaultdict(set)
        records = {}
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            paths = {path: stamp(path) for path in self.paths()}
            manifest = digest(
                json.dumps(
                    [(str(path), version) for path, version in paths.items()]
                ).encode()
            )
            settings = dict(db.execute("SELECT key,value FROM settings"))
            if (
                mode != "full"
                and "scripts" in settings
                and settings.get("manifest") == manifest
            ):
                db.execute("UPDATE settings SET value=? WHERE key='mode'", (mode,))
                return json.loads(settings["stats"])
            old = {
                r["id"]: r for r in db.execute("SELECT id,stamp,hash,meta FROM assets")
            }
            bindings = {row["id"]: row for row in db.execute("SELECT * FROM bindings")}
            for path, version in paths.items():
                source = path.relative_to(self.root).as_posix()
                try:
                    for member, raw in entries(path, stats):
                        name = member or source
                        key = source + "!/" + member if member else source
                        ext = PurePosixPath(name).suffix.lower()
                        if ext in (".ks", ".rpy"):
                            try:
                                text = decode_text(raw, None)
                                lines = [
                                    row
                                    for row in rules.parse(text, ext)
                                    if len(row[1]) <= 2000
                                ]
                                scripts[key] = [
                                    source,
                                    version,
                                    digest(json.dumps(lines).encode()),
                                ]
                                refs.extend(
                                    (key, *cue)
                                    for cue in rules.cues(text, ext, lines=lines)
                                )
                            except UnicodeError:
                                stats["skipped"] += 1
                            continue
                        ident = digest((source + "\0" + member).encode())
                        h = digest(raw)
                        if ident in old and old[ident]["hash"] == h:
                            meta = old[ident]["meta"]
                        else:
                            try:
                                meta = json.dumps(rules.inspect(raw, ext))
                            except rules.invalid_media():
                                stats["skipped"] += 1
                                continue
                        if mode == "full":
                            self.save(h, raw)
                        p = PurePosixPath(name.casefold())
                        for alias in {
                            str(p),
                            p.name,
                            str(p.with_suffix("")),
                            p.stem,
                            p.stem.replace("_", " "),
                        }:
                            lookup[alias].add(ident)
                        kind = rules.classify(name)
                        labels = {}
                        parts = p.stem.split("_")
                        if (
                            kind == "sprite"
                            and len(parts) > 2
                            and parts[0] in ("ch", "fg", "chara", "sprite")
                        ):
                            labels["character"] = "_".join(parts[:-1])
                            labels["expression"] = parts[-1]
                        elif (
                            kind == "sprite"
                            and len(parts) > 1
                            and parts[0] not in ("ch", "fg", "chara", "sprite")
                        ):
                            labels["character"] = parts[0]
                            labels["expression"] = parts[-1]
                        override = bindings.get(ident)
                        if override and override["hash"] == h:
                            kind = override["kind"]
                            labels.update(json.loads(override["labels"]))
                        records[ident] = [
                            ident,
                            source,
                            member,
                            version,
                            h,
                            kind,
                            meta,
                            labels,
                            sorted(rules.tokens(str(p.with_suffix("")))),
                        ]
                except (ValueError, zlib.error):
                    stats["skipped"] += 1
                if stamp(path) != version:
                    raise ValueError("扫描期间来源已更改，请重试")
            links = []
            for scene, n, who, kind, ref in refs:
                ref = ref.casefold().replace("\\", "/")
                choices = lookup.get(ref) or lookup.get(PurePosixPath(ref).name, set())
                image = kind in ("sprite", "background", "cg")
                choices = [
                    i
                    for i in choices
                    if (
                        PurePosixPath(records[i][2] or records[i][1]).suffix.lower()
                        in rules.IMAGES
                    )
                    == image
                ]
                if len(choices) != 1:
                    stats["unresolved"] += 1
                    continue
                ident = choices[0]
                record = records[ident]
                if record[5] == "cg" and kind == "background":
                    kind = "cg"
                if record[5] == "voice" and kind == "se":
                    kind = "voice"
                if record[5] not in ("audio", "image", kind):
                    stats["unresolved"] += 1
                    continue
                if kind == "sprite" and not record[7]:
                    parts = PurePosixPath(record[2] or record[1]).stem.split("_")
                    if len(parts) > 1:
                        record[7] = {
                            "character": "_".join(parts[:-1]),
                            "expression": parts[-1],
                        }
                record[5] = kind
                links.append((scene, n, who, kind, ident))
            db.execute("DELETE FROM assets")
            for record in records.values():
                record[7:] = [json.dumps(v, ensure_ascii=False) for v in record[7:]]
            db.executemany(
                "INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?)", records.values()
            )
            db.executemany("INSERT OR IGNORE INTO links VALUES(?,?,?,?,?)", links)
            db.execute("INSERT OR REPLACE INTO settings VALUES('mode',?)", (mode,))
            stats.update(
                count=len(records),
                linked=db.execute("SELECT count(*) FROM links").fetchone()[0],
            )
            db.executemany(
                "INSERT OR REPLACE INTO settings VALUES(?,?)",
                [("manifest", manifest), ("stats", json.dumps(stats))],
            )
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES('scripts',?)",
                (json.dumps(scripts),),
            )
            return stats

    def label(self, ident, kind, labels):
        if (
            not isinstance(labels, dict)
            or set(labels) - rules.WEIGHTS.keys()
            or not all(
                isinstance(v, str) and 0 < len(v.strip()) <= 100
                for v in labels.values()
            )
        ):
            raise ValueError("无效标签")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM assets WHERE id=?", (ident,)).fetchone()
            if not row or kind not in rules.TYPES:
                raise ValueError("未知素材")
            image = (
                PurePosixPath(row["member"] or row["source"]).suffix.lower()
                in rules.IMAGES
            )
            if image != (kind in ("cg", "sprite", "background")):
                raise ValueError("素材类型不匹配")
            merged = json.dumps(
                {**json.loads(row["labels"]), **labels}, ensure_ascii=False
            )
            db.execute(
                "INSERT OR REPLACE INTO bindings VALUES(?,?,?,?)",
                (ident, row["hash"], kind, merged),
            )
            db.execute(
                "UPDATE assets SET kind=?,labels=? WHERE id=?", (kind, merged, ident)
            )
            if kind != row["kind"]:
                db.execute("DELETE FROM settings WHERE key='manifest'")
                db.execute("DELETE FROM links WHERE id=?", (ident,))

    def listing(self, kind=None, limit=-1, offset=0, ident=None):
        with closing(self.connect()) as db:
            sql = "SELECT * FROM assets"
            args = []
            if ident is not None:
                sql += " WHERE id=?"
                args.append(ident)
            elif kind is not None:
                sql += " WHERE kind=?"
                args.append(kind)
            rows = db.execute(
                sql + " ORDER BY id LIMIT ? OFFSET ?", (*args, limit, offset)
            )
            return [
                dict(
                    dict(r),
                    meta=json.loads(r["meta"]),
                    labels=json.loads(r["labels"]),
                    tags=json.loads(r["tags"]),
                )
                for r in rows
            ]

    def links(self, scene, line):
        with closing(self.connect()) as db:
            return [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM links WHERE scene=? AND line=?", (scene, line)
                )
            ]

    def match(
        self, kind, *, scene=None, line=None, speaker=None, thresholds=None, **query
    ):
        if (
            not isinstance(kind, str)
            or kind not in rules.TYPES
            or not all(isinstance(v, str) and v.strip() for v in query.values())
        ):
            raise ValueError("无效素材请求")
        if thresholds is not None and (
            not isinstance(thresholds, (tuple, list))
            or len(thresholds) != 2
            or not all(type(x) in (int, float) for x in thresholds)
        ):
            raise ValueError("无效匹配阈值")
        exact = {
            r["id"]
            for r in self.links(scene, line)
            if r["kind"] == kind and (kind != "voice" or speaker == r["speaker"])
        }
        if kind in ("voice", "cg"):
            # Never rank a whole voice library or guess between ambiguous line cues.
            if len(exact) != 1:
                return {"decision": "generate", "score": 0, "item": None}
            items = self.listing(kind, ident=next(iter(exact)))
        else:
            items = self.listing(kind)
        return rules.rank(items, kind, query, exact, thresholds)

    def read(self, ident):
        with closing(self.connect()) as db:
            r = db.execute("SELECT * FROM assets WHERE id=?", (ident,)).fetchone()
            if not r:
                raise ValueError("素材不存在")
            mode = db.execute("SELECT value FROM settings WHERE key='mode'").fetchone()[
                0
            ]
        p = self.root / r["source"]
        if (
            not p.resolve().is_relative_to(self.root)
            or not p.is_file()
            or not safe(p)
            or stamp(p) != r["stamp"]
        ):
            raise ValueError("素材来源已变化，请重新扫描")
        h = r["hash"]
        cache = self.cache / h
        if mode != "index" and cache.is_file() and not cache.is_symlink():
            raw = cache.read_bytes()
            if digest(raw) == h:
                return raw
        if r["member"]:
            with p.open("rb") as f:
                for body in xp3.entries(f):
                    try:
                        name, flags, size, packed, fields = xp3.metadata(body)
                    except ValueError:
                        continue
                    if not flags and str(name) == r["member"]:
                        raw = xp3.contents(f, size, packed, fields)
                        break
                else:
                    raise ValueError("找不到资源包成员")
        else:
            raw = p.read_bytes()
        if digest(raw) != h:
            raise ValueError("素材内容已变化")
        if mode != "index":
            self.save(h, raw)
        return raw


def handle(game, data):
    if not game:
        raise ValueError("请先登记本地游戏")
    lib = Library(game.root, game.folder)
    action = data["action"]
    kind = data.get("kind")
    if kind is not None and not isinstance(kind, str):
        raise ValueError("无效素材类型")
    if action == "asset-plan":
        from .asset_agent import plan

        return plan(game, data)
    if action == "asset-scan":
        if not game.root.is_dir():
            raise ValueError("原游戏目录不可用")
        return lib.scan(data.get("mode", "cache"))
    if action == "asset-list":
        limit, offset = data.get("limit", 100), data.get("offset", 0)
        if (
            type(limit) != int
            or type(offset) != int
            or not 1 <= limit <= 500
            or not 0 <= offset <= 10**9
        ):
            raise ValueError("无效分页")
        return {"items": lib.listing(kind, limit, offset)}
    if action in ("asset-label", "asset-cache"):
        ident = data.get("id")
        if not isinstance(ident, str):
            raise ValueError("缺少素材编号")
        if action == "asset-label":
            lib.label(ident, kind, data.get("labels"))
            return {"ok": True}
        return {"bytes": len(lib.read(ident))}
    scene, line = data.get("scene"), data.get("line")
    if (scene is not None or line is not None or action == "asset-links") and not (
        isinstance(scene, str) and type(line) == int and 0 < line <= 10**9
    ):
        raise ValueError("请指定场景与对白行号")
    if action == "asset-links":
        return {"links": lib.links(scene, line)}
    if action == "asset-match":
        query = data.get("query", {})
        if not isinstance(query, dict) or set(query) - rules.WEIGHTS.keys():
            raise ValueError("无效查询")
        return lib.match(
            kind,
            scene=scene,
            line=line,
            speaker=data.get("speaker"),
            thresholds=data.get("thresholds"),
            **query,
        )
    raise ValueError("不支持的素材操作")


def main():
    import argparse

    from .game_library import catalog

    parser = argparse.ArgumentParser(
        description="登记本地游戏并建立素材索引，不启动游戏或模型"
    )
    parser.add_argument("source", help="游戏目录或 EXE")
    parser.add_argument("--mode", choices=["index", "cache", "full"], default="cache")
    args = parser.parse_args()
    game = catalog.register(args.source, start=False)
    result = Library(game.root, game.folder).scan(args.mode)
    print(json.dumps({"game": game.id, **result}, ensure_ascii=False))


if __name__ == "__main__":
    main()

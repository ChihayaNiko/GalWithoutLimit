"""Per-game vector cache, durable work journal and differential publication."""

import hashlib
import json
import struct
import time
import unicodedata
from collections import Counter
from .story_text import terms
from . import story_pages


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def setup(db):
    db.execute("PRAGMA journal_mode=WAL")
    with db:
        # Retain v2 on disk until the first successful rebuild.
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rag_chunks'"
        ).fetchone():
            db.execute("ALTER TABLE rag_chunks RENAME TO previous_chunks")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS rag_scenes(scene TEXT PRIMARY KEY,signature TEXT,profile TEXT);
    CREATE TABLE IF NOT EXISTS rag_vectors(key TEXT PRIMARY KEY,kind TEXT,data BLOB);
    CREATE TABLE IF NOT EXISTS rag_units(scene TEXT,id TEXT,level INTEGER,first INTEGER,last INTEGER,
        offset INTEGER,parent TEXT,body TEXT,digest TEXT,terms TEXT,cache_key TEXT,PRIMARY KEY(scene,id));
    CREATE INDEX IF NOT EXISTS by_range ON rag_units(scene,level,first,last);
    CREATE INDEX IF NOT EXISTS by_key ON rag_units(cache_key);
    CREATE VIEW IF NOT EXISTS rag_chunks AS SELECT u.*,v.data AS vector FROM rag_units u
        LEFT JOIN rag_vectors v ON u.cache_key=v.key AND u.level=2;
    CREATE TABLE IF NOT EXISTS rag_jobs(scene TEXT PRIMARY KEY,operation TEXT,priority INTEGER,
        first INTEGER,last INTEGER,status TEXT,attempts INTEGER,updated REAL,error TEXT,version TEXT);
    CREATE TABLE IF NOT EXISTS rag_index_state(scene TEXT PRIMARY KEY,revision INTEGER,updated REAL);
    CREATE TABLE IF NOT EXISTS rag_metrics(id INTEGER PRIMARY KEY,report TEXT);
    """)


def enqueue(db, scene, operation, priority, first, last, mode):
    db.execute(
        """INSERT INTO rag_jobs VALUES(?,?,?,?,?,'pending',0,?,'',?)
       ON CONFLICT(scene) DO UPDATE SET operation=CASE WHEN rag_jobs.operation='force' THEN 'force' ELSE excluded.operation END,priority=min(priority,excluded.priority),
       first=min(first,excluded.first),last=max(last,excluded.last),version=excluded.version,updated=excluded.updated""",
        (scene, operation, priority, first, last, time.time(), mode),
    )


def stats(db, state):
    count, size = db.execute(
        "SELECT count(*),coalesce(sum(length(data)),0) FROM rag_vectors"
    ).fetchone()
    hits = state.get("hits", 0)
    state.update(
        cache_bytes=size,
        cache_count=count,
        queued=db.execute("SELECT count(*) FROM rag_jobs").fetchone()[0],
        hit_rate=round(
            100
            * hits
            / max(1, hits + state.get("sentences", 0) + state.get("passages", 0)),
            1,
        ),
    )


def prune(db, state):
    with db:
        deleted = db.execute(
            "DELETE FROM rag_vectors WHERE NOT EXISTS (SELECT 1 FROM rag_units WHERE cache_key=rag_vectors.key)"
        ).rowcount
    stats(db, state)
    if deleted:
        db.execute("VACUUM")
    db.execute("PRAGMA wal_checkpoint(PASSIVE)")
    return deleted


class Cache:
    strict = True

    def __init__(self, db, model, version, state, force, batch_size):
        self.db = db
        self.model = model
        self.tokenizer = getattr(model, "tokenizer", None)
        self.version = version
        self.state = state
        self.force = force
        self.fresh = set()
        self.batch_size = batch_size
        db.execute(
            "CREATE TEMP TABLE IF NOT EXISTS forced_vectors(key TEXT PRIMARY KEY,kind TEXT,data BLOB)"
        )

        db.execute("DELETE FROM forced_vectors")
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='previous_chunks'"
        ).fetchone():
            self.import_previous()

    def import_previous(self):
        # The previous release used the same passage prefix and 384 float32s.
        with self.db:
            rows = self.db.execute("""SELECT c.body,c.digest,c.vector,s.profile
                FROM previous_chunks c JOIN rag_scenes s USING(scene)
                WHERE c.level=2 AND length(c.vector)=1536""")
            self.db.executemany(
                "INSERT OR IGNORE INTO rag_vectors VALUES(?,'passages',?)",
                (
                    (self.key("passages", body), v)
                    for body, h, v, profile in rows
                    if profile.split("|")[:2] == ["story-2.2", self.version]
                    and body
                    and unicodedata.is_normalized("NFC", body)
                    and digest(body) == h
                ),
            )

    def key(self, kind, text):
        return digest(
            self.version
            + "\0nfc-v1\0"
            + kind
            + "\0"
            + unicodedata.normalize("NFC", text)
        )

    def encode(self, kind, texts):
        keys = [self.key(kind, t) for t in texts]
        values = {}
        unique = dict(zip(keys, texts))
        for k in unique:
            if self.force and k not in self.fresh:
                continue
            table = "forced_vectors" if self.force else "rag_vectors"
            row = self.db.execute(
                f"SELECT data FROM {table} WHERE key=?", (k,)
            ).fetchone()
            if not row and self.force:
                row = self.db.execute(
                    "SELECT data FROM rag_vectors WHERE key=?", (k,)
                ).fetchone()
            if row:
                values[k] = row[0]
        missing = [k for k in unique if k not in values]
        self.state["hits"] += len(keys) - len(missing)
        encode = (
            getattr(self.model, "queries", self.model)
            if kind == "sentences"
            else self.model
        )
        for start in range(0, len(missing), self.batch_size):
            batch = missing[start : start + self.batch_size]
            encoded = encode([unicodedata.normalize("NFC", unique[k]) for k in batch])
            for k, v in zip(batch, encoded, strict=True):
                if kind == "sentences":
                    floats = memoryview(v).cast("f") if isinstance(v, bytes) else v
                    v = struct.pack("<%de" % len(floats), *floats)
                values[k] = v
            # Forced replacement must not change a published vector before its
            # scene commits. Normal misses are unreachable until publication.
            target = "forced_vectors" if self.force else "rag_vectors"
            with self.db:
                self.db.executemany(
                    f"INSERT OR REPLACE INTO {target} VALUES(?,?,?)",
                    [(k, kind, values[k]) for k in batch],
                )
            self.state[kind] += len(batch)
            if self.force:
                self.fresh.update(batch)
        if kind == "sentences":
            return [
                struct.unpack("<%de" % (len(values[k]) // 2), values[k]) for k in keys
            ]
        return [values[k] for k in keys]

    def queries(self, texts):
        return self.encode("sentences", texts)

    def __call__(self, texts):
        return self.encode("passages", texts)


def publish(db, scene, lines, units, cache, mode, signature, state, reuse):
    previous = {
        r[0]: r
        for r in db.execute(
            "SELECT id,level,first,last,offset,parent,body,digest,terms,cache_key FROM rag_units WHERE scene=?",
            (scene,),
        )
    }
    changes = []
    for c in units:
        old = previous.pop(c.id, None)
        h = digest(c.text) if c.text else None
        lexical = key = None
        if c.level == 0:
            lexical = (
                old[8]
                if reuse and old and old[7] == h
                else json.dumps(Counter(terms(c.text)), ensure_ascii=False)
            )
            if cache:
                key = cache.key("sentences", lines[c.first - 1][1])
        if c.level == 2 and cache:
            key = cache.key("passages", c.text)
        offset = c.refs[0] - c.first if c.level == 1 else c.offset
        row = (
            c.id,
            c.level,
            c.first,
            c.last,
            offset,
            c.parent,
            c.text if c.level == 2 else None,
            h,
            lexical,
            key,
        )
        if row != old:
            changes.append((scene, *row))
    with db:
        if cache and cache.force:
            db.execute(
                "INSERT OR REPLACE INTO rag_vectors SELECT * FROM forced_vectors"
            )
            db.execute("DELETE FROM forced_vectors")
        db.executemany(
            "DELETE FROM rag_units WHERE scene=? AND id=?",
            ((scene, k) for k in previous),
        )
        db.executemany(
            "INSERT OR REPLACE INTO rag_units VALUES(?,?,?,?,?,?,?,?,?,?,?)", changes
        )
        db.execute(
            "INSERT OR REPLACE INTO rag_scenes VALUES(?,?,?)", (scene, signature, mode)
        )
        db.execute(
            """INSERT INTO rag_index_state VALUES(?,1,?) ON CONFLICT(scene)
            DO UPDATE SET revision=revision+1,updated=excluded.updated""",
            (scene, time.time()),
        )
        if state.get("fts5"):
            story_pages.publish(db, scene, lines, refresh=not reuse)
        db.execute("DELETE FROM rag_jobs WHERE scene=?", (scene,))
    state["writes"] += len(changes) + len(previous)


class OcrBuffer:
    """The observation log is durable. Only scheduling information lives here."""

    def __init__(self):
        self.count = 0
        self.scene = None
        self.scenes = set()
        self.deadline = 0

    def add(self, scene, boundary=False):
        now = time.monotonic()
        if not self.count:
            self.first = now
        elif self.scene != scene or self.deadline <= now:
            boundary = True
        self.count += 1
        self.scene = scene
        self.scenes.add(scene)
        self.deadline = (
            0 if boundary or self.count >= 12 else min(self.first + 10, now + 2)
        )

    def delay(self):
        return max(0, self.deadline - time.monotonic())

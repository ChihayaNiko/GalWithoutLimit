"""Rebuildable per-game index. Only original script is shared across world lines."""

import hashlib
import json
from collections import Counter
from importlib.metadata import PackageNotFoundError, version as installed_version

from .story_chunks import segment
from .story_text import terms

SCHEMA = "story-2.2"


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def profile(version, dense):
    languages = []
    for module in ("jieba", "sudachipy", "sudachidict_small"):
        try:
            languages.append(module + "=" + installed_version(module))
        except PackageNotFoundError:
            pass
    return "|".join([SCHEMA, version if dense else "lexical", *languages])


def hierarchy(book, ranges, encoder=None, rows=()):
    tokenizer = getattr(encoder, "tokenizer", None)

    def size(text):
        if tokenizer and len(text) <= 320:
            return len(tokenizer.encode(text).ids)
        return len(text)

    return segment(book, ranges, rows, encoder=encoder, size=size)


def build(db, book, encoder, state, version, batch_size, force):
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS rag_scenes(scene TEXT PRIMARY KEY,signature TEXT,profile TEXT);
    CREATE TABLE IF NOT EXISTS rag_chunks(
        scene TEXT,id TEXT,level INTEGER,first INTEGER,last INTEGER,offset INTEGER,
        parent TEXT,body TEXT,digest TEXT,terms TEXT,vector BLOB,
        PRIMARY KEY(scene,id));
    CREATE INDEX IF NOT EXISTS rag_range ON rag_chunks(scene,level,first,last);
    """)
    mode = profile(version, encoder is not None)
    saved = dict(
        db.execute("SELECT scene,signature FROM rag_scenes WHERE profile=?", (mode,))
    )
    state.update(stage="多粒度剧情建库中", total=len(book), count=0, reused=0)
    for scene, lines in book.items():
        signature = digest(json.dumps(lines, ensure_ascii=False, separators=(",", ":")))
        if not force and saved.get(scene) == signature:
            state["reused"] += 1
            state["count"] += 1
            continue
        units = hierarchy(book, [(scene, 1, len(lines))], encoder) if lines else []
        vectors = {}
        if encoder:
            if not force and scene in saved:
                vectors.update(
                    db.execute(
                        "SELECT digest,vector FROM rag_chunks WHERE scene=? AND level=2 AND vector IS NOT NULL",
                        (scene,),
                    )
                )
            pending = {digest(c.text): c.text for c in units if c.level == 2}
            keys = [key for key in pending if key not in vectors]
            for pos in range(0, len(keys), batch_size):
                batch = keys[pos : pos + batch_size]
                vectors.update(
                    zip(batch, encoder([pending[k] for k in batch]), strict=True)
                )

        def record(c):
            h = digest(c.text) if c.text else None
            lexical = (
                json.dumps(Counter(terms(c.text)), ensure_ascii=False)
                if c.level == 0
                else None
            )
            # L1 offsets locate the focal line inside a clipped window.
            offset = c.refs[0] - c.first if c.level == 1 else c.offset
            return (
                scene,
                c.id,
                c.level,
                c.first,
                c.last,
                offset,
                c.parent,
                c.text if c.level == 2 else None,
                h,
                lexical,
                vectors.get(h) if c.level == 2 else None,
            )

        # Publish the hierarchy and the completion marker in one transaction.
        with db:
            db.execute("DELETE FROM rag_chunks WHERE scene=?", (scene,))
            db.executemany(
                "INSERT INTO rag_chunks VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                map(record, units),
            )
            db.execute(
                "INSERT OR REPLACE INTO rag_scenes VALUES(?,?,?)",
                (scene, signature, mode),
            )
        state["count"] += 1
    with db:
        for (scene,) in db.execute("SELECT scene FROM rag_scenes").fetchall():
            if scene not in book:
                db.execute("DELETE FROM rag_chunks WHERE scene=?", (scene,))
                db.execute("DELETE FROM rag_scenes WHERE scene=?", (scene,))
        db.execute("DROP TABLE IF EXISTS memories")


def scoped(db, book, scene, start, end, vector):
    """Reconstruct from live lines. Incomplete edge passages never inherit a score."""
    lines = book[scene]

    def render(a, b):
        return "\n".join(f"{w}：{t}" for w, t in lines[a - 1 : b])

    def local(a, b):
        if a > b:
            return
        for c in hierarchy(book, [(scene, a, b)]):
            if c.level == 2:
                yield (c.first, c.last, c.text, None)

    if db is None:
        return list(local(start, end)), {}, {}
    tokens = {}
    for n, h, raw in db.execute(
        "SELECT first,digest,terms FROM rag_chunks WHERE scene=? AND level=0 AND first BETWEEN ? AND ?",
        (scene, start, end),
    ):
        if digest(render(n, n)) != h:
            return list(local(start, end)), {}, {}
        counts = json.loads(raw)
        if not isinstance(counts, dict) or not all(
            type(n) is int and n > 0 for n in counts.values()
        ):
            return list(local(start, end)), {}, {}
        tokens[n] = counts
    if len(tokens) != end - start + 1:
        return list(local(start, end)), {}, {}
    expr = "vec_distance_cosine(vector,?)" if vector is not None else "NULL"
    args = (vector,) if vector is not None else ()
    rows = db.execute(
        f"""SELECT first,last,offset,length(body),digest,{expr} FROM rag_chunks
        WHERE scene=? AND level=2 AND first>=? AND last<=? ORDER BY first,offset""",
        (*args, scene, start, end),
    )
    passages = []
    cursor = start
    for a, b, offset, length, h, d in rows:
        passages.extend(local(cursor, a - 1))
        text = render(a, b)[offset : offset + length]
        if digest(text) != h:
            return list(local(start, end)), {}, {}
        passages.append((a, b, text, None if d is None else 1 - d))
        cursor = b + 1
    passages.extend(local(cursor, end))
    windows = {}
    for n, a, b in db.execute(
        """
        SELECT w.first+w.offset, max(w.first,p.first), min(w.last,p.last)
        FROM rag_chunks AS w JOIN rag_chunks AS p ON p.scene=w.scene AND p.id=w.parent
        WHERE w.scene=? AND w.level=1 AND p.level=3
        AND w.first BETWEEN ? AND ? AND w.first+w.offset BETWEEN ? AND ?
        """,
        (scene, start - 3, end, start, end),
    ):
        windows[n] = (max(a, start), min(b, end))
    return passages, tokens, windows

"""Route-filtered coarse retrieval over incrementally maintained text pages."""

import hashlib
import json
import sqlite3
import math
import struct
from collections import Counter
from .story_text import terms

SIZE = 96
THRESHOLD = 1536


def signature(lines):
    return hashlib.sha256(
        json.dumps(lines, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS rag_pages(id INTEGER PRIMARY KEY,scene TEXT, first INTEGER,last INTEGER,
        digest TEXT,center BLOB,layout TEXT,UNIQUE(scene,first));
    """)
    try:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='rag_words'"
        ).fetchone():
            with db:
                db.execute("DELETE FROM rag_pages")
                db.execute("CREATE VIRTUAL TABLE rag_words USING fts5(words)")
        else:
            db.execute("SELECT rowid FROM rag_words LIMIT 0")
    except sqlite3.OperationalError as exc:
        if "no such module" not in str(exc):
            raise
        return False
    return True


def remove(db, scene):
    db.execute(
        "DELETE FROM rag_words WHERE rowid IN (SELECT rowid FROM rag_pages WHERE scene=?)",
        (scene,),
    )
    db.execute("DELETE FROM rag_pages WHERE scene=?", (scene,))


def centroid(rows):
    vectors = [memoryview(row[0]).cast("f") for row in rows if row[0]]
    if not vectors:
        return None
    total = [sum(col) for col in zip(*vectors, strict=True)]
    norm = math.hypot(*total)
    if not norm:
        return None
    return struct.pack("<%df" % len(total), *(x / norm for x in total))


def publish(db, scene, lines, refresh=False):
    existing = {
        a: (rid, s, layout)
        for rid, a, s, layout in db.execute(
            "SELECT id,first,digest,layout FROM rag_pages WHERE scene=?", (scene,)
        )
    }
    layouts = {}
    for a, b, k in db.execute(
        "SELECT first,last,cache_key FROM rag_units WHERE scene=? AND level=2 ORDER BY first,offset",
        (scene,),
    ):
        if (a - 1) // SIZE == (b - 1) // SIZE:
            layouts.setdefault((a - 1) // SIZE, []).append(k)
    for start in range(0, len(lines), SIZE):
        page = lines[start : start + SIZE]
        first, last = start + 1, start + len(page)
        h = signature(page)
        old = existing.pop(first, None)
        layout = signature(layouts.get(start // SIZE, []))
        if old and not refresh and old[1:] == (h, layout):
            continue
        if old:
            db.execute("DELETE FROM rag_words WHERE rowid=?", (old[0],))
        center = centroid(
            db.execute(
                """SELECT vector FROM rag_chunks
            WHERE scene=? AND level=2 AND first>=? AND first<=? AND last<=?""",
                (scene, first, last, last),
            )
        )
        rid = db.execute(
            "INSERT OR REPLACE INTO rag_pages(scene,first,last,digest,center,layout) VALUES(?,?,?,?,?,?)",
            (scene, first, last, h, center, layout),
        ).lastrowid
        words = " ".join(sorted({t for w, b in page for t in terms(w + "：" + b)}))
        db.execute("INSERT INTO rag_words(rowid,words) VALUES(?,?)", (rid, words))
    for rid, _, _ in existing.values():
        db.execute("DELETE FROM rag_words WHERE rowid=?", (rid,))
        db.execute("DELETE FROM rag_pages WHERE rowid=?", (rid,))


def narrow(db, book, ranges, queries, vector, stats):
    """Never score partial pages. Changes and unindexed gaps always use live text."""
    total = sum(b - a + 1 for _, a, b in ranges)
    stats.update(visible=total, selected=total, accelerated=False)
    if db is None or total < THRESHOLD:
        return ranges
    try:
        return _narrow(db, book, ranges, queries, vector, stats)
    except (sqlite3.Error, ValueError, TypeError):
        return ranges


def _narrow(db, book, ranges, queries, vector, stats):
    pages = {}
    pinned = []
    for visit, (scene, a, b) in enumerate(ranges):
        cursor = a
        for rid, i, j, h in db.execute(
            """SELECT rowid,first,last,digest FROM rag_pages
               WHERE scene=? AND first>=? AND first<=? AND last<=? ORDER BY first""",
            (scene, a, b, b),
        ):
            if cursor < i:
                pinned.append((visit, cursor, i - 1))
            if signature(book[scene][i - 1 : j]) != h:
                pinned.append((visit, i, j))
            else:
                pages.setdefault(rid, []).append((visit, i, j))
            cursor = j + 1
        if cursor <= b:
            pinned.append((visit, cursor, b))
    if not pages:
        return ranges
    # Use only authorized page IDs for both lexical and dense scoring.
    db.execute("CREATE TEMP TABLE IF NOT EXISTS visible_pages(id INTEGER PRIMARY KEY)")
    db.execute("DELETE FROM visible_pages")
    db.executemany("INSERT INTO visible_pages VALUES(?)", ((rid,) for rid in pages))
    keywords = list(dict.fromkeys(t for q in queries for t in terms(q)))[:80]
    matches = Counter()
    if keywords:
        expr = " OR ".join('"' + t.replace('"', '""') + '"' for t in keywords)
        keys = set(keywords)
        for rid, words in db.execute(
            """SELECT rowid,words FROM rag_words WHERE rag_words MATCH ?
               AND rowid IN (SELECT id FROM visible_pages)""",
            (expr,),
        ):
            matches[rid] = len(keys.intersection(words.split()))
    # Balance tied hits across the authorized reading order, including late events.
    ordered = sorted(matches, key=lambda k: (-matches[k], pages[k][0]))
    selected = set(ordered[:4])
    selected.update(
        sorted(matches, key=lambda k: (matches[k], pages[k][0]), reverse=True)[:2]
    )
    if vector is not None:
        selected.update(
            r[0]
            for r in db.execute(
                """SELECT p.rowid FROM visible_pages v
            JOIN rag_pages p ON p.rowid=v.id WHERE center IS NOT NULL AND length(center)=?
            ORDER BY vec_distance_cosine(center,?),p.rowid LIMIT 5""",
                (len(vector), vector),
            )
        )
    if not selected:
        # FTS may miss a partial word. In lexical mode keep literal matches and
        # unindexed edges without materializing every row as a BM25 candidate.
        if vector is not None or not keywords:
            return ranges
        from .story_text import normalize

        for rid, locations in pages.items():
            v, i, j = locations[0]
            scene = ranges[v][0]
            text = normalize("\n".join(w + "：" + t for w, t in book[scene][i - 1 : j]))
            if any(k in text for k in keywords):
                selected.add(rid)
    spans = pinned + [s for r in selected for s in pages[r]]
    merged = []
    for visit, i, j in sorted(spans):
        scene, a, b = ranges[visit]
        # Align artificial edges to complete passages. Otherwise every retrieved
        # page creates two missing vectors and forces unnecessary ONNX calls.
        i, j = max(a, i - 3), min(b, j + 3)
        for n in (i, j):
            row = db.execute(
                """SELECT first,last FROM rag_units WHERE scene=? AND level=2
                AND first BETWEEN ? AND ? AND last>=? AND last<=? LIMIT 1""",
                (scene, max(a, n - 23), n, n, b),
            ).fetchone()
            if row:
                i, j = min(i, row[0]), max(j, row[1])
        if merged and merged[-1][0] == visit and i <= merged[-1][2] + 1:
            merged[-1] = (visit, merged[-1][1], max(j, merged[-1][2]))
        else:
            merged.append((visit, i, j))
    stats.update(
        selected=sum(j - i + 1 for _, i, j in merged),
        accelerated=True,
        pages=len(pages),
    )
    return [(ranges[v][0], i, j) for v, i, j in merged]

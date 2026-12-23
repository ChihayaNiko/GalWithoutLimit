"""Rebuildable per-game index. Only original script is shared across world lines."""

import json

from importlib.metadata import PackageNotFoundError, version as installed_version

from .story_chunks import segment
from . import story_pages
from .incremental import digest


SCHEMA = "story-4.0"


def profile(version, dense):
    languages = []
    for module in ("jieba", "sudachipy", "sudachidict_small"):
        try:
            languages.append(module + "=" + installed_version(module))
        except PackageNotFoundError:
            pass
    return "|".join([SCHEMA, version if dense else "lexical", *languages])


def hierarchy(book, ranges, encoder=None, rows=(), previous=None):
    tokenizer = getattr(encoder, "tokenizer", None)

    def size(text):
        if tokenizer and len(text) <= 320:
            return len(tokenizer.encode(text).ids)
        return len(text)

    return segment(book, ranges, rows, encoder=encoder, size=size, previous=previous)


def build(
    db, book, encoder, state, version, batch_size, force, priority=None, dirty=None
):
    from . import incremental as inc
    import time

    started = time.monotonic()
    inc.setup(db)
    state["fts5"] = story_pages.setup(db)
    indexed = set(r[0] for r in db.execute("SELECT DISTINCT scene FROM rag_pages"))
    mode = profile(version, encoder is not None)
    saved = dict(
        db.execute("SELECT scene,signature FROM rag_scenes WHERE profile=?", (mode,))
    )
    state.update(
        stage="多粒度剧情建库中",
        total=len(book),
        count=0,
        reused=0,
        hits=0,
        sentences=0,
        passages=0,
        writes=0,
        stable=0,
    )
    cache = (
        inc.Cache(db, encoder, version, state, force, batch_size) if encoder else None
    )
    signatures = {}
    shifts = {}
    waiting = {r[0] for r in db.execute("SELECT scene FROM rag_jobs")}
    with db:
        for scene, lines in book.items():
            if (
                dirty is not None
                and not force
                and scene in saved
                and scene not in dirty
                and scene not in waiting
            ):
                state["reused"] += 1
                state["count"] += 1
                continue
            signature = digest(
                json.dumps(lines, ensure_ascii=False, separators=(",", ":"))
            )
            if not force and saved.get(scene) == signature:
                if scene not in indexed and state["fts5"]:
                    story_pages.publish(db, scene, lines)
                state["reused"] += 1
                state["count"] += 1
                if scene not in waiting:
                    continue
                db.execute(
                    "DELETE FROM rag_jobs WHERE scene=? AND operation!='force'",
                    (scene,),
                )
                if not db.execute(
                    "SELECT 1 FROM rag_jobs WHERE scene=?", (scene,)
                ).fetchone():
                    continue
                state["reused"] -= 1
                state["count"] -= 1
            signatures[scene] = signature
            old = dict(
                db.execute(
                    "SELECT first,digest FROM rag_units WHERE scene=? AND level=0",
                    (scene,),
                )
            )
            # Realign an unchanged suffix even if an insertion shifted its line numbers.
            hashes = [digest(f"{w}：{t}") for w, t in lines]
            a = 1
            while a <= len(lines) and old.get(a) == hashes[a - 1]:
                a += 1
            shift = len(lines) - len(old)
            b = len(lines)
            while b >= a and b - shift >= a and old.get(b - shift) == hashes[b - 1]:
                b -= 1
            shifts[scene] = shift
            b = max(a, b)
            inc.enqueue(
                db,
                scene,
                "force" if force else "update",
                0 if scene == priority else 1 if scene.startswith("OCR · ") else 2,
                a,
                b,
                mode,
            )
        for (scene,) in db.execute(
            "SELECT scene FROM rag_scenes UNION SELECT scene FROM rag_jobs"
        ).fetchall():
            if scene not in book:
                if state["fts5"]:
                    story_pages.remove(db, scene)
                for table in ("rag_units", "rag_scenes", "rag_jobs", "rag_index_state"):
                    db.execute(f"DELETE FROM {table} WHERE scene=?", (scene,))
    jobs = db.execute(
        "SELECT scene,operation,first,last FROM rag_jobs ORDER BY priority,updated"
    ).fetchall()
    state["queued"] = len(jobs)
    for scene, op, a, b in jobs:
        lines = book[scene]
        with db:
            db.execute(
                "UPDATE rag_jobs SET status='running',attempts=attempts+1 WHERE scene=?",
                (scene,),
            )
        try:
            reuse = scene in saved and op != "force"
            if cache:
                cache.force = op == "force"
            prior = {}
            if reuse:
                shift = shifts[scene]
                for i, j, t in db.execute(
                    "SELECT first,last,body FROM rag_units WHERE scene=? AND level=2 AND first<last",
                    (scene,),
                ):
                    if j < a:
                        prior[i] = (j, t)
                    elif i + shift > b:
                        prior[i + shift] = (j + shift, t)
            units = (
                hierarchy(
                    book, [(scene, 1, len(lines))], cache, previous=(prior, a, b, state)
                )
                if lines
                else []
            )
            if cache:
                cache([c.text for c in units if c.level == 2])
            inc.publish(
                db, scene, lines, units, cache, mode, signatures[scene], state, reuse
            )
            state["count"] += 1
            state["queued"] -= 1
        except Exception as exc:
            with db:
                db.execute(
                    "UPDATE rag_jobs SET status='failed',error=?,updated=? WHERE scene=?",
                    (type(exc).__name__, time.time(), scene),
                )
            raise
    with db:
        db.execute("DROP TABLE IF EXISTS previous_chunks")
        db.execute("DROP TABLE IF EXISTS memories")
    inc.stats(db, state)
    state["elapsed_ms"] = round((time.monotonic() - started) * 1000)
    with db:
        db.execute(
            "INSERT OR REPLACE INTO rag_metrics VALUES(1,?)", (json.dumps(state),)
        )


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
            continue
        counts = json.loads(raw)
        if not isinstance(counts, dict) or not all(
            type(n) is int and n > 0 for n in counts.values()
        ):
            return list(local(start, end)), {}, {}
        tokens[n] = counts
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
        if any(n not in tokens for n in range(a, b + 1)):
            continue
        text = render(a, b)[offset : offset + length]
        if digest(text) != h:
            continue
        passages.extend(local(cursor, a - 1))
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
        if any(i not in tokens for i in range(max(start, n - 3), min(end, n + 3) + 1)):
            continue
        windows[n] = (max(a, start), min(b, end))
    return passages, tokens, windows

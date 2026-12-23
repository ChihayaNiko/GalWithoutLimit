"""Route-scoped retrieval shared by reading and play."""

import logging
import sqlite3
from contextlib import ExitStack, closing
from itertools import chain

from .ranking import rank
from .story_text import Lexicon, in_scope
from . import rag_store
from .story_chunks import scene_boundary
from .story_index import cosine, query_vector, speakers


def excerpt(text, query, limit=360):
    """Keep the lexical match even when a six-line block exceeds the prompt budget."""
    if len(text) <= limit:
        return text
    starts = [*range(0, len(text) - limit, limit // 2), len(text) - limit]
    windows = [(dict(text=text[i : i + limit]), None) for i in starts]
    best = rank(query, windows, 1)
    return best[0]["text"] if best else text[:limit]


class RagEngine:
    def __init__(self, index):
        self.index = index

    def segment(self, world, rows=()):
        """Build a scoped view of all five levels without updating shared storage."""
        encoder = self.index.encoder if self.index and self.index.ready else None
        return rag_store.hierarchy(world.book, world.ranges, encoder, rows)

    def _candidates(self, book, ranges, turns, query, world):
        vector = None
        history = {}
        if self.index and self.index.ready:
            try:
                vector = query_vector(self.index, query)
                if turns and hasattr(world, "similarities"):
                    history = world.similarities(self.index, query, vector)
            except Exception:
                logging.warning("Query embedding unavailable, using lexical retrieval")
        hits = []
        with ExitStack() as stack:
            db = None
            if self.index and self.index.available:
                try:
                    connection = (
                        self.index.connect()
                        if vector
                        else sqlite3.connect(self.index.path)
                    )
                    db = stack.enter_context(closing(connection))
                    db.execute("BEGIN")
                except (sqlite3.Error, ImportError, OSError, RuntimeError):
                    logging.warning("Index unavailable, using live script")
                    db = None
            for scene, start, end in ranges:
                try:
                    passages, tokens, windows = rag_store.scoped(
                        db, book, scene, start, end, vector
                    )
                except (sqlite3.Error, ValueError, TypeError):
                    logging.warning("Stale index, using live script")
                    passages, tokens, windows = rag_store.scoped(
                        None, book, scene, start, end, None
                    )
                begin = len(hits)
                for a, b, text, score in passages:
                    hits.append(
                        (dict(scene=scene, first=a, last=b, text=text, level=2), score)
                    )
                for n in range(start, end + 1):
                    w, t = book[scene][n - 1]
                    hits.append(
                        (
                            dict(
                                scene=scene,
                                first=n,
                                last=n,
                                text=f"{w}：{t}",
                                level=0,
                                bounds=windows.get(n, (start, end)),
                                _terms=tokens.get(n),
                            ),
                            None,
                        )
                    )
                # Chronology must follow the visit, not the level of granularity.
                hits[begin:] = sorted(hits[begin:], key=lambda pair: pair[0]["first"])
        original = len(hits)
        for i, turn in enumerate(turns, 1):
            for j, p in enumerate(turn["paragraphs"], 1):
                hits.append(
                    (
                        dict(
                            scene=f"续写第 {i} 轮",
                            first=j,
                            last=j,
                            text=p,
                            level="history",
                        ),
                        history.get((i, j)),
                    )
                )
        return hits, original, vector

    def search(self, book, ranges, turns, query, limit=6, world=None):
        hits, original, vector = self._candidates(book, ranges, turns, query, world)
        self._fill_visible(hits, vector)
        lexicon = Lexicon.visible(book, ranges, getattr(world, "view", None))
        ranked = rank(
            query, hits, limit * 5, speakers(hits[:original]), lexicon=lexicon
        )
        # Tail fallback is lazy, so large scripts do not need a second result list.

        tail = (
            dict(r, level="tail")
            for r, _ in reversed(hits[:original])
            if r["level"] == 0
        )
        selected = select(book, chain(ranked, tail), limit)
        return [
            dict(
                scene=r["scene"],
                first=r["first"],
                last=r["last"],
                text=excerpt(r["text"], query, 720),
            )
            for r in selected
        ]

    def _fill_visible(self, hits, vector):
        # Partial chunks and ephemeral paragraphs have no reusable full-block vector.
        # Bound CPU work to one batch, never persist side-story text.
        if vector is None:
            return
        missing = [
            i for i, (r, score) in enumerate(hits) if score is None and r["level"] != 0
        ][-12:]
        if not missing:
            return
        try:
            vectors = self.index.encoder([hits[i][0]["text"] for i in missing])
            with closing(self.index.connect()) as db:
                for i, encoded in zip(missing, vectors, strict=True):
                    (distance,) = db.execute(
                        "SELECT vec_distance_cosine(?,?)", (encoded, vector)
                    ).fetchone()
                    hits[i] = hits[i][0], cosine(distance)
        except Exception:
            logging.warning("Visible excerpts will use lexical retrieval where needed")

    def for_play(self, world, query, actors, rows):
        hits, original, vector = self._candidates(
            world.book, world.ranges, world.turns, query, world
        )
        self._fill_visible(hits, vector)
        sources = {
            (r["scene"], r["line"]): r["id"] for r in rows if r["kind"] == "原文"
        }
        paragraphs = iter(r["id"] for r in rows if r["kind"] == "续写")
        for i, (hit, _) in enumerate(hits):
            hit["id"] = (
                sources[hit["scene"], hit["first"]]
                if i < original
                else next(paragraphs)
            )
        hits.extend(
            (dict(id=r["id"], text=r["text"], level=4), None)
            for r in rows
            if r["kind"] in ("事件", "变化", "约定", "关系", "事实")
            and ("known" not in r or set(actors).issubset(r["known"]))
            and (r.get("origin") == "ledger" or in_scope(r, world.ranges))
        )
        lexicon = Lexicon.visible(world.book, world.ranges, world.view, rows)
        ranked = rank(query, hits, 24, actors, lexicon=lexicon)
        selected = select(world.book, ranked, 4)
        related = [dict(id=r["id"], text=excerpt(r["text"], query)) for r in selected]
        count = sum(score is not None for _, score in hits)
        return related, dict(
            mode="hybrid" if count else "lexical",
            candidates=len(hits),
            vectors=count,
            hits=[r["id"] for r in related],
            levels=[r["level"] for r in selected],
        )


def expand(book, row):
    if row["level"] != 0:
        return row
    lines = book[row["scene"]]
    start, end = row["bounds"]
    a = b = row["first"]
    while a > start and row["first"] - a < 3 and not scene_boundary(*lines[a - 1]):
        a -= 1
    while b < end and b - row["first"] < 3 and not scene_boundary(*lines[b]):
        b += 1
    text = "\n".join(f"{w}：{t}" for w, t in lines[a - 1 : b])
    return dict(row, first=a, last=b, text=text, level=1)


def select(book, ranked, limit):
    result = []
    spans = set()
    seen = set()
    for row in ranked:
        if len(result) >= limit:
            break
        hit = expand(book, row)
        text = hit["text"].strip()
        if not text or text in seen:
            continue
        if hit["level"] in (1, 2, "tail"):
            positions = {
                (hit["scene"], n) for n in range(hit["first"], hit["last"] + 1)
            }
            if spans.intersection(positions):
                continue
            spans.update(positions)
        seen.add(text)
        result.append(hit)
    return result

"""Route-scoped retrieval shared by reading and play."""

import logging
import sqlite3
from contextlib import ExitStack, closing
from .story_query import understand, shortlist

from .ranking import rank
from .story_text import Lexicon, in_scope
from . import rag_store, story_pages
from .story_chunks import scene_boundary
from .story_index import StoryIndex, cosine, query_vector, speakers


def excerpt(text, query, limit=360):
    """Keep the lexical match even when a six-line block exceeds the prompt budget."""
    if len(text) <= limit:
        return text
    starts = [*range(0, len(text) - limit, limit // 2), len(text) - limit]
    windows = [(dict(text=text[i : i + limit]), None) for i in starts]
    best = rank(query, windows, 1)
    return best[0]["text"] if best else text[:limit]


class RagEngine:
    def __init__(self, index, *, accelerate=True):
        self.accelerate = accelerate
        self.index = index
        self.lex_cache = index if isinstance(index, StoryIndex) else None
        self.stats = {}

    def segment(self, world, rows=()):
        """Build a scoped view of all five levels without updating shared storage."""
        encoder = self.index.encoder if self.index and self.index.ready else None
        return rag_store.hierarchy(world.book, world.ranges, encoder, rows)

    def _candidates(self, book, ranges, turns, query, world, plan=None):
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
            if plan is None:
                aliases = getattr(getattr(world, "view", None), "names", {})
                plan = understand(query, (), aliases.items())
            self.stats = {}
            ranges = story_pages.narrow(
                db if self.accelerate else None,
                book,
                ranges,
                plan.queries,
                vector,
                self.stats,
            )
            self.selected_ranges = ranges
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
        lexicon = Lexicon.visible(
            book,
            self.selected_ranges,
            getattr(world, "view", None),
            cache=self.lex_cache,
        )
        names = speakers(hits[:original])
        plan = understand(query, sorted(names), lexicon.aliases)
        ranked = self._rank(plan, hits, lexicon, names, limit, vector)
        selected = select(book, ranked, limit)
        return [
            dict(
                scene=r["scene"],
                first=r["first"],
                last=r["last"],
                text=excerpt(r["text"], query, 720),
                confidence=r["confidence"],
            )
            for r in selected
        ]

    def _rank(self, plan, hits, lexicon, names, limit, vector):
        if vector is not None:
            try:
                with closing(self.index.connect()) as db:
                    return shortlist(
                        plan,
                        hits,
                        lexicon,
                        names,
                        limit,
                        db,
                        self.index.encoder,
                        vector,
                    )
            except (sqlite3.Error, ImportError, OSError, RuntimeError):
                logging.warning("Using local rules for reranking")
        return shortlist(plan, hits, lexicon, names, limit)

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

    def for_play(self, world, query, actors, rows, mode="side", memories=()):
        preliminary = understand(
            query, actors, getattr(world.view, "names", {}).items(), memories
        )
        hits, original, vector = self._candidates(
            world.book, world.ranges, world.turns, query, world, preliminary
        )
        self._fill_visible(hits, vector)
        sources = {
            (r["scene"], r["line"]): r["id"] for r in rows if r["kind"] == "原文"
        }
        # For extracted facts keep all contributing source lines, not just the last.
        fact_refs = {
            r["id"]: [
                sources[r["scene"], n]
                for n in r.get("lines", [r.get("line")])
                if (r["scene"], n) in sources
            ]
            for r in rows
            if r.get("origin") in ("agent1", "agent2", "graph")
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
        visible = [
            r for r in rows if "known" not in r or set(actors).issubset(r["known"])
        ]
        lexicon = Lexicon.visible(
            world.book, self.selected_ranges, world.view, visible, cache=self.lex_cache
        )
        plan = understand(query, actors, lexicon.aliases, memories)
        limit = 5 if mode == "side" else 8
        ranked = self._rank(plan, hits, lexicon, actors, limit, vector)
        selected = select(world.book, ranked, limit)
        related = [dict(id=r["id"], text=excerpt(r["text"], query)) for r in selected]
        count = sum(score is not None for _, score in hits)
        return related, dict(
            mode="hybrid" if count else "lexical",
            candidates=len(hits),
            scope=self.stats,
            variants=len(plan.queries),
            intents=list(plan.intents),
            time=plan.time,
            citations=[
                dict(
                    id=r["id"],
                    confidence=r["confidence"],
                    level=r["level"],
                    refs=[
                        sources[r["scene"], n] for n in range(r["first"], r["last"] + 1)
                    ]
                    if r["level"] in (1, 2)
                    else fact_refs.get(r["id"]) or [r["id"]],
                )
                for r in selected
            ],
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
    remaining = [expand(book, row) for row in ranked]
    for hit in remaining:
        sample = hit["text"][:1200]
        hit["_shingles"] = set(zip(sample, sample[1:]))
    fingerprints = []
    while remaining and len(result) < limit:

        def utility(hit):
            words = hit["_shingles"]
            duplicate = max(
                (len(words & old) / max(1, len(words | old)) for old in fingerprints),
                default=0,
            )
            return hit.get("_score", 0) - 0.32 * duplicate

        hit = max(remaining, key=utility)
        remaining.remove(hit)
        text = hit["text"].strip()
        if not text or text in seen:
            continue
        if hit["level"] in (1, 2):
            positions = {
                (hit["scene"], n) for n in range(hit["first"], hit["last"] + 1)
            }
            if spans.intersection(positions):
                continue
            spans.update(positions)
        seen.add(text)
        fingerprints.append(hit.pop("_shingles"))
        result.append(hit)
    return result

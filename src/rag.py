"""Route-scoped retrieval shared by reading and play."""

import hashlib
import logging
from contextlib import closing

from .ranking import rank
from .story_text import Lexicon
from .story_chunks import segment
from .story_index import VERSION, cosine, query_vector, speakers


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
        """Build the visible hierarchy without writing to the legacy vector store."""
        encoder = self.index.encoder if self.index and self.index.ready else None
        tokenizer = getattr(encoder, "tokenizer", None)

        def size(text):
            # Unknown spans can collapse to one token in a Chinese-only vocabulary.
            if tokenizer and len(text) <= 320:
                return len(tokenizer.encode(text).ids)
            return len(text)

        return segment(world.book, world.ranges, rows, encoder=encoder, size=size)

    def _scores(self, ranges, turns, query, world):
        scores, history = {}, {}
        if not self.index or not self.index.ready:
            return scores, history, None
        try:
            vector = query_vector(self.index, query)
        except Exception:
            logging.warning("Query embedding unavailable, using lexical retrieval")
            return scores, history, None
        if turns and hasattr(world, "similarities"):
            history = world.similarities(self.index, query, vector)
        try:
            with closing(self.index.connect()) as db:
                for scene, start, end in ranges:
                    rows = db.execute(
                        """SELECT first,last,digest,vec_distance_cosine(vector,?) FROM memories
                        WHERE scene=? AND first>=? AND last<=?""",
                        (vector, scene, start, end),
                    )
                    for a, b, h, distance in rows:
                        scores[scene, a, b, h] = cosine(distance)
        except Exception:
            logging.warning("Script vectors unavailable, using lexical retrieval")
        return scores, history, vector

    def _candidates(self, book, ranges, turns, query, world):
        scores, history, vector = self._scores(ranges, turns, query, world)
        hits, seen = [], set()
        for scene, start, end in ranges:
            a = start
            while a <= end:
                b = min(end, ((a - 1) // 6 + 1) * 6)
                if (scene, a, b) not in seen:
                    seen.add((scene, a, b))
                    text = "\n".join(f"{w}：{t}" for w, t in book[scene][a - 1 : b])
                    digest = hashlib.sha256((VERSION + text).encode()).hexdigest()
                    hits.append(
                        (
                            dict(scene=scene, first=a, last=b, text=text),
                            scores.get((scene, a, b, digest)),
                        )
                    )
                a = b + 1
        original = len(hits)
        for i, turn in enumerate(turns, 1):
            for j, p in enumerate(turn["paragraphs"], 1):
                hits.append(
                    (
                        dict(scene=f"续写第 {i} 轮", first=j, last=j, text=p),
                        history.get((i, j)),
                    )
                )
        return hits, original, vector

    def search(self, book, ranges, turns, query, limit=6, world=None):
        hits, original, _ = self._candidates(book, ranges, turns, query, world)
        lexicon = Lexicon.visible(book, ranges, getattr(world, "view", None))
        results = rank(query, hits, limit, speakers(hits[:original]), lexicon=lexicon)
        # Only the reader fills spare slots with recent visible passages.
        for i in range(original - 1, -1, -1):
            if len(results) >= limit:
                break
            if hits[i][0] not in results:
                results.append(hits[i][0])
        return results

    def _fill_visible(self, hits, vector):
        # Partial chunks and ephemeral paragraphs have no reusable full-block vector.
        # Bound CPU work to one batch, never persist side-story text.
        if vector is None:
            return
        missing = [i for i, (_, score) in enumerate(hits) if score is None][-12:]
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
        candidates = []
        for i, (hit, score) in enumerate(hits):
            ref = (
                sources[hit["scene"], hit["first"]]
                if i < original
                else next(paragraphs)
            )
            candidates.append((dict(id=ref, text=hit["text"]), score))
        candidates.extend(
            (dict(id=r["id"], text=r["text"]), None)
            for r in rows
            if r["kind"] in ("事件", "变化", "约定")
        )
        lexicon = Lexicon.visible(world.book, world.ranges, world.view, rows)
        ranked = rank(query, candidates, 4, actors, lexicon=lexicon)
        related = [dict(id=r["id"], text=excerpt(r["text"], query)) for r in ranked]
        count = sum(score is not None for _, score in candidates)
        return related, dict(
            mode="hybrid" if count else "lexical",
            candidates=len(candidates),
            vectors=count,
            hits=[r["id"] for r in related],
        )

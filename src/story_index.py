"""CPU-only indexing of the local script, with progress-limited retrieval."""

import hashlib
import logging
import sqlite3
import sys
import threading
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from .ranking import rank

RUN = Path(__file__).resolve().parents[1] / "runs"
VERSION = "bge-small-zh-v1.5-int8-v1"
BATCH = 12


class Encoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(RUN / "bge/model_quantized.onnx"),
            options,
            providers=["CPUExecutionProvider"],
        )
        self.tokenizer = Tokenizer.from_file(str(RUN / "bge/tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=384)
        self.tokenizer.enable_padding()

    def __call__(self, texts):
        import numpy as np

        rows = self.tokenizer.encode_batch(texts)
        arrays = {
            k: np.asarray([getattr(r, attr) for r in rows], dtype=np.int64)
            for k, attr in [
                ("input_ids", "ids"),
                ("attention_mask", "attention_mask"),
                ("token_type_ids", "type_ids"),
            ]
        }
        result = self.session.run(
            None, {x.name: arrays[x.name] for x in self.session.get_inputs()}
        )[0]
        return [v.tobytes() for v in result[:, 0, :].astype("<f4")]


@lru_cache(maxsize=1)
def shared_encoder():
    return Encoder()


def chunks(book):
    for key, lines in book.items():
        for i in range(0, len(lines), 6):
            text = "\n".join(f"{w}：{t}" for w, t in lines[i : i + 6])
            yield (
                key,
                i + 1,
                min(i + 6, len(lines)),
                text,
                hashlib.sha256((VERSION + text).encode()).hexdigest(),
            )


class StoryIndex:
    def __init__(self, path):
        self.path = path
        self.state = dict(stage="等待建库", count=0, total=0)
        self.encoder = None
        self.ready = False

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        load_vec(db)
        return db

    def build(self, book, encoder=None):
        self.ready = False
        rows = list(chunks(book))
        self.state = dict(stage="加载向量模型", count=0, total=len(rows))
        from . import local_qwen
        runtime = str(RUN / "rag-runtime")
        if not local_qwen.MANAGED and runtime not in sys.path:
            sys.path.insert(0, runtime)
        if not local_qwen.MANAGED and str(RUN / "rag-tokenizer") not in sys.path:
            sys.path.insert(0, str(RUN / "rag-tokenizer"))
        self.encoder = encoder or shared_encoder()
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "CREATE TABLE IF NOT EXISTS memories(scene TEXT, first INTEGER, last INTEGER, body TEXT, digest TEXT, vector BLOB, PRIMARY KEY(scene,first))"
            )
            saved = {
                (k, a): h
                for k, a, h in db.execute("SELECT scene,first,digest FROM memories")
            }
            valid = {(k, a): h for k, a, b, t, h in rows}
            with db:
                db.executemany(
                    "DELETE FROM memories WHERE scene=? AND first=?",
                    [pair for pair, h in saved.items() if valid.get(pair) != h],
                )
            pending = [r for r in rows if saved.get(r[:2]) != r[4]]
            self.state.update(stage="后台建库中", count=len(rows) - len(pending))
            self.ready = True
            for i in range(0, len(pending), BATCH):
                batch = pending[i : i + BATCH]
                vectors = self.encoder([r[3] for r in batch])
                with db:
                    db.executemany(
                        "INSERT OR REPLACE INTO memories VALUES(?,?,?,?,?,?)",
                        [(*r, v) for r, v in zip(batch, vectors, strict=True)],
                    )
                self.state["count"] += len(batch)
        self.state["stage"] = "索引就绪"

    def search(self, key, n, query):
        if not self.ready:
            return []
        vector = query_vector(self, query)
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT first,last,body,vec_distance_cosine(vector,?)
                FROM memories WHERE scene=? AND last<=? ORDER BY first""",
                (vector, key, n),
            )
            candidates = [
                (dict(first=a, last=b, text=t), cosine(d)) for a, b, t, d in rows
            ]
        return rank(query, candidates, 4, speakers(candidates))

    def start(self, book):
        def run():
            try:
                self.build(book())
            except Exception:
                logging.exception("Story index")
                self.state["stage"] = "索引异常，请检查 runs/rag-runtime 与 runs/bge"

        threading.Thread(target=run, daemon=True, name="story-index").start()


index = StoryIndex(RUN / "story-v1.sqlite3")


def load_vec(db):
    import sqlite_vec

    db.enable_load_extension(True)
    try:
        sqlite_vec.load(db)
    finally:
        db.enable_load_extension(False)


def query_vector(index, query):
    return index.encoder(["为这个句子生成表示以用于检索相关文章：" + query])[0]


def cosine(distance):
    return None if distance is None else 1 - distance


def speakers(rows):
    return {
        line.partition("：")[0]
        for row, _ in rows
        for line in row["text"].splitlines()
        if "：" in line
    }


def search_path(index, book, ranges, turns, query, limit=6, world=None):
    """Rank only complete authorized slices. Never return stale cached text."""
    scores = {}
    similarities = {}
    if index.ready:
        try:
            vector = query_vector(index, query)
            if world and turns:
                similarities = world.similarities(index, query, vector)
            with closing(index.connect()) as db:
                for scene, start, end in ranges:
                    rows = db.execute(
                        """SELECT first,last,digest,vec_distance_cosine(vector,?) FROM memories
                        WHERE scene=? AND first>=? AND last<=?""",
                        (vector, scene, start, end),
                    )
                    for a, b, h, distance in rows:
                        scores[scene, a, b, h] = cosine(distance)
        except Exception:
            logging.exception("Scoped vector retrieval unavailable")
    hits = []
    seen = set()
    for scene, start, end in ranges:
        a = start
        while a <= end:
            b = min(end, ((a - 1) // 6 + 1) * 6)
            if (scene, a, b) not in seen:
                seen.add((scene, a, b))
                text = "\n".join(f"{w}：{t}" for w, t in book[scene][a - 1 : b])
                h = hashlib.sha256((VERSION + text).encode()).hexdigest()
                hits.append(
                    (
                        dict(scene=scene, first=a, last=b, text=text),
                        scores.get((scene, a, b, h)),
                    )
                )
            a = b + 1
    names = speakers(hits)
    original = len(hits)
    for i, t in enumerate(turns, 1):
        for j, p in enumerate(t["paragraphs"], 1):
            hits.append(
                (
                    dict(scene=f"续写第 {i} 轮", first=j, last=j, text=p),
                    similarities.get((i, j)),
                )
            )
    results = rank(query, hits, limit, names)
    # Preserve the reader's context fallback even during reindexing.
    for i in range(original - 1, -1, -1):
        if len(results) >= limit:
            break
        if hits[i][0] not in results:
            results.append(hits[i][0])
    return results

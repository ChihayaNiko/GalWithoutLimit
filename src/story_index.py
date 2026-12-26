"""CPU-only indexing of the local script, with progress-limited retrieval."""

from collections import OrderedDict
import logging
import json
import sqlite3
import sys
import threading
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from .ranking import rank
from . import rag_store

RUN = Path(__file__).resolve().parents[1] / "runs"
VERSION = "multilingual-e5-small-int8-v1"
BATCH = 12
DIMENSIONS = 384
HISTORY_FLOOR = 0.78


def activate_runtime():
    """Use the same local RAG packages in the server, evaluations and tests."""
    from . import local_qwen

    if local_qwen.MANAGED:
        return
    for folder in ("rag-runtime", "rag-tokenizer"):
        path = RUN / folder
        if path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))


class Encoder:
    def __init__(self):
        activate_runtime()
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(RUN / "e5/model_int8.onnx"),
            options,
            providers=["CPUExecutionProvider"],
        )
        self.tokenizer = Tokenizer.from_file(str(RUN / "e5/tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()

    def __call__(self, texts):
        return self._encode(texts, "passage: ")

    def queries(self, texts):
        return self._encode(texts, "query: ")

    def _encode(self, texts, prefix):
        import numpy as np

        if not texts:
            return []
        rows = self.tokenizer.encode_batch([prefix + t for t in texts])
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
        mask = arrays["attention_mask"][:, :, None].astype(np.float32)
        pooled = (result * mask).sum(axis=1) / mask.sum(axis=1)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if (
            pooled.shape != (len(texts), DIMENSIONS)
            or not np.isfinite(norms).all()
            or (norms <= 0).any()
        ):
            raise ValueError("E5 向量维度或数值异常")
        return [v.tobytes() for v in (pooled / norms).astype("<f4")]


@lru_cache(maxsize=1)
def shared_encoder():
    return Encoder()


class StoryIndex:
    def __init__(self, path, history_path=None):
        self.history_path = history_path
        self.path = path
        self.state = dict(stage="等待建库", count=0, total=0)
        self.encoder = None
        self.ready = False
        self.available = False
        self.cache_lock = threading.Lock()
        self.query_cache = OrderedDict()
        self.lexicon_cache = OrderedDict()
        self.build_lock = threading.Lock()
        self.history_guard = threading.Lock()
        self.repairing = self.history_dirty = False

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            load_vec(db)
        except Exception:
            db.close()
            raise
        return db

    def prune(self):
        from . import incremental

        if not self.available or not self.build_lock.acquire(blocking=False):
            raise ValueError("请等待索引就绪后再清理")
        try:
            with closing(sqlite3.connect(self.path, timeout=10)) as db:
                if db.execute("SELECT 1 FROM rag_jobs LIMIT 1").fetchone():
                    raise ValueError("请等待索引任务完成后再清理")
                return incremental.prune(db, self.state)
        finally:
            self.build_lock.release()

    def queue_history(self):
        if not self.ready or not self.history_path:
            return
        with self.history_guard:
            self.history_dirty = True
            if self.repairing:
                return
            self.repairing = True

        def repair():
            while True:
                with self.history_guard:
                    if not self.history_dirty:
                        self.repairing = False
                        return
                    self.history_dirty = False
                with self.build_lock:
                    self.repair_history()

        threading.Thread(target=repair, daemon=True, name="history-index").start()

    def repair_history(self):
        self.state["history_pending"] = True
        try:
            self.state["history_updated"] = reindex_history(
                self.history_path, self.encoder
            )
            self.state["history_pending"] = False
        except Exception:
            logging.exception("History vectors deferred until next indexing pass")

    def build(self, book, encoder=None, *, force=False, priority=None, dirty=None):
        with self.build_lock:
            self.state = dict(stage="加载检索组件", count=0, total=len(book))
            activate_runtime()
            try:
                active = encoder or shared_encoder()
                db = self.connect()
            except Exception:
                logging.warning("Vector runtime unavailable, building lexical index")
                if self.ready:
                    raise
                active = None
                db = sqlite3.connect(self.path, timeout=10)
            with closing(db):
                rag_store.build(
                    db, book, active, self.state, VERSION, BATCH, force, priority, dirty
                )
            self.encoder = active
            self.available = True
            self.ready = self.encoder is not None
            if self.history_path and self.encoder:
                self.state["stage"] = "更新续写向量"
                self.repair_history()
            self.state.update(
                stage="索引就绪" if self.ready else "关键词索引就绪",
                schema=rag_store.SCHEMA,
            )

    def search(self, key, n, query):
        if not self.ready:
            return []
        vector = query_vector(self, query)
        with closing(self.connect()) as db:
            rows = db.execute(
                """SELECT first,last,body,vec_distance_cosine(vector,?)
                FROM rag_chunks WHERE scene=? AND level=2 AND last<=? ORDER BY first,offset""",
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
                self.state["stage"] = "索引异常，请检查 runs/rag-runtime 与 runs/e5"

        threading.Thread(target=run, daemon=True, name="story-index").start()


index = StoryIndex(RUN / "story-v1.sqlite3", RUN / "worldlines.sqlite3")


def load_vec(db):
    import sqlite_vec

    db.enable_load_extension(True)
    try:
        sqlite_vec.load(db)
    finally:
        db.enable_load_extension(False)


def query_vector(index, query):
    encoder = index.encoder
    key = rag_store.digest(VERSION + "\0" + query)
    if isinstance(index, StoryIndex):
        with index.cache_lock:
            saved = index.query_cache.get(key)
            if saved and saved[0] is encoder:
                index.query_cache.move_to_end(key)
                return saved[1]
    encode = getattr(encoder, "queries", None)
    result = encode([query])[0] if encode else encoder(["query: " + query])[0]
    if isinstance(index, StoryIndex):
        with index.cache_lock:
            index.query_cache[key] = (encoder, result)
            if len(index.query_cache) > 64:
                index.query_cache.popitem(last=False)
    return result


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
    """Compatibility entry point for scoped library and world queries."""
    from .rag import RagEngine

    return RagEngine(index).search(book, ranges, turns, query, limit, world)


def reindex_history(path, encoder):
    """Resume by payload, preserving shared forks, log entries and revisions."""
    from . import storage

    if not path.is_file():
        return 0
    updated = 0
    cursor = 0
    with closing(storage.connect(path)) as db:
        while True:
            records = db.execute(
                """SELECT id,item FROM payloads
                WHERE id>? AND json_type(item,'$.turn.paragraphs')='array'
                AND json_array_length(item,'$.turn.paragraphs') >
                  (SELECT count(*) FROM vectors WHERE payload=payloads.id AND version=?
                   AND length(vector)=? AND paragraph BETWEEN 1 AND json_array_length(payloads.item,'$.turn.paragraphs'))
                ORDER BY id LIMIT 64""",
                (cursor, VERSION, 4 * DIMENSIONS),
            ).fetchall()
            if not records:
                return updated
            upper = records[-1][0]
            ready = set(
                db.execute(
                    """SELECT payload,paragraph FROM vectors
                WHERE payload>? AND payload<=? AND version=? AND length(vector)=?""",
                    (cursor, upper, VERSION, 4 * DIMENSIONS),
                )
            )
            pending = [
                (pid, number, text, item)
                for pid, item in records
                for number, text in enumerate(json.loads(item)["turn"]["paragraphs"], 1)
                if (pid, number) not in ready
            ]
            for i in range(0, len(pending), BATCH):
                batch = pending[i : i + BATCH]
                vectors = encoder([row[2] for row in batch])
                # Inference is outside the transaction. A deleted or replaced
                # payload must not receive a stale vector even if its id was reused.
                with db:
                    for (pid, n, _, item), v in zip(batch, vectors, strict=True):
                        if len(v) != 4 * DIMENSIONS:
                            raise ValueError("续写向量维度异常")
                        updated += db.execute(
                            """INSERT OR REPLACE INTO vectors(payload,paragraph,version,vector)
                            SELECT id,?,?,? FROM payloads WHERE id=? AND item=?""",
                            (n, VERSION, v, pid, item),
                        ).rowcount
            cursor = upper

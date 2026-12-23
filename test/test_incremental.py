import struct
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from src.story_index import StoryIndex
from test.test_rag import load_distance


class Counter:
    def __init__(self):
        self.sentences = []
        self.docs = []

    def queries(self, texts):
        self.sentences.extend(texts)
        return [struct.pack("<ff", 1, 0)] * len(texts)

    def __call__(self, texts):
        self.docs.extend(texts)
        return [struct.pack("<ff", 0, 1)] * len(texts)


class Incremental(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch("src.story_index.load_vec", load_distance)
        p.start()
        self.addCleanup(p.stop)
        self.idx = StoryIndex(Path(tmp.name) / "db")
        self.lines = [["甲", f"图书馆第{i}句话"] for i in range(120)]
        self.book = {"a": self.lines}
        self.enc = Counter()

    def build(self):
        self.enc.sentences.clear()
        self.enc.docs.clear()
        self.idx.build(self.book, self.enc)
        return len(self.enc.sentences)

    def test_delta(self):
        self.assertEqual(self.build(), 120)
        self.assertEqual(self.build(), 0)
        self.lines.append(["乙", "下午去游泳"])
        self.assertEqual(self.build(), 1)
        self.assertLess(self.idx.state["writes"], 20)
        self.lines[55] = ["丙", "另外一句台词"]
        self.assertEqual(self.build(), 1)
        self.lines.pop(22)
        self.assertEqual(self.build(), 0)
        self.lines.append(self.lines[1])
        self.assertEqual(self.build(), 0)
        with closing(self.idx.connect()) as db:
            rows = db.execute(
                "SELECT id,first,last,body FROM rag_chunks ORDER BY id"
            ).fetchall()
        self.idx.build(self.book, self.enc, force=True)
        with closing(self.idx.connect()) as db:
            self.assertEqual(
                rows,
                db.execute(
                    "SELECT id,first,last,body FROM rag_chunks ORDER BY id"
                ).fetchall(),
            )

    def test_shared_cleanup(self):
        self.build()
        self.book["b"] = list(self.lines)
        self.assertEqual(self.build(), 0)
        self.assertEqual(self.enc.docs, [])
        del self.book["a"]
        self.build()
        self.idx.prune()
        self.assertTrue(self.idx.search("b", 120, "图书馆"))
        self.book.clear()
        self.build()
        self.idx.prune()
        self.assertEqual(self.idx.state["cache_bytes"], 0)

    def test_interrupted_update(self):
        self.build()
        self.lines.append(["乙", "全新剧情"])
        with patch.object(self.enc, "queries", side_effect=RuntimeError("fail")):
            with self.assertRaises(RuntimeError):
                self.build()
        self.assertTrue(self.idx.ready)
        with closing(self.idx.connect()) as db:
            self.assertEqual(
                db.execute("SELECT status FROM rag_jobs").fetchone()[0], "failed"
            )
        self.idx = StoryIndex(self.idx.path)
        self.build()
        self.assertEqual(self.idx.state["queued"], 0)

    def test_live_read_during_rebuild(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from src.rag_store import scoped

        self.build()
        self.lines[40] = ["乙", "刚更新的对白"]
        self.lines.append(["乙", "尚未读到的内容"])
        entered, release = Event(), Event()
        encode = self.enc.queries

        def block(texts):
            entered.set()
            release.wait(5)
            return encode(texts)

        with ThreadPoolExecutor(1) as pool, patch.object(self.enc, "queries", block):
            job = pool.submit(self.build)
            try:
                self.assertTrue(entered.wait(3))
                self.assertTrue(self.idx.ready)
                with self.assertRaises(ValueError):
                    self.idx.prune()
                with closing(self.idx.connect()) as db:
                    passages, tokens, _ = scoped(db, self.book, "a", 1, 120, b"x")
                self.assertNotIn(41, tokens)
                self.assertTrue(any(d is not None for *_, d in passages))
                self.assertTrue(
                    any("刚更新" in t and d is None for _, _, t, d in passages)
                )
                self.assertNotIn("尚未读到", str(passages))
                self.assertNotIn("第40句话", str(passages))
            finally:
                release.set()
            job.result()

    def test_ocr_deadline(self):
        from src.incremental import OcrBuffer

        with patch("src.incremental.time.monotonic") as now:
            buf = OcrBuffer()
            for i in range(10):
                now.return_value = i
                buf.add("a")
                self.assertEqual(buf.delay(), min(2, 10 - i))
            buf.add("b")
            self.assertEqual(buf.delay(), 0)
            buf = OcrBuffer()
            for _ in range(12):
                buf.add("a")
            self.assertEqual(buf.delay(), 0)
            buf = OcrBuffer()
            buf.add("a", True)
            self.assertEqual(buf.delay(), 0)

    def test_force_retry_and_priority(self):
        self.book["b"] = [["乙", "当前进度"]]
        self.build()
        with patch.object(self.enc, "queries", side_effect=RuntimeError):
            self.enc.docs.clear()
            with self.assertRaises(RuntimeError):
                self.idx.build(self.book, self.enc, force=True, priority="b")
            self.assertEqual(self.enc.docs, ["乙：当前进度"])
        self.assertEqual(self.build(), 120)
        with closing(self.idx.connect()) as db:
            self.assertEqual(
                dict(db.execute("SELECT kind,length(data) FROM rag_vectors")),
                {"sentences": 4, "passages": 8},
            )
            self.assertEqual(
                dict(db.execute("SELECT scene,revision FROM rag_index_state")),
                {"a": 2, "b": 2},
            )

    def test_partial_batch_restart(self):
        encode = self.enc.queries

        def crash(texts):
            if self.enc.sentences:
                raise RuntimeError
            return encode(texts)

        with patch.object(self.enc, "queries", crash):
            with self.assertRaises(RuntimeError):
                self.build()
        self.idx = StoryIndex(self.idx.path)
        self.assertEqual(self.build(), 108)

    def test_sparse_dialogue_boundaries(self):
        from test.test_rag import encode

        self.enc.queries = encode
        self.lines[:] = [
            [
                "乙",
                "嗯" if i % 4 else ("治疗方案" if i // 40 % 2 else "体育运动") + str(i),
            ]
            for i in range(400)
        ]
        self.build()

        def snapshot():
            with closing(self.idx.connect()) as db:
                return db.execute(
                    "SELECT id,first,last,parent,body FROM rag_chunks ORDER BY id"
                ).fetchall()

        for i, text in [
            (190, "翌日、駅前。"),
            (16, "告别医生"),
            (190, "没有转场"),
            (398, "新的故事"),
        ]:
            self.lines[i] = ["旁白", text]
            self.build()
            rows = snapshot()
            self.idx.build(self.book, self.enc, force=True)
            self.assertEqual(rows, snapshot())

    def test_migrate_matching_e5_passages(self):
        from src.story_index import VERSION
        from src.incremental import digest

        self.lines[:] = [["甲", "测试上一版本升级"]]
        body = "甲：测试上一版本升级"
        with closing(self.idx.connect()) as db, db:
            db.execute("CREATE TABLE rag_chunks(scene,level,body,digest,vector)")
            db.execute(
                "CREATE TABLE rag_scenes(scene TEXT PRIMARY KEY,signature TEXT,profile TEXT)"
            )
            db.execute(
                "INSERT INTO rag_scenes VALUES('a','old',?)", ("story-2.2|" + VERSION,)
            )
            db.execute(
                "INSERT INTO rag_chunks VALUES('a',2,?,?,?)",
                (body, digest(body), bytes(1536)),
            )
        self.build()
        self.assertEqual(self.enc.docs, [])
        with closing(self.idx.connect()) as db:
            self.assertEqual(
                db.execute(
                    "SELECT length(vector) FROM rag_chunks WHERE level=2"
                ).fetchone()[0],
                1536,
            )

    def test_ocr_worker_batches_without_losing_live_text(self):
        from threading import Thread, Event
        from src.game_library import Game
        from src.story_index import search_path
        from src.reading import handle
        from types import SimpleNamespace

        game = Game(self.idx.path.parent, self.idx.path.parent / "db")
        game.sync_allowed = True
        game.index.encoder = self.enc
        submitted = Event()
        original = game.index.build

        def build(*args, **kwargs):
            original(*args, **kwargs)
            submitted.set()

        with patch.object(game.index, "build", side_effect=build) as calls:
            worker = Thread(target=game.worker, daemon=True)
            worker.start()
            try:
                game.record("图书馆里的旧相册", 1, "one")
                key = "OCR · one"
                self.assertEqual(game.status()["buffered"], 1)
                self.assertIn(
                    "旧相册",
                    str(
                        search_path(game.index, game.book, [(key, 1, 1)], [], "旧相册")
                    ),
                )
                for i in range(11):
                    game.record(f"收到第{i}封明信片", i + 2, "one")
                self.assertTrue(submitted.wait(5))
                self.assertEqual(calls.call_count, 1)
                submitted.clear()
                game.record("翌日、駅前。", 13, "one")
                self.assertTrue(submitted.wait(5))
                self.assertEqual(calls.call_args.kwargs["dirty"], {key})
                self.assertEqual(game.status()["buffered"], 0)
                with patch(
                    "src.game_library.catalog", SimpleNamespace(games={game.id: game})
                ):
                    self.assertEqual(game.index.state["cache_count"], 2)
                    self.assertEqual(
                        handle(dict(action="rag-prune", game=game.id))["deleted"], 0
                    )
            finally:
                game.stop()
                worker.join(5)
            self.assertFalse(worker.is_alive())

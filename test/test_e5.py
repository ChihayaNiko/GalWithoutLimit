import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock
from types import SimpleNamespace

from src import storage, story_index as si, model_center
from src.story_chunks import segment
from test.rag_support import HAS_E5


class E5Tests(TestCase):
    def test_manifest(self):
        self.assertEqual(
            [p.name for p in model_center.files("e5")],
            ["model_int8.onnx", "tokenizer.json"],
        )
        self.assertIn("e5", si.VERSION)

    def test_history_upgrade(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / storage.DB
            with closing(storage.connect(path)) as db, db:
                db.execute("INSERT INTO worlds VALUES('w','w',NULL,'{}',1)")
                db.execute(
                    """INSERT INTO log VALUES('w',1,'{"turn":{"paragraphs":["甲","乙"]}}')"""
                )
                db.execute("INSERT INTO embeddings VALUES('w',1,1,'old',X'01')")
                db.execute("INSERT INTO worlds VALUES('fork','fork','w','{}',1)")
                db.execute(
                    "INSERT INTO history SELECT 'fork',seq,payload FROM history WHERE world='w'"
                )
            enc = Mock(return_value=[bytes(1536)] * 2)
            self.assertEqual(si.reindex_history(path, enc), 2)
            self.assertEqual(si.reindex_history(path, enc), 0)
            enc.assert_called_once_with(["甲", "乙"])
            with closing(storage.connect(path)) as db:
                self.assertEqual(
                    db.execute(
                        "SELECT version,length(vector),count(*) FROM embeddings GROUP BY version"
                    ).fetchall(),
                    [(si.VERSION, 1536, 4)],
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM payloads").fetchone()[0], 1
                )

    def test_japanese_boundary(self):
        lines = [["甲", "図書室で本を読む。"]] * 10 + [["乙", "電車が出発する。"]] * 10

        def encode(texts):
            return [(1, 0) if "図書" in t else (0, 1) for t in texts]

        chunks = segment({"s": lines}, [("s", 1, 20)], encoder=encode)
        self.assertEqual([x.last for x in chunks if x.level == 2], [10, 20])

    @skipUnless(HAS_E5, "optional local E5")
    def test_real_embeddings(self):
        import numpy as np

        enc = si.shared_encoder()
        docs = enc(["図書室で先輩と待ち合わせた。", "看護師が傷口に包帯を巻いた。"])
        q = si.query_vector(SimpleNamespace(encoder=enc), "在哪里借书看书？")
        matrix = np.stack([np.frombuffer(v, dtype="<f4") for v in [q, *docs]])
        self.assertEqual(matrix.shape, (3, 384))
        np.testing.assert_allclose(np.linalg.norm(matrix, axis=1), 1, atol=1e-5)
        self.assertGreater(matrix[0] @ matrix[1], matrix[0] @ matrix[2])
        self.assertNotEqual(q, enc(["在哪里借书看书？"])[0])

    def test_reindex_survives_interruption(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / storage.DB
            with closing(storage.connect(path)) as db, db:
                db.execute("INSERT INTO worlds VALUES('w','w',NULL,'{}',1)")
                import json

                db.execute(
                    "INSERT INTO log VALUES('w',1,?)",
                    (json.dumps({"turn": {"paragraphs": ["话"] * 13}}),),
                )
            enc = Mock(side_effect=[[bytes(1536)] * 12, RuntimeError("interrupted")])
            with self.assertRaises(RuntimeError):
                si.reindex_history(path, enc)
            enc = Mock(return_value=[bytes(1536)])
            self.assertEqual(si.reindex_history(path, enc), 1)
            enc.assert_called_once_with(["话"])

    def test_scene_version_invalidates_old_vectors(self):
        from test.test_rag import load_distance
        from unittest.mock import patch

        with (
            tempfile.TemporaryDirectory() as temp,
            patch("src.story_index.load_vec", load_distance),
        ):
            idx = si.StoryIndex(Path(temp) / "game.sqlite3")
            book = {"s": [["甲", "故事"]]}
            with patch.object(si, "VERSION", "legacy-bge"):
                idx.build(book, lambda rows: [bytes(2048)])
            idx.build(book, lambda rows: [bytes(1536)])
            with closing(idx.connect()) as db:
                self.assertEqual(
                    db.execute(
                        "SELECT length(vector) FROM rag_chunks WHERE level=2"
                    ).fetchall(),
                    [(1536,)],
                )
                self.assertEqual(idx.state["reused"], 0)

    def test_verified_mirror(self):
        from unittest.mock import patch

        with (
            patch.object(model_center.voice_setup, "transfer", side_effect=OSError),
            patch.object(model_center.voice_setup, "download") as download,
        ):
            model_center.work("model-install", "e5")
            self.assertEqual(download.call_count, 2)
            for call, (_, rel, sha) in zip(
                download.call_args_list, model_center.TEXT["e5"], strict=True
            ):
                self.assertTrue(
                    call.args[0].startswith(
                        "https://modelscope.cn/models/Xenova/multilingual-e5-small/"
                    )
                )
                self.assertEqual(call.args[1:3], (si.RUN / rel, sha))

    def test_history_never_restores_deleted_turn(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / storage.DB
            with closing(storage.connect(path)) as db, db:
                db.execute("INSERT INTO worlds VALUES('w','w',NULL,'{}',1)")
                db.execute(
                    """INSERT INTO log VALUES('w',1,'{"turn":{"paragraphs":["甲"]}}')"""
                )

            def remove(_):
                with closing(storage.connect(path)) as db, db:
                    db.execute("DELETE FROM worlds")
                return [bytes(1536)]

            self.assertEqual(si.reindex_history(path, remove), 0)
            with closing(storage.connect(path)) as db:
                self.assertEqual(
                    db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0], 0
                )

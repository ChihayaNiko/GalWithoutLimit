from contextlib import closing
import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from src.knowledge import Knowledge, extract


class KnowledgeTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "knowledge.sqlite3"
        self.k = Knowledge(self.path)
        self.rows = [["甲", "先等一下。"], ["乙", "一起走吧。"]] * 5
        self.note = dict(
            kind="关系", people=["甲", "乙"], summary="两人商量同行", refs=[1, 2]
        )

    def test_validate(self):
        other = [
            dict(self.note, kind="变化", refs=[1]),
            dict(self.note, refs=[12]),
            dict(self.note, people=["甲", "丙"]),
        ]
        with patch(
            "src.knowledge.ask",
            return_value=json.dumps(dict(notes=[*other, self.note])),
        ):
            self.assertEqual(extract(self.rows, 1, 1, 10), [self.note])

    def test_no_future_cross_game_or_scene(self):
        self.k.sync({"s": self.rows})
        self.k.step(lambda *_: [self.note])
        self.assertEqual(self.k.read("s", 7), [])
        self.assertEqual(self.k.read("other", 10), [])
        self.assertEqual(Knowledge(self.path.with_name("other.db")).read("s", 10), [])
        self.assertEqual(
            self.k.read("s", 8)[0]["evidence"], [tuple(x) for x in self.rows[:2]]
        )

    def test_resume_invalidate_and_delete(self):
        self.k.sync({"s": self.rows})
        self.k.step(lambda *_: [self.note])
        restored = Knowledge(self.path)
        restored.sync({"s": self.rows})
        self.assertEqual(restored.status()["done"], 1)
        restored.step(lambda *_: [])
        self.assertEqual(restored.status()["done"], 2)
        self.rows[0] = ["甲", "替换"]
        restored.sync({"s": self.rows})
        self.assertEqual(restored.status()["done"], 0)
        self.assertEqual(restored.read("s", 10), [])
        restored.sync({})
        with closing(restored.connect()) as db:
            self.assertEqual(
                db.execute("select count(*) from source_lines").fetchone()[0], 0
            )

    def test_retry_pause_and_stale_generation(self):
        self.k.sync({"s": self.rows[:8]})

        def bad(*args):
            raise ValueError()

        self.k.step(bad)
        self.assertEqual(self.k.status()["failed"], 1)
        self.k.toggle(False)
        self.assertTrue(Knowledge(self.path).status()["paused"])
        self.k.toggle(True)
        self.assertEqual(self.k.status()["failed"], 0)

        def changed(*args):
            self.k.sync({"s": self.rows[:5]})
            return [self.note]

        self.k.step(changed)
        self.assertEqual(self.k.status()["done"], 0)
        self.assertEqual(self.k.read("s", 10), [])

    def test_repair(self):
        event = dict(self.note, kind="事件")
        with patch(
            "src.knowledge.ask",
            side_effect=["invalid", "invalid", json.dumps({"notes": [event]})],
        ) as model:
            self.assertEqual(extract(self.rows, 1, 1, 10), [event])
            self.assertEqual(model.call_args.args[1], 260)

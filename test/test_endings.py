from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src import reading
from src.endings import discover, SENREN
from src.knowledge import Knowledge


class EndingTests(TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.book = {
            "a/ending.ks": [["甲", "约好看海"], ["乙", "明天见面"]],
            "b/结局.ks": [["丙", "另一线秘密"]],
            "start.ks": [["甲", "初遇"]],
        }
        self.enterContext(patch.object(reading, "RUN", folder))
        self.enterContext(patch.object(reading, "library", return_value=self.book))
        self.enterContext(patch("src.knowledge.legacy", Knowledge(folder / "k.db")))
        self.cloud = self.enterContext(patch.object(reading.DeepSeek, "complete"))

    def call(self, action, **data):
        return reading.handle(dict(data, action=action), "fake")

    def test_known_routes_from_xp3_and_legacy(self):
        for prefix in ["", "scn.xp3!/"]:
            book = {prefix + s: [["甲", "终幕"]] for s in SENREN}
            self.assertEqual(len(discover(book, not prefix)), 8)
        self.assertFalse(discover({"114/3": [["甲", "其他游戏"]]}))

    def test_choose_ending_without_replay(self):
        cards = self.call("endings")["endings"]
        self.assertEqual(len(cards), 2)
        card = cards[0]
        ref = self.call("ending-start", **card)
        other = self.call("ending-start", **card)
        self.assertNotEqual(ref["world"], other["world"])
        w = self.call("world-open", **ref)
        self.assertTrue(w["ending"])
        self.assertEqual(w["ranges"], [("a/ending.ks", 1, 2)])
        self.assertFalse(w["turns"])
        req = dict(ref, who="甲", wish="出发")
        payload = self.call("preview", **req)
        self.assertIn("明天见面", str(payload))
        self.assertNotIn("另一线秘密", str(payload))
        self.cloud.assert_not_called()
        self.cloud.return_value = {"paragraphs": ["一起出发。"]}
        self.call("write", **req, confirmed=payload, brief="约好看海", send=True)
        self.assertIn("明天见面", str(self.cloud.call_args.args[2]))
        self.assertNotIn("另一线秘密", str(self.cloud.call_args.args[2]))

    def test_analysis_respects_cutoff_and_consent(self):
        card = self.call("ending-info", key="a/ending.ks", n=1)
        with self.assertRaises(ValueError):
            self.call("ending-analyze", **card)
        self.cloud.assert_not_called()
        self.cloud.return_value = dict(summary="约定")
        self.assertEqual(
            self.call("ending-analyze", **card, send=True)["summary"], "约定"
        )
        payload = str(self.cloud.call_args.args[2])
        self.assertIn("约好看海", payload)
        self.assertNotIn("明天见面", payload)
        self.assertNotIn("另一线秘密", payload)
        self.book["a/ending.ks"][0][1] = "内容变化"
        with self.assertRaisesRegex(ValueError, "变化"):
            self.call("ending-start", **card, title="甲线")

    def test_ordinary_world_still_starts_at_first_line(self):
        graph = dict(start="a", nodes={"a": dict(scene="a/ending.ks", last=2)})
        ref = self.call("world-create", graph=graph, name="普通")
        card = self.call("ending-info", key="start.ks", n=1)
        self.call("ending-start", **card, title="另一存档")
        self.assertEqual(self.call("world-open", **ref)["n"], 1)
        self.assertNotIn(
            "原作结局", str(self.call("preview", **ref, who="甲", wish="出发"))
        )

    def test_demo_save_and_rename(self):
        self.book.clear()
        card, = self.call("endings")["endings"]
        ref = self.call("ending-start", **card)
        self.call("world-rename", **ref, name="海边", previous="后日谈 · " + card["title"])
        with self.assertRaises(ValueError):
            self.call("world-rename", **ref, name="冲突", previous="旧名字")
        self.assertEqual(self.call("world-list")["worlds"][0]["name"], "海边")
        self.assertTrue(self.call("world-open", **ref)["afterStory"])

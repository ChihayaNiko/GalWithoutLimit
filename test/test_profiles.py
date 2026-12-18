import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src import profiles, reading
from src.knowledge import Knowledge


class ProfileTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.k = Knowledge(Path(tmp.name) / "knowledge.db")
        self.lines = [["甲", "学姐，明天见！"], ["乙", "好。"]] * 5
        self.k.sync({"s": self.lines})
        self.k.step(lambda *_: [])
        self.fact = dict(name="甲", field="称呼", target="乙", text="学姐", refs=[1])

    def test_filter(self):
        facts = [
            self.fact,
            dict(self.fact, text="姐姐"),
            dict(self.fact, refs=[True]),
            dict(self.fact, field="性格特征"),
            dict(self.fact, field="行为习惯", refs=[1, 2]),
            dict(self.fact, refs=[9]),
            dict(self.fact, target="丙"),
            dict(self.fact, field="长期变化"),
        ]
        with patch("src.profiles.ask", return_value=json.dumps(dict(facts=facts))):
            self.k.profile_step()
        result = self.k.profile("s", 8, "甲")
        self.assertEqual(set(result), set(profiles.SECTIONS))
        self.assertEqual(
            result["语言风格"]["称呼"],
            [
                dict(
                    text="学姐",
                    target="乙",
                    refs=[1, 2],
                    evidence=list(map(tuple, self.lines[:2])),
                )
            ],
        )
        self.assertFalse(any(result["核心人格"].values()))
        self.assertFalse(self.k.profile("s", 7, "甲")["语言风格"]["称呼"])
        self.assertFalse(self.k.profile("s", 8, "乙")["语言风格"]["称呼"])
        self.assertFalse(self.k.profile("other", 8, "甲"))

    def test_resume_and_writer(self):
        self.k.profile_step(
            lambda *_: [
                dict(self.fact, field=f, text=t, refs=[1, 2])
                for f, t in [
                    ("短时情绪", "突然生气"),
                    ("不应该知道的秘密", "秘密内容"),
                    ("未知信息", "未知内容"),
                    ("信任程度", "愿意托付"),
                ]
            ]
        )
        self.k.step(lambda *_: [])
        self.k.profile_step(
            lambda *_: [
                dict(self.fact, field="信任程度", text="不再信任", refs=[9, 10])
            ]
        )
        restored = Knowledge(self.k.path)
        restored.sync({"s": self.lines})
        self.assertFalse(restored.profile_step())
        with (
            patch("src.knowledge.legacy", restored),
            patch.object(reading, "library", return_value={"s": self.lines}),
            patch.object(
                reading.DeepSeek, "complete", return_value=dict(brief="摘要")
            ) as model,
            patch("src.story_index.index.search", return_value=[]),
        ):
            req = dict(key="s", who="甲", n=10)
            dossier = reading.handle(dict(req, action="profile"))["profile"]
            self.assertEqual(
                [e["text"] for e in dossier["人物关系"]["信任程度"]],
                ["愿意托付", "不再信任"],
            )
            reading.handle(dict(req, action="analyze"), "fake")
            prompt = str(model.call_args.args[2])
            self.assertIn("不再信任", prompt)
            for text in ("突然生气", "秘密内容", "未知内容", "愿意托付"):
                self.assertNotIn(text, prompt)
        restored.sync({})
        self.assertEqual(restored.status()["profiled"], 0)

    def test_failure_and_stale_result(self):
        with patch.object(profiles, "ask", return_value="bad"):
            self.k.profile_step()
        self.assertEqual(self.k.status()["profile_failed"], 1)
        self.k.toggle(True)

        def changed(*args):
            self.k.sync({"s": self.lines[:4]})
            return [self.fact]

        self.assertTrue(self.k.profile_step(changed))
        self.assertEqual(self.k.status()["profiled"], 0)

from unittest import TestCase
from unittest.mock import patch
from src import reading


class ReadingTest(TestCase):
    def setUp(self):
        self.book = {
            "a": [["甲", "在哪里见面？"], ["乙", "就在车站吧。"], ["甲", "未来信息"]],
            "b": [["甲", "其他路线"]],
        }
        p = patch.object(reading, "library", return_value=self.book)
        p.start()
        self.addCleanup(p.stop)

    def test_match(self):
        self.assertEqual(
            reading.handle(
                {
                    "timeline": [
                        dict(kind="unknown", text="缺字"),
                        dict(kind="dialogue", text="「就在车站吧」"),
                    ]
                }
            ),
            dict(key="a", n=2),
        )

    def test_ambiguous(self):
        self.book["b"].append(["乙", "就在车站吧。"])
        with self.assertRaises(ValueError):
            reading.locate(self.book, [dict(kind="dialogue", text="就在车站吧")])

    def test_isolation(self):
        with patch.object(
            reading.DeepSeek,
            "complete",
            return_value=dict(brief="乙：就在车站吧。\n新段落"),
        ) as ask:
            data = reading.handle(
                dict(key="a", n=2, who="甲", action="analyze"), "fake"
            )
            self.assertIn("新段落", data["brief"])
            prompts = str(ask.call_args_list)
            self.assertIn("在哪里见面", prompts)
            self.assertNotIn("未来信息", prompts)
            self.assertNotIn("其他路线", prompts)

    def test_interactive_agents_require_key(self):
        with (
            patch.object(reading.DeepSeek, "complete") as cloud,
            patch.object(reading, "ask") as local,
        ):
            for action in ("analyze", "decide", "review"):
                with self.assertRaisesRegex(ValueError, "DEEPSEEK_API_KEY"):
                    reading.handle(
                        dict(key="a", n=2, who="甲", action=action, wish="出发")
                    )
            cloud.assert_not_called()
            local.assert_not_called()

    def test_analysis_wire_format(self):
        import io
        import json

        answer = {
            "choices": [{"message": {"content": json.dumps({"brief": "主动询问地点"})}}]
        }
        with patch(
            "src.deepseek.urlopen", return_value=io.BytesIO(json.dumps(answer).encode())
        ) as wire:
            result = reading.handle(
                dict(key="a", n=2, who="甲", action="analyze"), "fake"
            )
        sent = json.loads(wire.call_args.args[0].data)
        self.assertEqual(sent["model"], "deepseek-flash")
        self.assertEqual(result["model"], sent["model"])
        context = json.loads(sent["messages"][1]["content"])
        self.assertEqual(context["samples"], "在哪里见面？")
        self.assertEqual(result["brief"], "主动询问地点")

    def test_invalid(self):
        for n in [True, -1, 0, 4]:
            with self.assertRaises(ValueError):
                reading.handle(dict(key="a", n=n))
        with self.assertRaises(ValueError):
            reading.handle(dict(key="a", n=1, who="乙", wish="继续"))

    def test_cloud_boundary(self):
        req = dict(
            action="write", brief="语气温和", wish="散步", history="刚出门", raw="私密"
        )
        with patch(
            "src.continuation.DeepSeek.complete",
            return_value={"paragraphs": ["经过公园。"]},
        ) as api:
            with self.assertRaises(ValueError):
                reading.handle(req, "key")
            api.assert_not_called()
            result = reading.handle(dict(req, send=True), "key")
            self.assertEqual(
                api.call_args.args[2],
                dict(brief="语气温和", wish="散步", history="刚出门"),
            )
            self.assertEqual(result["choices"], [])

    def test_demo_choices(self):
        from src.continuation import DEMO

        req = dict(action="write", send=True, key=DEMO, brief="电台", wish="等待")
        with patch(
            "src.continuation.DeepSeek.complete",
            return_value={"paragraphs": ["天黑了"], "choices": ["走", "走"]},
        ):
            with self.assertRaises(RuntimeError):
                reading.handle(req, "key")

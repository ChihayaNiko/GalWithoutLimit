from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from src.live_reader import Matcher
from src.game_sources import scan
from src.worldlines import validate


class Features(TestCase):
    def test_speaker_and_typo(self):
        m = Matcher(
            {
                "a": [["甲", "今天一起去海边散步吧"]],
                "b": [["乙", "今天一起去海边散步吧"]],
            }
        )
        self.assertEqual(m.match("今天一起去海边散步吧", "乙"), ("b", 1))
        self.assertIsNone(m.match("今天一起去海边散歩吧", "甲"))
        self.assertEqual(m.candidates[0]["key"], "a")

    def test_routes(self):
        from src.route_parser import draft

        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "main.rpy").write_text(
                'label start:\n    "开始"\n    menu:\n        "左":\n            jump left\n        "右":\n            jump right\nlabel left:\n    "左边"\n    return\nlabel right:\n    "右边"\n    return',
                encoding="utf8",
            )
            routes = {}
            book, _ = scan(root, routes)
            result = draft(routes, book, "main.rpy", 1)
            graph = result["graph"]
            validate(graph, book)
            start = graph["nodes"][graph["start"]]
            self.assertEqual(start["last"], 1)
            self.assertEqual([e["label"] for e in start["next"]], ["左", "右"])
            self.assertEqual(
                [graph["nodes"][e["to"]]["first"] for e in start["next"]], [2, 3]
            )

    def test_ks(self):
        from src.route_parser import draft

        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.ks").write_text(
                '*start\n甲：开始\n[jump storage="b.ks" target=*end]', encoding="utf8"
            )
            (root / "b.ks").write_text("*end\n甲：再见", encoding="utf8")
            routes = {}
            book, _ = scan(root, routes)
            graph = draft(routes, book, "a.ks", 1)["graph"]
            validate(graph, book)
            self.assertEqual(len(graph["nodes"]), 2)

    def test_models(self):
        from src import model_center as center

        with TemporaryDirectory() as d, patch.object(center, "ROOT", Path(d)):
            result = center.handle({"action": "models"}, "PRIVATE_KEY")
            self.assertNotIn("PRIVATE_KEY", str(result))
            self.assertEqual(
                {m["id"] for m in result["models"]},
                {
                    "cloud",
                    "vad",
                    "llm",
                    "bge",
                    "sense",
                    "qwen",
                    "ecapa",
                    "siglip",
                    "vl",
                    "turbo",
                    "pix2pix",
                    "zimage",
                    "edit",
                },
            )
            with self.assertRaises(ValueError):
                center.handle({"action": "model-install", "model": "../bad"}, "")

    def test_confirm_and_ocr(self):
        from src.game_library import Game

        with TemporaryDirectory() as d:
            root = Path(d)
            g = Game(root, root / "db")
            g.book = {"a": [["甲", "重复的台词"]], "b": [["甲", "重复的台词"]]}
            g.matcher = Matcher(g.book)
            g.record("重复的台词", 1, "one", "甲")
            self.assertIsNone(g.latest)
            frame = g.frame_id
            hit = dict(key="b", n=1, frame=frame)
            self.assertEqual(g.confirm_position(hit)["key"], "b")
            with self.assertRaises(ValueError):
                g.confirm_position(hit)
            g.record("重复的台词", 2, "two", "甲")
            with self.assertRaises(ValueError):
                g.confirm_position(hit)
            opts = dict(language="ja", top=72)
            g.configure_ocr(opts)
            self.assertEqual(Game(root, root / "db", g.id).ocr, opts)
            with self.assertRaises(ValueError):
                g.configure_ocr(dict(language="ja", top=101))

    def test_failed_job_releases_lock(self):
        from src import model_center as center

        with (
            patch.object(center, "job", {"running": True}),
            patch.object(center, "work", side_effect=OSError("sensitive")),
        ):
            with self.assertRaises(ValueError):
                center.handle(dict(action="model-check", model="voice"), "")
            center.run("model-check", "voice")
            self.assertFalse(center.job["running"])
            self.assertNotIn("sensitive", center.job["message"])

    def test_model_cancel(self):
        from src import model_center as center

        with (
            patch.object(center, "job", {"running": True, "action": "model-install"}),
            patch.object(center, "cancel") as stop,
        ):
            center.handle(dict(action="model-cancel"), "")
            stop.set.assert_called_once()

    def test_dynamic_jump_never_guessed(self):
        from src.route_parser import draft

        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "main.rpy").write_text(
                'label start:\n    "开始"\n    jump expression next_label\nlabel left:\n    "秘密"',
                encoding="utf8",
            )
            routes = {}
            book, _ = scan(root, routes)
            result = draft(routes, book, "main.rpy", 1)
            self.assertTrue(result["warnings"])
            self.assertEqual(len(result["graph"]["nodes"]), 1)

    def test_inline_menu_isolated(self):
        from src.route_parser import draft

        with TemporaryDirectory() as d:
            root = Path(d)
            (root / "main.rpy").write_text(
                'label start:\n    "开始"\n    menu:\n        "左":\n            "左线秘密"\n        "右":\n            "右线秘密"\n    "汇合"\n    return',
                encoding="utf8",
            )
            routes = {}
            book, _ = scan(root, routes)
            graph = draft(routes, book, "main.rpy", 1)["graph"]
            nodes = graph["nodes"]
            start = nodes[graph["start"]]
            self.assertEqual(start["last"], 1)
            children = [nodes[e["to"]] for e in start["next"]]
            self.assertEqual(
                [(n["first"], n["last"]) for n in children], [(2, 2), (3, 3)]
            )
            self.assertEqual(
                [nodes[n["next"][0]["to"]]["first"] for n in children], [4, 4]
            )

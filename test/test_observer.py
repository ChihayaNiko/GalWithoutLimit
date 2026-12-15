import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from src.observer.reader import interpret, read_frames, save_reports
from src.observer.memory import timeline, write_review


class ObserverTest(unittest.TestCase):
    def test_text_only_evidence_and_source_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            frame = {"frame": "frame-0000.png", "time_ms": 100,
                     "title": "游戏", "lines": ["今 天 下 雨 了。", "New Game"]}
            (folder / "frames.jsonl").write_text(json.dumps(frame), encoding="utf-8-sig")
            clean = next(read_frames(folder))
            self.assertEqual(clean["lines"], ["今天下雨了。", "New Game"])
            self.assertNotIn("title", clean)
            model = Mock()
            event = {"kind": "narration", "text": "下雨", "sources": [frame["frame"]]}
            model.complete.return_value = {"summary": "雨天", "events": [event]}
            result = interpret(folder, model)
            original = result.read_bytes()
            self.assertEqual(json.loads(original)[0]["events"], [event])
            event["sources"] = ["missing.png"]
            with self.assertRaisesRegex(ValueError, "未知截图"):
                interpret(folder, model)
            self.assertEqual(result.read_bytes(), original)

    def test_partial_lines_nameplates_and_scene_changes(self):
        samples = [
            ["〖小雨〗"], ["小雨"], ["〖小雨〗", "「下雨了"],
            ["〖小雨〗", "「下雨了。」"], ["〖小雨〗", "「下雨了。」"],
            ["〖小雨〗", "「下雨了。」"], ["雨点落在窗上。"],
        ]
        frames = [dict(frame=f"frame-{i:04}.png", time_ms=i * 500, lines=["〖小雨〗"],
                       dialogue=lines, scene_change=i == 5) for i, lines in enumerate(samples)]
        items = timeline(frames)
        self.assertEqual([item["kind"] for item in items],
                         ["unknown", "dialogue", "dialogue", "narration"])
        self.assertEqual(items[1]["frame"], "frame-0003.png")
        self.assertEqual(items[1]["speaker"], "小雨")
        self.assertEqual(items[1]["text"], "「下雨了。」")

    def test_menu_and_unknown_stay_out_of_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            frames = [dict(frame="frame-0000.png", time_ms=0,
                           lines=["系统设置", "恢复默认设置"], dialogue=["【小雨】", "「预览」"]),
                      dict(frame="frame-0001.png", time_ms=1, lines=["<script>alert(1)</script>"])]
            write_review(folder, frames)
            self.assertNotIn("预览", (folder / "memory.md").read_text(encoding="utf-8"))
            self.assertNotIn("<script>", (folder / "review.html").read_text(encoding="utf-8"))

    def test_import_agent_and_preserve_previous_review_on_invalid_response(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            frame = dict(frame="frame-0000.png", time_ms=1, lines=["你好"])
            (folder / "frames.jsonl").write_text(json.dumps(frame), encoding="utf-8")
            report = dict(summary="对方打招呼", events=[dict(kind="dialogue", speaker="旅人",
                          text="问好", sources=[frame["frame"]])])
            save_reports(folder, report)
            memory = (folder / "memory.md").read_text(encoding="utf-8")
            self.assertIn("旅人", memory)
            report["events"][0]["sources"] = ["frame-9999.png"]
            with self.assertRaises(ValueError):
                save_reports(folder, report)
            self.assertEqual((folder / "memory.md").read_text(encoding="utf-8"), memory)

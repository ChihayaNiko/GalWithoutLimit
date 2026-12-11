import base64
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

from server import FIXTURE, ROOT, ROUTE_CASE
from src.studio import audit_scene, rewrite_lines, snapshot_brief, validate_snapshot, web_bundle
from src.web_jobs import WebJobs


class StudioTest(unittest.TestCase):
    def setUp(self):
        self.route, self.other = ROUTE_CASE["routes"]
        self.snapshot = validate_snapshot(self.route["snapshot"])
        self.graph = self.route["scene"]

    def test_brief_isolates_current_ending(self):
        brief = snapshot_brief(self.snapshot, ROUTE_CASE["wish"], FIXTURE["assets"])
        self.assertIn(self.snapshot["evidence"], brief)
        self.assertNotIn(self.other["snapshot"]["evidence"], brief)

    def test_rewrite_changes_only_unlocked_selection(self):
        model = Mock()
        model.complete.return_value = {"lines": {"ask": "今晚能留下来吗？"}}
        edited = rewrite_lines(model, self.graph, self.snapshot, ["ask"], ["close"], "克制一点")
        self.assertEqual(edited["nodes"]["ask"][:2], self.graph["nodes"]["ask"][:2])
        self.assertEqual(edited["nodes"]["ask"][2], "今晚能留下来吗？")
        self.assertEqual(edited["nodes"]["ask"][3], self.graph["nodes"]["ask"][3])
        self.assertEqual(edited["nodes"]["close"], self.graph["nodes"]["close"])
        self.assertNotEqual(self.graph["nodes"]["ask"][2], edited["nodes"]["ask"][2])
        with self.assertRaisesRegex(ValueError, "锁定"):
            rewrite_lines(model, self.graph, self.snapshot, ["close"], ["close"], "改掉")
        self.assertEqual(model.complete.call_count, 1)
        model.complete.return_value["lines"]["close"] = "被锁定。"
        with self.assertRaisesRegex(ValueError, "选区"):
            rewrite_lines(model, self.graph, self.snapshot, ["ask"], ["close"], "克制一点")

    def test_audit_only_keeps_verifiable_quotes(self):
        model = Mock()
        issue = {"node": "ask", "quote": "你能留下吗？", "field": "characters",
                 "source": "许澄习惯先用小动作表达关心。", "fix": "可以先加一个动作。"}
        model.complete.return_value = {"issues": [issue, {**issue, "source": "另一条线的资料"}]}
        result = audit_scene(model, self.graph, self.snapshot)
        self.assertEqual(result["unverified"], 1)
        self.assertEqual(result["issues"][0]["source"], issue["source"])

    def test_web_archive_contains_versioned_data_used_assets_and_safe_html(self):
        script = json.loads(json.dumps(self.graph))
        script["title"] = "</script><img src=x onerror=alert(1)>"
        script["nodes"]["close"][0] = "未配置的背景"
        archive, missing = web_bundle(script, FIXTURE["assets"], ROOT / "public")
        with ZipFile(BytesIO(archive)) as files:
            story = json.loads(files.read("story.json"))
            html = files.read("index.html").decode()
            self.assertEqual(story["schemaVersion"], 1)
            self.assertEqual(story["scene"], script)
            self.assertIn("assets/waiting-room.jpg", files.namelist())
            self.assertNotIn("assets/platform.jpg", files.namelist())
            self.assertNotIn(script["title"], html)
            self.assertNotIn('src="/', html)
            self.assertEqual(missing, ["未配置的背景"])

    def test_custom_background_overrides_sample_and_is_packaged(self):
        image = (ROOT / "public/assets/platform.jpg").read_bytes()
        url = "data:image/jpeg;base64," + base64.b64encode(image).decode()
        archive, missing = web_bundle(self.graph, FIXTURE["assets"], ROOT / "public", {"waiting-room": url})
        self.assertFalse(missing)
        with ZipFile(BytesIO(archive)) as files:
            data = json.loads(files.read("story.json"))
            self.assertEqual(files.read(data["assets"]["waiting-room"]), image)
            self.assertNotIn("assets/waiting-room.jpg", files.namelist())
        with self.assertRaisesRegex(ValueError, "JPEG"):
            web_bundle(self.graph, (), ROOT / "public", {"waiting-room": "data:image/svg+xml;base64,AAAA"})

    def test_retry_conversion_reuses_committed_chapter_and_job_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            jobs = WebJobs(Path(directory), FIXTURE)
            harness = Mock()

            def write(workspace, brief, **_):
                self.assertIn(self.snapshot["evidence"], brief.read_text(encoding="utf-8"))
                output = workspace / "output/novel"
                chapter = output / "chapters/01.md"
                chapter.parent.mkdir(parents=True)
                chapter.write_text("章节终稿", encoding="utf-8")
                return output

            harness.run_novel.side_effect = write
            harness.export_gal.side_effect = [ValueError("转换失败"), [(None, self.graph)]]
            request = {"snapshot": self.snapshot, "sampleAssets": False, "branches": True, "instruction": ROUTE_CASE["wish"]}
            events = []
            with self.assertRaisesRegex(ValueError, "转换失败"):
                jobs.run(harness, request, events.append)
            result = jobs.run(harness, None, events.append, job=events[0]["job"])
            self.assertEqual(result["scene"], self.graph)
            self.assertEqual(harness.run_novel.call_count, 1)
            self.assertEqual(harness.export_gal.call_count, 2)
            self.assertEqual(result["snapshot"], self.snapshot)
            self.assertIn("seconds", result["metrics"])

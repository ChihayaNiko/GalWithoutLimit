import json
import os
import subprocess
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from src.deepseek import DeepSeek
from src.gal_import import SECTIONS, build_markdown, extract_notes, scan_folder
from src.novel import BINARY, find_chapters, write_novel


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        proxy = patch.dict(os.environ, {"NO_PROXY": "127.0.0.1,localhost"})
        proxy.start()
        self.addCleanup(proxy.stop)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()

    def mock_server(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/chat/completions"

    def test_galgame_snapshot_to_markdown(self):
        game = self.root / "game"
        game.mkdir()
        (game / "story.rpy").write_text('label start:\n    xu "你为什么这么问？"\n', encoding="utf-8")
        (game / "style.md").write_text('用第一人称，保留未解的寄件人线索。\n', encoding="utf-8")
        (game / "platform.jpg").touch()
        (game / "scripts.rpa").touch()
        (self.root / "outside.txt").write_text("must not be imported", encoding="utf-8")
        (game / "linked.txt").symlink_to(self.root / "outside.txt")
        fragments, images, skipped = scan_folder(game)
        self.assertEqual([s["path"] for s in fragments], ["story.rpy", "style.md"])
        self.assertEqual(images, ["platform.jpg"])
        self.assertEqual([s[0] for s in skipped], ["scripts.rpa"])
        calls = []

        class Stub(BaseHTTPRequestHandler):
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(data)
                notes = {key: [] for key in SECTIONS}
                notes["characters"] = [{"text": "许澄会反问（推断）。", "sources": ["S00001"]}]
                notes["style"] = [{"text": "第一人称。", "sources": ["S00002"]}]
                payload = {"choices": [{"message": {"content": json.dumps(notes)}, "finish_reason": "stop"}]}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

        model = DeepSeek("test-key", self.mock_server(Stub))
        notes = extract_notes(model, fragments)
        markdown = build_markdown("示例", notes, fragments, images, skipped, "续篇写三章。")
        self.assertIn("许澄会反问（推断）。", markdown)
        self.assertIn("## 人物关系与变化", markdown)
        self.assertIn("## 原作剧情节点", markdown)
        self.assertIn("S00001 `story.rpy` 第 1–2 行", markdown)
        self.assertIn("续篇写三章。", markdown)
        self.assertIn("保留路线名", calls[0]["messages"][0]["content"])
        self.assertEqual(calls[0]["model"], "deepseek-flash")
        self.assertEqual(calls[0]["response_format"], {"type": "json_object"})

    def test_rejects_unsupported_source_reference(self):
        class InvalidModel:
            def complete(self, *args):
                return {key: [{"text": "假条目。", "sources": ["missing"]}] for key in SECTIONS}

        with self.assertRaisesRegex(ValueError, "不存在的来源"):
            extract_notes(InvalidModel(), [{"id": "S00001", "text": "text"}])

    def test_workspace_launch_and_chapter_lookup(self):
        binary = self.root / "test-engine"
        brief = self.root / "有空格 的简纲.md"
        brief.write_text("# 源剧情\n人物许澄。", encoding="utf-8")
        completed = subprocess.CompletedProcess([], 0)

        paths = []

        def run(argv, **options):
            self.assertEqual(argv, [str(binary), "--headless", "--prompt-file", str(brief)])
            self.assertEqual(options["cwd"], self.root / "book")
            settings = Path(options["env"]["GALWITHOUTLIMIT_AINOVEL_CONFIG"])
            skills = Path(options["env"]["GALWITHOUTLIMIT_AINOVEL_SKILLS"])
            paths.extend([settings, skills])
            if os.name == "nt":
                check = """
                $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
                foreach ($file in $env:GALWITHOUTLIMIT_AINOVEL_CONFIG, $env:GALWITHOUTLIMIT_AINOVEL_SKILLS) {
                    $rules = [IO.File]::GetAccessControl($file).GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
                    if ($rules.Count -ne 1 -or $rules[0].IdentityReference.Value -ne $sid) { exit 1 }
                }
                """
                subprocess.run(["powershell.exe", "-NoProfile", "-Command", check],
                               env=options["env"], check=True)
            else:
                for path in paths:
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["model"], "deepseek-flash")
            self.assertIn("arbiter", json.loads(skills.read_text(encoding="utf-8")))
            return completed

        binary.touch(mode=0o700)
        with patch("src.novel.run_engine", side_effect=run):
            output = write_novel("test-key", self.root / "book", brief, binary=binary)
        self.assertTrue(paths and all(not path.exists() for path in paths))
        chapter = output / "示例" / "chapters" / "01.md"
        chapter.parent.mkdir(parents=True)
        chapter.write_text("# 夜雨\n\n她推开了门。\n\n插画：platform\n", encoding="utf-8")
        self.assertEqual(find_chapters(output), [chapter])

    @unittest.skipUnless(BINARY.is_file(), "run the ainovel-cli build first")
    def test_real_vendored_engine_reads_markdown(self):
        requests = []

        class Stub(BaseHTTPRequestHandler):
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(data)
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error":{"message":"controlled test rejection"}}')

        endpoint = self.mock_server(Stub)
        brief = self.root / "brief.md"
        brief.write_text("# 日落后的车站\n测试标记 UNIQUE_GAL_CANON_1762\n", encoding="utf-8")
        with patch("src.novel.ENDPOINT", endpoint):
            with (self.root / "run.log").open("wb") as log:
                with self.assertRaises(RuntimeError):
                    write_novel("test-key", self.root / "run", brief, timeout=20, output=log)
        self.assertTrue(requests, (self.root / "run.log").read_text(encoding="utf-8"))
        self.assertTrue(all(data["model"] == "deepseek-flash" for data in requests))
        self.assertTrue(any("UNIQUE_GAL_CANON_1762" in json.dumps(data) for data in requests))
        self.assertTrue(any(
            "## GalWithoutLimit · arbiter" in message.get("content", "")
            for data in requests for message in data.get("messages", [])
            if isinstance(message.get("content"), str)
        ))

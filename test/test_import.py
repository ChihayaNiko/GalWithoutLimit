import json
import os
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from src.deepseek import DeepSeek
from src.gal_import import SECTIONS, build_markdown, extract_notes, scan_folder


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

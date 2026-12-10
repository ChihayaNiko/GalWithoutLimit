import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from src.cot import export_script, validate_script


class CotTest(unittest.TestCase):
    def test_validates_links_regardless_of_node_order(self):
        graph = {
            "title": "候车室", "start": "first",
            "nodes": {
                "last": ["站台", "许澄", "车真的停了。", None],
                "first": ["候车室", "你", "我们出去看看。", "last"],
            },
        }
        self.assertEqual(validate_script(graph), graph)
        for link, message in [("missing", "不存在"), ("first", "循环"), (None, "无法播放")]:
            with self.subTest(link=link), self.assertRaisesRegex(ValueError, message):
                graph["nodes"]["first"][3] = link
                validate_script(graph)

    def test_repairs_bad_links_and_reuses_valid_export(self):
        good = {"title": "夜雨", "start": "a", "nodes": {"a": ["月台", "许澄", "还要等吗？", None]}}
        invalid = {**good, "nodes": {"a": ["月台", "许澄", "还要等吗？", "missing"]}}
        model = Mock()
        model.complete.side_effect = [invalid, good]
        with tempfile.TemporaryDirectory() as tmp:
            chapter = Path(tmp) / "chapters" / "01.md"
            chapter.parent.mkdir()
            chapter.write_text("许澄：还要等吗？", encoding="utf-8")
            path, graph = export_script(model, chapter)
            self.assertEqual(path.parent.name, "gal")
            self.assertEqual(graph, good)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["nodes"], good["nodes"])
            self.assertEqual(export_script(model, chapter), (path, good))
            self.assertEqual(model.complete.call_count, 2)

    def test_short_branches_require_distinct_paths_to_mainline_join(self):
        graph = {
            "title": "末班车", "start": "ask",
            "nodes": {
                "ask": ["候车室", "许澄", "走哪边？", "join"],
                "left": ["候车室", "你", "我去左边看看。", "join"],
                "right": ["候车室", "你", "我从右边过去。", "join"],
                "join": ["站台", "许澄", "在这里会合。", None],
            },
            "choices": {"ask": [
                {"label": "走左边", "target": "left"},
                {"label": "走右边", "target": "right"},
            ]},
        }
        self.assertEqual(validate_script(graph), graph)
        with self.assertRaisesRegex(ValueError, "未启用"):
            validate_script(graph, allow_branches=False)
        for link, message in [(None, "汇合点"), ("ask", "汇合点"), ("left", "循环"), ("right", "共用节点")]:
            with self.subTest(link=link), self.assertRaisesRegex(ValueError, message):
                graph["nodes"]["left"][3] = link
                validate_script(graph)

    def test_branch_export_preserves_linear_file_and_reuses_its_own_cache(self):
        graph = {"title": "夜雨", "start": "a", "nodes": {"a": ["月台", "许澄", "还要等吗？", None]}}
        model = Mock()
        model.complete.return_value = graph
        with tempfile.TemporaryDirectory() as tmp:
            chapter = Path(tmp) / "chapters" / "01.md"
            chapter.parent.mkdir()
            chapter.write_text("许澄：还要等吗？", encoding="utf-8")
            linear_path, _ = export_script(model, chapter)
            linear_content = linear_path.read_bytes()
            branch_path, _ = export_script(model, chapter, branches=True)
            self.assertEqual(branch_path.name, "01.branches.json")
            self.assertEqual(linear_path.read_bytes(), linear_content)
            self.assertIn("choices 对象", model.complete.call_args.args[1])
            self.assertEqual(export_script(model, chapter, branches=True), (branch_path, graph))
            self.assertEqual(model.complete.call_count, 2)

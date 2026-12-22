import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from src.knowledge import Knowledge
from src.knowledge_agent import load_agent
from src.knowledge_mcp import call_tools
from src.world_agent import ROOT, investigate
from src.world_jobs import build
from src.world_mcp import server_for
from src.worldlines import World


class Builder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.k = Knowledge(folder / "knowledge.sqlite3")
        self.book = {
            "车站": [["甲", "未经历"], ["乙", "借伞"], ["甲", "归还"], ["甲", "未来"]],
            "别线": [["乙", "秘密"]],
        }
        data = dict(
            action="world-create",
            name="试验",
            graph=dict(
                start="a",
                nodes={
                    "a": dict(
                        scene="车站",
                        first=2,
                        last=4,
                        facts=[
                            dict(line=i, known=["甲"], pair=["甲", "乙"], text=t)
                            for i, t in [(2, "陌生"), (3, "熟悉")]
                        ],
                    )
                },
            ),
        )
        self.path = folder / "worldlines.sqlite3"
        result = World(self.path, self.book, data).manage(data)
        self.world = World(self.path, self.book, dict(result, action="world-open"))

    def test_cli(self):
        subprocess.run(
            [sys.executable, "gal.py", "--help"], capture_output=True, check=True
        )

    def test_scope_cache_and_stale(self):
        a = build(self.world, self.k)
        self.assertEqual(a, build(self.world, self.k))
        for word in ["未经历", "未来", "秘密", "熟悉"]:
            self.assertNotIn(word, json.dumps(a, ensure_ascii=False))
        self.assertIn("陌生", a["markdown"])
        ref = self.world.append(dict(node="a", end=3))
        with self.assertRaises(ValueError):
            build(self.world, self.k)
        b = build(World(self.path, self.book, ref), self.k)
        self.assertIn("熟悉", b["current"][0]["text"])
        self.assertEqual(len(b["history"]), 1)

    def test_investigate(self):
        cfg = load_agent(ROOT)[0]
        tools = set().union(*cfg["optional"].values())
        self.assertEqual(len(tools), 20)
        rows = [dict(id="L1", kind="原文", text="甲借伞", scene="站", line=1)]
        srv = server_for(rows, tools)
        got = asyncio.run(call_tools(srv, [(t, {}) for t in sorted(tools)]))
        self.assertEqual(len(got), 20)
        model = Mock(
            side_effect=[
                dict(
                    action="investigate",
                    skills=["item-tracking"],
                    calls=[dict(tool="world.get_items", args={})],
                ),
                dict(
                    action="finish",
                    facts=[dict(kind="物品", text="甲借伞", refs=["L1"], quote="借伞")],
                ),
            ]
        )
        self.assertEqual(investigate(rows, "scene", model, [])[0]["refs"], ["L1"])
        for item in [
            dict(
                action="finish",
                facts=[dict(kind="物品", text="甲借伞", refs=["L2"], quote="借伞")],
            ),
            dict(
                action="investigate",
                skills=["item-tracking"],
                calls=[dict(tool="profile.get", args={})],
            ),
        ]:
            with self.assertRaises(ValueError):
                investigate(rows, "scene", Mock(return_value=item), [])

    def test_tags_dependency_and_cloud_scope(self):
        data = dict(
            action="world-create",
            name="全场",
            graph=dict(start="x", nodes={"x": dict(scene="车站", last=4)}),
        )
        ref = World(self.path, self.book, data).manage(data, ending={"title": "测试"})
        world = World(self.path, self.book, ref)
        before = build(world, self.k)
        self.k.sync(self.book)
        from unittest.mock import patch

        note = dict(
            kind="事件",
            people=["乙"],
            summary="乙约定还伞",
            refs=[2],
            certainty="explicit",
            tag="promise",
        )
        with patch(
            "src.knowledge.knowledge_agent.run",
            side_effect=lambda *args: args[-1].update(revision="test") or [note],
        ):
            self.k.step()
        after = build(world, self.k)
        self.assertNotEqual(before["dependency"], after["dependency"])
        self.assertIn("约定", [r["kind"] for r in after["timeline"]])
        mock = Mock(return_value=dict(action="finish", facts=[]))
        with self.assertRaises(ValueError):
            build(world, self.k, "cloud", mock, before["review"])
        mock.assert_not_called()
        build(world, self.k, "cloud", mock, after["review"])
        for call in mock.call_args_list:
            for row in call.args[1]["evidence"]:
                self.assertIn(row, after["review"])

    def test_resume_and_no_promotion(self):
        empty = dict(action="finish", facts=[])

        def local(system, task, budget):
            if task["phase"] == "scene":
                row = next(r for r in task["evidence"] if r["kind"] == "原文")
                return dict(
                    action="finish",
                    facts=[
                        dict(
                            kind="物品", text="推测物品", quote="借伞", refs=[row["id"]]
                        )
                    ],
                )
            raise RuntimeError("中断")

        with self.assertRaises(RuntimeError):
            build(self.world, self.k, "local", local)
        model = Mock(return_value=empty)
        result = build(self.world, self.k, "local", model)
        self.assertEqual(model.call_count, 1)
        self.assertEqual(result["proposals"][0]["text"], "推测物品")
        self.assertNotIn("推测物品", str(result["current"]))

    def test_reading_action(self):
        from unittest.mock import patch

        from src import reading

        with (
            patch.object(reading, "RUN", self.path.parent),
            patch.object(reading, "library", return_value=self.book),
        ):
            result = reading.handle(
                dict(
                    action="world-build",
                    world=self.world.id,
                    revision=1,
                    history="伪造历史",
                )
            )
            self.assertNotIn("伪造历史", str(result))
            with self.assertRaises(ValueError):
                reading.handle(
                    dict(
                        action="world-build",
                        world=self.world.id,
                        revision=1,
                        mode="cloud",
                    ),
                    "mock",
                )

    def test_split_and_conflict(self):
        facts = [
            dict(line=2, known=["乙"], pair=["乙", "甲"], text=t)
            for t in ["同行", "分开", "同行"]
        ]
        graph = dict(
            start="a",
            nodes={
                "a": dict(
                    scene="车站",
                    first=2,
                    last=2,
                    facts=facts,
                    next=[dict(id="go", label="前往", to="b")],
                ),
                "b": dict(scene="车站", first=4, last=4),
            },
        )
        req = dict(action="world-create", name="跳读", graph=graph)
        ref = World(self.path, self.book, req).manage(req)
        step = dict(action="world-step", edge="go", **ref)
        new = World(self.path, self.book, step).manage(step)
        result = build(World(self.path, self.book, new), self.k)
        self.assertFalse(result["current"])
        self.assertEqual(3, len(result["conflicts"]))
        self.assertIn("前往", result["markdown"])
        self.assertNotIn("归还", str(result))

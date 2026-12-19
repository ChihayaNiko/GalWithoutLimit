import asyncio
import json
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src.knowledge import Knowledge
from src.knowledge_agent import dump, load_agent
from src.knowledge_mcp import call_tools, server_for
from src.profile_agent import ROOT


def finish(*facts):
    return dump({"action": "finish", "facts": facts})


def investigate(skill, tool, args):
    return dump(
        {
            "action": "investigate",
            "skills": [skill],
            "calls": [{"tool": tool, "arguments": args}],
        }
    )


class ProfileAgentTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.k = Knowledge(Path(tmp.name) / "test.db")
        self.lines = (
            [("甲", "学姐，箱子我搬吧。"), ("乙", "好。"), ("甲", "不用了，我自己搬。")]
            + [("旁白", "安静。")] * 5
            + [("甲", "我自己收拾。")]
        )
        self.k.sync({"s": self.lines})
        self.k.step(lambda *_: [])
        self.base = {
            "name": "甲",
            "field": "称呼",
            "text": "学姐",
            "target": "乙",
            "refs": [1, 2],
        }

    def read(self, sql):
        with closing(self.k.connect()) as db:
            return db.execute(sql).fetchall()

    def observe(self, *facts):
        with patch("src.profiles.ask", return_value=finish(*facts)):
            self.assertTrue(self.k.profile_step())

    def ready(self):
        self.observe(self.base)
        self.k.step(lambda *_: [])
        self.observe(
            {"name": "甲", "field": "行为观察", "text": "自行收拾", "refs": [9]}
        )

    def test_direction_and_private_belief(self):
        self.observe(
            self.base,
            dict(self.base, name="乙", target="甲"),
            {
                "name": "甲",
                "field": "认知观察",
                "topic": "地点",
                "belief": "suspected",
                "text": "疑似仓库",
                "refs": [1],
            },
            {
                "name": "甲",
                "field": "已知信息",
                "topic": "地点",
                "belief": "suspected",
                "text": "疑似仓库",
                "refs": [1],
            },
        )
        self.assertFalse(self.k.profile("s", 8, "乙")["语言风格"]["称呼"])
        self.assertNotIn("疑似仓库", str(self.k.profile("s", 8, "甲")))
        facts = json.loads(self.read("SELECT facts FROM agent2_runs")[0][0])
        self.assertEqual(len(facts), 2)
        self.assertEqual(facts[1]["status"], "candidate")

    def test_counter_search_required_and_resume(self):
        self.ready()
        self.k = Knowledge(self.k.path)
        trait = {
            "name": "甲",
            "field": "行为习惯",
            "text": "倾向自己动手",
            "refs": [1, 3, 9],
        }
        with patch(
            "src.profiles.ask",
            side_effect=[
                finish(trait),
                investigate(
                    "personality-analysis",
                    "profile.find_counterexamples",
                    {"name": "甲", "query": "请帮忙"},
                ),
                finish(trait),
            ],
        ) as ask:
            self.assertTrue(self.k.consolidate_step())
            self.assertIn("必须先用", ask.call_args_list[1].args[0])
            self.assertIn("跨两块", ask.call_args.args[0])
        self.assertFalse(self.k.profile("s", 8, "甲")["核心人格"]["行为习惯"])
        self.assertEqual(len(self.k.profile("s", 9, "甲")["核心人格"]["行为习惯"]), 1)
        self.assertFalse(self.k.consolidate_step())
        self.lines[0] = ("甲", "改了")
        self.k.sync({"s": self.lines})
        self.assertFalse(self.read("SELECT * FROM agent2_runs"))
        self.assertFalse(self.k.status()["consolidation"])

    def test_all_tools_and_scope(self):
        self.ready()
        cfg = load_agent(ROOT)[0]
        allowed = {t for tools in cfg["optional"].values() for t in tools}
        self.assertEqual(len(allowed), 12)
        args = {
            "source.read_lines": {"first": 1, "last": 2},
            "source.search": {"query": "收拾"},
            "knowledge.search": {"query": "箱子"},
            "knowledge.get_promises": {"participants": ["甲"]},
            "knowledge.get_disclosures": {"query": "箱子"},
            "source.get_interactions": {"name": "甲", "target": "乙"},
            "profile.get_history": {"name": "甲", "field": "称呼"},
            "profile.find_counterexamples": {"name": "甲", "query": "请"},
        }
        with closing(self.k.connect()) as db:
            server = server_for(db, "s", 9, 8, allowed, people={"甲"})
            calls = [(tool, args.get(tool, {"name": "甲"})) for tool in sorted(allowed)]
            data = dict(zip(sorted(allowed), asyncio.run(call_tools(server, calls))))
            self.assertFalse(data["source.search"])
            self.assertIn("学姐", str(data["profile.get_history"]))
            self.assertNotIn("收拾", str(data))
            self.assertEqual(len(data["source.get_interactions"]), 3)

    def test_failure_retry_and_stale(self):
        self.ready()
        with patch(
            "src.profiles.ask",
            return_value=investigate("language-pattern", "profile.get", {"name": "甲"}),
        ) as ask:
            self.k.consolidate_step()
            self.assertEqual(ask.call_count, 4)
        self.assertEqual(self.k.status()["consolidation"], {"failed": 1})
        self.k.toggle(True)

        def changed(*a, **kw):
            self.k.sync({"s": self.lines[:5]})
            return finish()

        with patch("src.profiles.ask", side_effect=changed):
            self.k.consolidate_step()
        self.assertFalse(self.read("SELECT * FROM agent2_tasks"))

    def test_candidates_and_disputed_changes_never_promote(self):
        self.ready()
        trait = {
            "name": "甲",
            "field": "行为习惯",
            "text": "喜欢独自行动",
            "refs": [1, 3, 9],
        }
        with patch(
            "src.profiles.ask",
            side_effect=[finish(trait), finish(dict(trait, status="disputed"))],
        ):
            self.k.consolidate_step()
        self.assertFalse(self.k.profile("s", 9, "甲")["核心人格"]["行为习惯"])
        trace = json.loads(
            self.read("SELECT trace FROM agent2_runs WHERE person='甲'")[0][0]
        )
        self.assertEqual(trace["rounds"][0]["hits"], [3])

    def test_window_excludes_older_tool_citations(self):
        self.lines.extend([("旁白", "。")] * 47 + [("甲", "我自己收拾。")])
        self.k.sync({"s": self.lines})
        self.observe(self.base)
        for _ in range(2):
            self.k.step(lambda *_: [])
            self.observe()
        self.k.step(lambda *_: [])
        with patch(
            "src.profiles.ask",
            side_effect=[
                investigate(
                    "emotion-analysis", "source.read_lines", {"first": 1, "last": 2}
                ),
                finish(
                    {"name": "甲", "field": "行为观察", "text": "搬运", "refs": [1, 57]}
                ),
                finish(),
            ],
        ) as ask:
            self.k.profile_step()
            self.assertEqual(ask.call_count, 3)
        self.assertEqual(self.k.status()["profile_failed"], 0)

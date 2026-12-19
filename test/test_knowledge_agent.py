import json
import tempfile
from contextlib import closing
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src.knowledge import Knowledge
from src.knowledge_agent import dump
from src.local_qwen import ContextOverflow


def finish(*notes):
    return dump({"action": "finish", "notes": notes})


def investigate(skill, *calls):
    return dump(
        {
            "action": "investigate",
            "skills": [skill],
            "calls": [{"tool": tool, "arguments": args} for tool, args in calls],
        }
    )


class AgentTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.k = Knowledge(Path(tmp.name) / "test.db")
        self.rows = (
            [("甲", "周末一起去神社吗？"), ("乙", "好。")]
            + [("旁白", "夜色渐深。")] * 30
            + [("甲", "记得约定吗？"), ("乙", "记得。")]
        )
        self.k.sync({"s": self.rows, "other": [("甲", "神社秘密")]}, priority="s")
        self.fact = {
            "kind": "事件",
            "people": ["甲", "乙"],
            "summary": "约好去神社",
            "refs": [1, 2],
            "certainty": "explicit",
            "tag": "promise",
        }

    def query(self, sql):
        with closing(self.k.connect()) as db:
            return db.execute(sql).fetchall()

    def test_real_mcp_chain_and_partial_route(self):
        with patch(
            "src.knowledge.ask",
            side_effect=[
                finish(self.fact),
                finish(),
                investigate("promise-tracking"),
                investigate(
                    "promise-tracking",
                    ("knowledge.get_promises", {"participants": ["甲", "乙"]}),
                ),
                finish(dict(self.fact, refs=[33, 34], summary="再次确认", related=1)),
            ],
        ) as ask:
            for _ in range(3):
                self.k.step()
            self.assertNotIn("重提不等于履行", ask.call_args_list[2].args[0])
            self.assertIn("重提不等于履行", ask.call_args_list[3].args[0])
            self.assertIn("约好去神社", ask.call_args.args[0])
        self.assertEqual(len(self.k.read("s", 34)), 2)
        self.assertFalse(self.k.read("s", 34, lower=25))
        self.rows[0] = ("甲", "换了约定。")
        self.k.sync({"s": self.rows})
        self.assertFalse(self.query("SELECT * FROM agent1_facts"))

    def test_filtered_tool_results_and_candidate(self):
        with patch(
            "src.knowledge.ask",
            side_effect=[
                investigate(
                    "entity-resolution",
                    ("source.search", {"query": "神社"}),
                    ("entity.resolve", {"query": "约定"}),
                ),
                finish(dict(self.fact, certainty="uncertain")),
            ],
        ) as ask:
            self.k.step()
            self.assertNotIn("神社秘密", ask.call_args.args[0])
            self.assertNotIn("记得约定吗", ask.call_args.args[0])
        self.assertEqual(self.query("SELECT confirmed FROM agent1_facts"), [(0,)])
        self.assertFalse(self.k.read("s", 8))

    def test_denied_calls_and_fallback(self):
        for call in [
            ("source.read_lines", {"first": 1, "last": 9}),
            ("source.read_lines", {"first": 1, "last": 2, "scene": "other"}),
            ("knowledge.search", {"query": "约定"}),
        ]:
            with patch(
                "src.knowledge.ask",
                side_effect=[
                    investigate("promise-tracking", call),
                    finish(dict(self.fact, related=3)),
                    finish(dict(self.fact, refs=[1, 9])),
                ],
            ) as ask:
                self.k.step()
                self.assertEqual(ask.call_args.args[1], 260)
            self.assertEqual(self.k.status()["failed"], 1)
            trace = json.loads(self.query("SELECT trace FROM agent1_runs")[0][0])
            self.assertTrue(all("error" in r for r in trace["rounds"]))
            self.assertFalse(self.query("SELECT * FROM agent1_facts"))
            self.k.toggle(True)

    def test_context_recovery(self):
        self.k.sync({"s": [("甲", "长" * 130)]})
        with patch(
            "src.knowledge.ask", side_effect=[ContextOverflow(), finish()]
        ) as ask:
            self.k.step()
            self.assertIn("长" * 130, ask.call_args_list[0].args[0])
            self.assertNotIn("长" * 66, ask.call_args.args[0])
        self.assertEqual(self.k.status()["done"], 1)

    def test_tool_budget_and_legacy_projection(self):
        call = ("source.search", {"query": "甲"})
        with patch(
            "src.knowledge.ask",
            side_effect=[
                investigate("entity-resolution", *([call] * 4)),
                finish(self.fact),
            ],
        ):
            self.k.step()
        trace = json.loads(self.query("SELECT trace FROM agent1_runs")[0][0])
        self.assertIn("预算", trace["rounds"][0]["error"])
        with patch("src.profiles.ask", return_value='{"facts":[]}') as model:
            self.k.profile_step()
            self.assertIn("约好去神社", model.call_args.args[0])

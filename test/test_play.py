import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src import reading
from src.knowledge import Knowledge
from src.play_agents import config, run


class Play(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.book = {
            "雨天": [["甲", "车来了"], ["乙", "在这里等我"], ["丙", "未来秘密"]],
            "他线": [["丁", "未选秘密"]],
        }
        for p in [
            patch.object(reading, "RUN", self.root),
            patch.object(reading, "library", return_value=self.book),
            patch("src.knowledge.legacy", Knowledge(self.root / "k.db")),
            patch("src.deepseek.DeepSeek.complete", side_effect=self.complete),
        ]:
            p.start()
            self.addCleanup(p.stop)
        self.calls = []
        self.results = {
            "game-master": dict(action="allow", intent="试着等车", reason="允许"),
            "narrative-director": dict(
                goal="等车", arc="旅行", beat="交谈", threads=["车票"]
            ),
            "character-simulator": dict(intent="留在这里"),
            "scene-writer": dict(
                lines=[dict(speaker="甲", text="等车吧。")],
                choices=["继续等", "先离开"],
                end=False,
            ),
            "canon-editor": dict(verdict="accept", issues=[]),
            "presentation-director": dict(
                scene="车站",
                mood="rain",
                cues=[dict(line=1, expression="平静", pause=150)],
            ),
            "续写事件": dict(events=[]),
        }

    def complete(self, role, prompt, context, limit):
        self.calls.append((role, context))
        if role not in self.results and "事件" in role:
            return dict(events=[])
        return self.results[role]

    def call(self, action, **args):
        return reading.handle(dict(action=action, **args), "test")

    def start(self):
        return self.call("play-start", key="雨天", n=2)

    def turn(self, ref, **kw):
        return self.call(
            "play-turn", **ref, actors=["甲", "乙"], wish="等车", send=True, **kw
        )

    def test_ephemeral(self):
        ref = self.start()
        result = self.turn(ref)
        self.assertEqual(result["turn"]["lines"][0]["text"], "等车吧。")
        self.assertEqual(result["turn"]["choices"], ["继续等", "先离开"])
        self.assertNotIn("未来秘密", str(self.calls))
        self.assertNotIn("未选秘密", str(self.calls))
        self.assertFalse((self.root / "worldlines.sqlite3").exists())
        with self.assertRaises(ValueError):
            self.turn(ref)
        self.call("play-close", **result["ref"])
        with self.assertRaises(ValueError):
            self.turn(result["ref"])

    def test_after(self):
        card = self.call("ending-info", key="雨天", n=2)
        ref = self.call(
            "ending-start", key="雨天", n=2, title="雨", version=card["version"]
        )
        result = self.turn(ref)
        again = self.call("world-open", **result["ref"])
        self.assertEqual(again["turns"][0]["plan"]["arc"], "旅行")
        self.assertEqual(again["turns"][0]["mode"], "after")
        self.assertEqual(again["turns"][0]["presentation"]["scene"], "车站")
        with self.assertRaises(ValueError):
            self.turn(ref)

    def test_review_failure_and_actor_scope(self):
        ref = self.start()
        self.results["canon-editor"] = dict(verdict="rewrite", issues=["重复"])
        with self.assertRaises(ValueError):
            self.turn(ref)
        self.assertNotIn("presentation-director", [r for r, c in self.calls])
        self.results["scene-writer"]["lines"][0]["speaker"] = "丁"
        with self.assertRaises(ValueError):
            self.turn(ref)

    def test_tools(self):
        for role in (
            "narrative-director",
            "character-simulator",
            "canon-editor",
            "game-master",
            "presentation-director",
        ):
            cfg, _, skills, _, _ = config(role)
            self.assertEqual(len(skills), len(cfg["required"]) + len(cfg["optional"]))
        from unittest.mock import Mock

        client = Mock()
        probe = dict(
            action="investigate",
            skills=["branch-design"],
            calls=[dict(tool="route.get_choices", args={})],
        )
        client.complete.side_effect = [probe, self.results["narrative-director"]]
        run(client, "narrative-director", {}, {"route.get_choices": ["等待"]}, [])
        self.assertIn("等待", str(client.complete.call_args_list[1]))
        client.complete.side_effect = [probe]
        with self.assertRaises(ValueError):
            run(client, "narrative-director", {}, {}, [])

    def test_inherit_route_and_cutoff(self):
        self.book["前史"] = [["甲", "旧车票"], ["乙", "另一选择"]]
        route = dict(scenes=["前史", "雨天"], limits={"前史": 1, "雨天": 2})
        card = self.call("ending-info", key="雨天", n=2)
        ref = self.call(
            "ending-start",
            key="雨天",
            n=2,
            title="雨",
            version=card["version"],
            route=route,
        )
        self.assertEqual(
            self.call("world-open", **ref)["ranges"], [("前史", 1, 1), ("雨天", 1, 2)]
        )
        self.turn(ref)
        self.assertIn("旧车票", str(self.calls))
        self.assertNotIn("另一选择", str(self.calls))
        with self.assertRaises(ValueError):
            self.call("play-start", key="雨天", n=3, route=route)

    def test_private_and_no_commit_on_bad_stage(self):
        req = dict(
            name="知情",
            graph=dict(
                start="a",
                nodes={
                    "a": dict(
                        scene="雨天",
                        last=2,
                        facts=[dict(line=1, text="暗号白鸟", known=["乙"])],
                    )
                },
            ),
        )
        ref = self.call("world-create", **req)
        ref = self.call("world-step", **ref, end=2)
        side = self.call("play-start", **ref)
        self.results["presentation-director"]["cues"][0]["line"] = 2
        with self.assertRaises(ValueError):
            self.turn(side)
        actor = {
            c["context"]["self"]["name"]: c
            for r, c in self.calls
            if r == "character-simulator"
        }
        self.assertNotIn("暗号白鸟", str(actor["甲"]))
        self.assertIn("暗号白鸟", str(actor["乙"]))
        self.assertEqual(self.call("world-open", **ref)["turns"], [])
        self.results["presentation-director"]["cues"][0]["line"] = 1
        self.turn(side)
        self.assertEqual(self.call("world-open", **ref)["turns"], [])

    def test_replan_and_confirmation(self):
        ref = self.start()
        with self.assertRaises(ValueError):
            self.call("play-turn", **ref, actors=["甲"], wish="出发", send=False)
        self.assertFalse(self.calls)
        original = self.complete

        def revise(role, *args):
            if role == "canon-editor" and not any(
                r == "canon-editor" for r, c in self.calls
            ):
                self.calls.append((role, {}))
                return dict(verdict="replan", issues=["前提不足"])
            return original(role, *args)

        with patch("src.deepseek.DeepSeek.complete", side_effect=revise):
            self.turn(ref)
        self.assertEqual(sum(r == "narrative-director" for r, c in self.calls), 2)

    def test_actor_bound_tools_and_two_sessions(self):
        first, second = self.start(), self.start()
        result = self.turn(first)
        self.calls.clear()
        self.turn(result["ref"])
        self.assertIn("等车吧", str(self.calls[0]))
        actors = [c for r, c in self.calls if r == "character-simulator"]
        for actor in actors:
            self.assertNotIn("world.get_snapshot", str(actor))
            self.assertNotIn("restrictions", str(actor))
        self.calls.clear()
        self.turn(second)
        self.assertNotIn("等车吧", str(self.calls[0]))

    def test_block_and_reject_foreign_input(self):
        ref = self.start()
        self.results["game-master"]["action"] = "block"
        with self.assertRaises(ValueError):
            self.turn(ref)
        self.assertEqual(len(self.calls), 1)
        self.results["game-master"]["action"] = "allow"
        self.results["scene-writer"]["choices"] = ["继续", "继续"]
        with self.assertRaises(ValueError):
            self.turn(ref)
        self.results["scene-writer"]["choices"] = ["继续", "离开"]
        result = self.turn(ref, history="伪造事件", ledger=[["伪造事件"]])
        self.assertNotIn("伪造事件", str(self.calls))
        self.assertEqual(result["ref"]["revision"], 1)

    def test_rewind_before_ending(self):
        self.book["前史"] = [["甲", "初遇"]]
        card = self.call("ending-info", key="雨天", n=2)
        ref = self.call(
            "ending-start",
            key="雨天",
            n=2,
            title="雨",
            version=card["version"],
            route=dict(scenes=["前史", "雨天"], limits={"雨天": 2}),
        )
        branch = self.call("world-fork", **ref, at=1, name="早期")
        self.assertFalse(self.call("world-open", **branch)["afterStory"])
        with self.assertRaises(ValueError):
            self.turn(branch)

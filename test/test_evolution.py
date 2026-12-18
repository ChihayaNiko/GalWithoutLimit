import json
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src import evolution as ev, profiles, reading
from src.continuation import DEMO
from src.knowledge import Knowledge


def change(kind, text="我交出钥匙", **kw):
    return dict(name="甲", kind=kind, quote=text, text=text, **kw)


def model(*rows):
    return patch.object(reading.DeepSeek, "complete", side_effect=rows)


class ReplayTests(TestCase):
    def test_growth_uses_independent_evidence(self):
        history = [
            [change("成长", "我决定" + action, topic="主动沟通")]
            for action in ("道歉", "道歉", "解释", "求助")
        ]
        early = ev.replay(history[:3])["states"]["甲"]
        self.assertEqual(early["traits"], {})
        self.assertEqual(early["pending"]["主动沟通"], [1, 3])
        later = ev.replay(history)["states"]["甲"]
        self.assertEqual(later["traits"]["主动沟通"]["support"], [1, 3, 4])
        self.assertIn("长期变化", ev.recall(later, ""))
        self.assertNotIn("主动沟通", later["pending"])

    def test_fade_recall_and_promises(self):
        history = [
            [
                change("经历"),
                change("重要经历", "守夜"),
                change("情绪", "生气"),
                change("约定", "周六还书", topic="还书"),
                change("约定", "周日还书", topic="还书"),
            ]
        ] + [[]] * 12
        state = ev.replay(history)["states"]["甲"]
        self.assertFalse(state["emotion"])
        self.assertNotIn("钥匙", ev.recall(state, ""))
        self.assertIn("守夜", ev.recall(state, ""))
        self.assertEqual(len(state["promises"]), 2)
        recalled = ev.replay(history, "拿钥匙")["states"]["甲"]
        self.assertIn("钥匙", ev.recall(recalled, "拿钥匙"))
        later = ev.replay(history + [[change("履约", "已还书", topic="还书")]])[
            "states"
        ]["甲"]
        self.assertEqual(len(later["promises"]), 1)
        self.assertIn("周日", ev.recall(later, ""))

    def test_disclosure_is_local_and_reversible(self):
        dossier = {"认知边界": {"未知信息": [dict(text="钥匙在花盆", refs=[2])]}}
        learned = change("获悉", "甲终于得知钥匙在花盆")
        for ledger, visible in (
            ([[learned]], True),
            ([], False),
            ([[dict(learned, quote="乙得知钥匙在花盆")]], False),
        ):
            gate = profiles.Visibility(dossier, "甲")
            state = ev.replay(ledger)["states"].get("甲", {})
            ev.unlock(gate, "甲", state.get("memory", []))
            self.assertEqual(gate.safe("钥匙在花盆"), visible)

    def test_direction_bounds_and_fork(self):
        plus = change("信任", target="乙", delta=10)
        left = [[plus]] * 12
        right = left[:1] + [[dict(plus, delta=-4)]]
        state = ev.replay(left)
        self.assertEqual(state["states"]["甲"]["relations"], {"乙": {"信任": 100}})
        self.assertNotIn("乙", state["states"])
        self.assertEqual(
            ev.replay(right)["tracks"][0]["points"], [[0, 0], [1, 10], [2, 6]]
        )
        for bad in [
            [plus, plus],
            [dict(plus, delta=True)],
            [dict(plus, target="甲")],
            [dict(plus, delta=-11)],
        ]:
            with self.assertRaises(ValueError):
                ev.replay([bad])


class AgentTests(TestCase):
    def setUp(self):
        self.req = dict(
            key=DEMO, n=8, who="小满", actors=["小满", "阿澈"], wish="一起找船"
        )
        self.enterContext(patch.object(reading, "library", return_value={}))

    def test_personal_decisions(self):
        row = dict(stance="拒绝", action="先检查船票")
        events = [[dict(change("获悉", "未公开的船号"), name="小满")]]
        with model(row, row) as spy:
            plans = reading.handle(
                dict(self.req, action="decide", ledger=events), "fake"
            )["plans"]
            self.assertIn("拒绝", plans)
            self.assertIn("未公开的船号", str(spy.call_args_list[0].args[2]))
            self.assertNotIn("未公开的船号", str(spy.call_args_list[1].args[2]))
            self.assertNotIn("如果它再响一次", str(spy.call_args_list[1].args[2]))
        with self.assertRaises(ValueError):
            reading.handle(
                dict(self.req, action="decide", actors=["小满", "未出现"]), "fake"
            )

    def test_repair_and_separate_extraction(self):
        fixed = "小满检查船票。"
        row = dict(change("经历", "检查船票"), name="小满")
        with model(
            dict(issues=["突然知道答案"]),
            dict(paragraphs=[fixed]),
            dict(issues=[]),
            dict(events=[row]),
        ) as spy:
            result = reading.handle(
                dict(
                    self.req,
                    action="review",
                    plans="暂不执行的私有计划",
                    paragraphs=["小满知道了答案。"],
                ),
                "fake",
            )
            self.assertEqual(result["events"][0]["ref"], 1)
            self.assertEqual(result["paragraphs"], [fixed])
            self.assertNotIn("暂不执行", str(spy.call_args.args[2]))
            self.assertNotIn("报时的人", str(spy.call_args.args[2]))
            self.assertTrue(result["corrections"])
            self.assertEqual(
                [c.args[0] for c in spy.call_args_list],
                ["剧情审查", "剧情修正", "剧情审查", "续写事件提取"],
            )

    def test_confirmed_promise_and_quote_repair(self):
        paragraphs = ["小满说：“明早一起去码头吧。”", "阿澈说：“一言为定。”"]
        rows = [
            dict(
                name="小满",
                kind="约定",
                text="明早一起去码头",
                quote=paragraphs[0].replace("“", chr(34)).replace("”", chr(34)),
            ),
            dict(name="阿澈", kind="经历", text="编造的事情", quote="虚构引文"),
        ]
        with model(dict(events=rows)):
            result = ev.extract_events(
                paragraphs, ["小满", "阿澈"], {}, reading.DeepSeek("fake")
            )
            self.assertEqual([e["name"] for e in result], ["小满", "阿澈"])
            self.assertEqual(result[1]["quote"], paragraphs[0])
            self.assertEqual(result[1]["confirmationRef"], 2)

    def test_unresolved_conflict_and_bad_evidence(self):
        req = dict(self.req, action="review", paragraphs=["检查船票。"])
        with model(
            dict(issues=["不一致"]),
            dict(paragraphs=["仍然有问题"]),
            dict(issues=["还有问题"]),
        ):
            result = reading.handle(req, "fake")
            self.assertTrue(result["issues"])
            self.assertEqual(result["events"], [])
        invented = dict(events=[dict(change("获悉", "未发生的事"), name="小满")])
        with model(dict(issues=[]), invented, invented), self.assertRaises(ValueError):
            reading.handle(req, "fake")

    def test_cloud_request_keeps_local_material_private(self):
        req = dict(
            action="write",
            send=True,
            brief="内向",
            plans="先检查船票",
            wish="继续",
            history="昨日",
            ledger=[["隐私"]],
        )
        with patch(
            "src.continuation.DeepSeek.complete",
            return_value=dict(paragraphs=["船票还在。"]),
        ) as api:
            reading.handle(req, "test")
            self.assertEqual(
                set(api.call_args.args[2]), {"brief", "plans", "wish", "history"}
            )

    def test_motivation_requires_evidence(self):
        item = dict(name="甲", field="深层恐惧", text="害怕被抛下", refs=[1, 2])
        with patch(
            "src.profiles.ask",
            return_value=json.dumps(dict(facts=[item, dict(item, refs=[1])])),
        ):
            facts = profiles.analyze(
                [("甲", "别走。"), ("甲", "我不想一个人。")], 1, 1, 2, []
            )
        self.assertEqual(len(facts), 1)
        self.assertIn("推断", facts[0]["text"])

    def test_migration_preserves_evidence_and_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            k = Knowledge(Path(tmp) / "k.db")
            book = {"a": [["甲", "明天见。"]]}
            k.sync(book)
            k.step(lambda *_: [])
            old = dict(
                name="甲", field="行为习惯", text="保留旧记录", refs=[1], target=""
            )
            k.profile_step(lambda *_: [old])
            db = k.connect()
            db.execute("ALTER TABLE portraits DROP COLUMN revision")
            db.commit()
            db.close()
            k.sync(book)
            self.assertEqual(k.status()["profiled"], 0)
            k.profile_step(lambda *_: (_ for _ in ()).throw(ValueError()))
            self.assertTrue(k.profile("a", 1, "甲")["核心人格"]["行为习惯"])
            k.toggle(True)
            k.profile_step(lambda *_: [dict(old, field="表面目标", text="会面")])
            self.assertEqual(k.status()["profiled"], 1)
            self.assertTrue(k.profile("a", 1, "甲")["心理动机"]["表面目标"])
            self.assertFalse(k.profile_step())

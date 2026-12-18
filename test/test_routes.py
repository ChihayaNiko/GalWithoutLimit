import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from src import profiles, reading
from src.identity import Perspective
from src.knowledge import Knowledge


def fact(name, field, text, refs, target="", **kw):
    return dict(name=name, field=field, text=text, refs=refs, target=target, **kw)


class RouteTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.k = Knowledge(Path(tmp.name) / "knowledge.db")
        self.book = {
            "序": [["小夏", "我去还书。"], ["学长", "好。"], ["小夏", "明天去看展。"]],
            "左": [
                ["林夏", "我会准备好。"],
                ["阿明", "左线秘密藏在屋顶"],
                ["旁白", "旁白暗示幕后真相。"],
            ],
            "右": [["林夏", "只在右线。"]],
            "尾": [["林夏", "我已知道钥匙在花盆。"], ["未来人物", "未来台词"]],
        }
        self.route = dict(
            scenes=["序", "左", "尾"], aliases={"小夏": "林夏", "学长": "阿明"}
        )
        self.k.sync(self.book)
        observations = [
            [
                fact("小夏", "重要约定", "还书", [1, 2], "学长"),
                fact("小夏", "重要约定", "看展", [2, 3], "学长"),
                fact("小夏", "性格特征", "守信", [1, 3]),
            ],
            [
                fact("林夏", "性格特征", "守信。", [1, 2]),
                fact("林夏", "不应该知道的秘密", "钥匙在花盆", [2], topic="钥匙位置"),
                fact("林夏", "已知信息", "被错误标为已知", [1, 2], topic="钥匙位置"),
                fact("林夏", "共同经历", "旁白的秘密", [3]),
                fact("阿明", "已知信息", "左线秘密藏在屋顶", [2]),
            ],
            [fact("林夏", "兴趣爱好", "只在右线", [1])],
            [fact("林夏", "已知信息", "钥匙在花盆", [1], topic="钥匙位置")],
        ]
        for rows in observations:
            self.k.step(
                lambda *_: [
                    dict(kind="事件", summary="绝密剧情笔记", people=[], refs=[1])
                ]
            )
            self.k.profile_step(lambda *_: rows)
        self.enterContext(patch.object(reading, "library", return_value=self.book))
        self.enterContext(patch("src.knowledge.legacy", self.k))

    def request(self, **kwargs):
        return reading.handle(
            dict(
                dict(route=self.route, key="左", n=3, who="林夏", action="profile"),
                **kwargs,
            ),
            "fake",
        )

    def test_aliases_prefix_and_rewind(self):
        self.assertEqual(self.request(key="序", n=1, action="read")["cast"], ["小夏"])
        self.assertEqual(self.request(action="read")["cast"], ["阿明", "林夏"])
        result = self.request(who="小夏")
        self.assertNotIn("钥匙在花盆", result["visible"])
        self.assertIn("重要约定 阿明：还书", result["visible"])
        self.assertEqual(result["traits"][0]["scenes"], ["序", "左"])
        promises = result["profile"]["个人记忆"]["重要约定"]
        self.assertEqual([r["target"] for r in promises], ["阿明", "阿明"])
        self.assertEqual(promises[0]["evidence"][0][0], "小夏")
        self.assertNotIn("右线", str(result))
        self.assertNotIn("未来台词", str(result))
        self.assertFalse(self.request(route=None)["profile"]["个人记忆"]["重要约定"])
        limited = self.request(route=dict(self.route, limits={"序": 2}))
        self.assertFalse(limited["profile"]["个人记忆"]["重要约定"])
        self.assertNotIn(
            "左线",
            str(
                self.request(key="右", n=1, route=dict(self.route, scenes=["序", "右"]))
            ),
        )

    def test_character_view_and_later_disclosure(self):
        with (
            patch.object(
                reading.DeepSeek, "complete", return_value=dict(brief="整理完毕")
            ) as model,
            patch("src.story_index.index.search", side_effect=AssertionError),
        ):
            result = self.request(action="analyze")
            prompt = str(model.call_args.args[2])
            for term in (
                "左线秘密",
                "旁白",
                "绝密剧情笔记",
                "被错误标为已知",
                "钥匙在花盆",
                "未来台词",
                "只在右线",
            ):
                self.assertNotIn(term, prompt + str(result))
            for term in ("重要约定 阿明：还书", "重要约定 阿明：看展"):
                self.assertIn(term, prompt)
            self.request(action="analyze", who="阿明")
            self.assertIn("左线秘密", str(model.call_args.args[2]))
            self.request(action="analyze", key="尾", n=2)
            self.assertIn("钥匙在花盆", str(model.call_args.args[2]))
            self.assertNotIn("被错误标为已知", str(model.call_args.args[2]))
            self.request(action="analyze")
            self.assertNotIn("钥匙在花盆", str(model.call_args.args[2]))

    def test_reject_unsafe_output(self):
        with (
            patch.object(
                reading.DeepSeek, "complete", return_value=dict(brief="钥匙，在花盆！")
            ),
            self.assertRaises(ValueError),
        ):
            self.request(action="analyze")

    def test_invalid_route_and_normalization(self):
        for route in (
            dict(scenes=["左", "左"]),
            dict(scenes=["尾"]),
            dict(scenes=["左", "无"]),
            dict(aliases={"夏": "林", "林": "夏"}),
            dict(aliases={"旁白": "林夏"}),
            dict(scenes=["左"], limits={"左": True}),
        ):
            with self.assertRaises(ValueError):
                self.request(route=route)
        view = Perspective({"a": [["Ａ", "一"], ["A", "二"], ["？？？", "三"]]}, "a", 3)
        self.assertEqual(len(view.cast), 1)

    def test_long_memory_budget(self):
        rows = [
            dict(target=str(i), text="记录" + str(i) + "长" * 78, refs=[1])
            for i in range(30)
        ]
        rows[0]["text"] = "周末归还借书证"
        profile = {"个人记忆": {"重要约定": rows}}
        full = profiles.for_writer(profile)
        self.assertEqual(len(full.splitlines()), 30)
        selected = profiles.for_writer(profile, query="借书证", budget=30)
        self.assertEqual(selected, "重要约定 0：周末归还借书证")

    def test_confirmed_promise_is_shared_but_invitation_is_not(self):
        promise = fact("乙", "重要约定", "周日看展", [1, 2], "甲")
        for response, count in [("说定了！", 2), ("不行。", 1), ("说定了吗？", 1)]:
            rows = profiles.confirmed_promises(
                [promise], [("乙", "约好周日看展吧"), ("甲", response)], 1
            )
            self.assertEqual(len(rows), count)
            if count == 2:
                self.assertEqual((rows[1]["name"], rows[1]["target"]), ("甲", "乙"))
                self.assertEqual(
                    profiles.confirmed_promises(
                        rows, [("乙", "约好周日看展吧"), ("甲", response)], 1
                    ),
                    rows,
                )

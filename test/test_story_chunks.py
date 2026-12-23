from unittest import TestCase
from types import SimpleNamespace
from src.story_chunks import segment
from src.rag import RagEngine


class StoryChunks(TestCase):
    def test_scope_and_links(self):
        book = {
            "s": [["甲", "秘密"]]
            + [["乙", str(i)] for i in range(12)]
            + [["丙", "未来"]]
        }
        rows = [
            dict(kind="约定", scene="s", line=6, lines=[2, 6], text="明天见", id="a"),
            dict(kind="事件", scene="s", line=6, lines=[1, 6], text="秘密", id="b"),
        ]
        w = SimpleNamespace(book=book, ranges=[("s", 2, 7), ("s", 9, 13)])
        result = RagEngine(None).segment(w, rows)
        self.assertEqual({x.level for x in result}, set(range(5)))
        ids = {x.id for x in result}
        self.assertEqual(len(ids), len(result))
        for x in result:
            self.assertTrue(x.last <= 7 or x.first >= 9)
            self.assertNotIn("秘密", x.text)
            self.assertNotIn("未来", x.text)
            if x.parent:
                self.assertIn(x.parent, ids)
        self.assertEqual([x.refs for x in result if x.level == 4], [(2, 6)])
        self.assertEqual(result, RagEngine(None).segment(w, rows))

    def test_dialogue_and_scene_transition(self):
        lines = [["甲", "明天去哪？"], ["乙", "嗯……"]] * 4 + [
            ["甲", "旧校舍。"],
            ["旁白", "三天后，车站。"],
            ["乙", "到了。"],
        ]
        parts = segment({"s": lines}, [("s", 1, len(lines))])
        self.assertEqual(
            [(x.first, x.last) for x in parts if x.level == 2], [(1, 9), (10, 11)]
        )
        self.assertEqual(len([x for x in parts if x.level == 3]), 2)
        self.assertTrue(all(x.last - x.first < 7 for x in parts if x.level == 1))

    def test_semantic_cut_and_fallback(self):
        lines = [["甲", "春日校园一起读书。"]] * 10 + [
            ["乙", "火车已经驶入车站。"]
        ] * 10

        def encode(texts):
            return [(1.0, 0.0) if "春日" in t else (0.0, 1.0) for t in texts]

        def blocks(fn):
            return [
                (x.first, x.last)
                for x in segment({"s": lines}, [("s", 1, 20)], encoder=fn)
                if x.level == 2
            ]

        self.assertEqual(blocks(encode), [(1, 10), (11, 20)])
        self.assertEqual(blocks(lambda _: 1 / 0), blocks(None))

    def test_long_line_and_japanese(self):
        lines = [["甲", "あ" * 1000], ["旁白", "翌朝、駅前。"], ["乙", "おはよう。"]]

        def no_embed(_):
            self.fail("Japanese should use structural segmentation")

        parts = segment({"s": lines}, [("s", 1, 3)], encoder=no_embed, budget=80)
        chunks = [x for x in parts if x.level == 2]
        self.assertTrue(all(len(x.text) <= 80 for x in chunks))
        self.assertEqual(
            "".join(x.text for x in chunks if x.first == 1), "甲：" + "あ" * 1000
        )
        self.assertEqual(len({x.id for x in parts}), len(parts))

    def test_window_text_and_guard(self):
        book = {
            "s": [
                ["甲", "开始"],
                ["乙", "继续"],
                ["旁白", "翌日、雨。"],
                ["乙", "秘密"],
            ]
        }
        windows = [x for x in segment(book, [("s", 1, 3)]) if x.level == 1]
        self.assertEqual(
            windows[0].materialize(book, [("s", 1, 3)]), "甲：开始\n乙：继续"
        )
        with self.assertRaises(ValueError):
            windows[0].materialize(book, [("s", 1, 1)])

    def test_japanese_semantic_analysis_and_hard_limit(self):
        lines = [["乙", "コンビニへ行こう。"]] * 23 + [
            ["甲", "本当？"],
            ["乙", "はい。"],
        ]

        seen = []

        def encode(texts):
            seen.extend(texts)
            return [(1.0, 0.0)] * len(texts)

        blocks = segment({"s": lines}, [("s", 1, 25)], encoder=encode)
        self.assertIn("コンビニへ行こう。", seen)
        self.assertEqual(
            [(x.first, x.last) for x in blocks if x.level == 2], [(1, 23), (24, 25)]
        )

    def test_partial_route_never_encoded_and_short_replies_do_not_split(self):
        lines = (
            [["甲", "未读秘密"]]
            + [["乙", "一起去图书馆看书。"], ["甲", "嗯……"]] * 10
            + [["丙", "未来秘密"]]
        )
        encoded = []

        def encode(texts):
            encoded.extend(texts)
            return [(1.0, 0.0)] * len(texts)

        chunks = segment({"s": lines}, [("s", 2, 21)], encoder=encode)
        self.assertEqual(len(encoded), 10)
        self.assertNotIn("秘密", str(encoded))
        self.assertNotIn("嗯", str(encoded))
        self.assertEqual([(c.first, c.last) for c in chunks if c.level == 2], [(2, 21)])

    def test_real_tokenizer_budget(self):
        from test.rag_support import HAS_E5

        if not HAS_E5:
            self.skipTest("optional local E5")
        from src.story_index import shared_encoder

        encoder = shared_encoder()
        world = SimpleNamespace(
            book={"s": [["甲", "あ" * 900], ["乙", "书" * 670]]}, ranges=[("s", 1, 2)]
        )
        chunks = RagEngine(SimpleNamespace(ready=True, encoder=encoder)).segment(world)
        blocks = [c for c in chunks if c.level == 2]
        self.assertTrue(
            all(
                len(c.text) <= 320 and len(encoder.tokenizer.encode(c.text).ids) <= 320
                for c in blocks
            )
        )
        self.assertEqual(
            "".join(c.text for c in blocks), "甲：" + "あ" * 900 + "乙：" + "书" * 670
        )

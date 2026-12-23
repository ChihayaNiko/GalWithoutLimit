from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import patch

from src.identity import Perspective
from src.ranking import bm25, terms
from src.story_text import Lexicon
from src.rag import RagEngine


class StoryText(TestCase):
    def test_no_packages_still_matches_kana_and_mixed_width(self):
        with (
            patch("src.story_text.japanese", return_value=None),
            patch("src.story_text.chinese", return_value=None),
        ):
            self.assertIn("ありがとう", set(terms("ありがとう")))
            self.assertGreater(next(bm25("コンビニ", ["駅前のｺﾝﾋﾞﾆへ"])), 0)
            self.assertGreater(next(bm25("ＺＫ７３９", ["ZK739"])), 0)

    @skipUnless(find_spec("jieba"), "optional Jieba")
    def test_chinese(self):
        self.assertIn("图书馆", set(terms("我在图书馆等你。")))

    @skipUnless(
        find_spec("sudachipy") and find_spec("sudachidict_small"), "optional Sudachi"
    )
    def test_lemma_on_both_sides(self):
        words = set(terms("コンビニでアイスを買った。"))
        self.assertTrue({"コンビニ", "アイス", "買う", "買っ"} <= words)
        self.assertIn("ない", set(terms("会えない")))
        self.assertIn("待ち合わせる", set(terms("待ち合わせた")))
        self.assertIn("待つ", set(terms("待ち合わせた")))
        self.assertGreater(next(bm25("買う", ["買った"])), 0)

    def test_visible_alias_and_vocabulary(self):
        book = {
            "s": [["小澪", "去「月影祭」"], ["水原澪", "走吧"], ["未见", "「秘密祭」"]]
        }
        route = {"aliases": {"小澪": "水原澪"}}
        early = Perspective(book, "s", 1, route)
        later = Perspective(book, "s", 2, route)
        a = Lexicon.visible(book, early.ranges, early)
        b = Lexicon.visible(book, later.ranges, later)
        self.assertIn("月影祭", a.words)
        self.assertNotIn("秘密祭", b.words)
        self.assertNotIn("水原澪", a.words)
        self.assertNotIn("水原澪", a.expand("小澪"))
        self.assertIn("水原澪", b.expand("小澪"))
        self.assertFalse(
            Lexicon.visible({"s": [["甲", "好"]]}, [("s", 1, 1)]).words
            & {"月影祭", "小澪"}
        )
        visible = RagEngine(None).search(
            book, later.ranges, [], "水原澪", world=type("W", (), {"view": later})()
        )
        self.assertNotIn("秘密祭", str(visible))

    def test_unquoted_terms_and_visible_evidence(self):
        book = {"s": [["甲", "明天去旧校舍，参加月影祭。"], ["乙", "好啊。"]]}
        rows = [
            dict(kind="事件", scene="s", line=1, text="带上「银色发夹」"),
            dict(kind="约定", scene="s", line=2, text="去「秘密基地」", lines=[1, 2]),
            dict(
                kind="档案", origin="agent2", scene="s", line=1, text="常去「星见天台」"
            ),
        ]
        words = Lexicon.visible(book, [("s", 1, 1)], rows=rows).words
        self.assertTrue({"旧校舍", "月影祭", "银色发夹", "星见天台"} <= words)
        self.assertNotIn("秘密基地", words)

    def test_alias_retrieves_different_spelling(self):
        book = {"s": [["小澪", "车票"], ["水原澪", "天气"]]}
        view = Perspective(book, "s", 2, {"aliases": {"小澪": "水原澪"}})
        lexicon = Lexicon.visible(book, view.ranges, view)
        self.assertGreater(next(bm25("水原澪", ["小澪：车票"], lexicon)), 0)

    @skipUnless(
        find_spec("sudachipy") and find_spec("sudachidict_small"), "optional Sudachi"
    )
    def test_japanese_search_uses_lemma_before_recent_fallback(self):
        book = {"s": [["甲", "昨日アイスを買った。"]] + [["乙", "雨だ。"]] * 11}
        hit = RagEngine(None).search(book, [("s", 1, 12)], [], "買う", 1)
        self.assertEqual(hit[0]["first"], 1)

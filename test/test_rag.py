import struct
from unittest import TestCase
from unittest.mock import patch

from src.story_index import StoryIndex, search_path
from test import test_play


def load_distance(db):
    db.create_function("vec_distance_cosine", 2, lambda a, b: 0 if a == b else 1)


def encode(texts):
    return [
        struct.pack("<ff", 1, 0)
        if "医生" in t or "治疗" in t
        else struct.pack("<ff", 0, 1)
        for t in texts
    ]


class Retrieval(TestCase):
    def setUp(self):
        f = self.f = test_play.Play("test_after")
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.book["雨天"] = (
            [["甲", "医生包扎伤口"], ["乙", "点头"]]
            + [["甲", "下雨"]] * 10
            + [["丙", "未来秘密"]]
        )
        self.index = StoryIndex(f.root / "index.db")
        for target, value in [
            ("src.story_index.index", self.index),
            ("src.story_index.load_vec", load_distance),
            ("src.worldlines.load_vec", load_distance),
        ]:
            p = patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.index.build(f.book, encode)

    def test_both_modes_use_semantic_context(self):
        f = self.f
        card = f.call("ending-info", key="雨天", n=12)
        for ref in [
            f.call("play-start", key="雨天", n=12),
            f.call(
                "ending-start", key="雨天", n=12, title="雨", version=card["version"]
            ),
        ]:
            f.calls.clear()
            result = f.call(
                "play-turn", **ref, actors=["甲", "乙"], wish="治疗", send=True
            )
            contexts = {
                role: task["context"] for role, task in f.calls if "context" in task
            }
            for role in (
                "game-master",
                "narrative-director",
                "scene-writer",
                "canon-editor",
            ):
                self.assertIn("医生", str(contexts[role]["related"]))
            self.assertNotIn("related", contexts["character-simulator"])
            self.assertNotIn("未来秘密", str(f.calls))
            self.assertNotIn("未选秘密", str(f.calls))
            report = result["turn"]["trace"][0]["retrieval"]
            self.assertEqual(report["mode"], "hybrid")
            self.assertNotIn("医生", str(report))

    def test_unavailable_encoder_and_unbuilt_index(self):
        for ready in (False, True):
            self.index.ready = ready
            self.index.encoder = None
            result = self.f.call(
                "play-turn", **self.f.start(), actors=["甲"], wish="包扎", send=True
            )
            self.assertEqual(result["turn"]["trace"][0]["retrieval"]["mode"], "lexical")
            evidence = self.f.call("search", key="雨天", n=2, query="包扎")["evidence"]
            self.assertIn("医生", str(evidence))
            self.assertNotIn("下雨", str(evidence))

    def test_stale_vectors_and_partial_route(self):
        self.f.book["雨天"][0][1] = "新内容"
        evidence = search_path(self.index, self.f.book, [("雨天", 1, 7)], [], "治疗", 1)
        # Edited away the only related line. The tail is not evidence.
        self.assertEqual(evidence, [])

    def test_only_encode_visible_part_of_incomplete_chunk(self):
        seen = []

        def record(texts):
            seen.extend(texts)
            return encode(texts)

        self.index.encoder = record
        self.f.call(
            "play-turn", **self.f.start(), actors=["甲"], wish="治疗", send=True
        )
        self.assertIn("医生", str(self.f.calls[0][1]["context"]["related"]))
        self.assertNotIn("下雨", str(seen))
        self.assertNotIn("秘密", str(seen))

    def test_temporary_turn_does_not_shift_saved_vectors(self):
        from src.worldlines import World

        f = self.f
        card = f.call("ending-info", key="雨天", n=2)
        ref = f.call(
            "ending-start", key="雨天", n=2, title="雨", version=card["version"]
        )
        f.results["scene-writer"]["lines"][0]["text"] = "医生来了。"
        saved = f.turn(ref)["ref"]
        world = World(
            f.root / "worldlines.sqlite3", f.book, dict(action="world-open", **saved)
        )
        world.temporary = True
        world.turns.append(dict(paragraphs=["雨停了。"]))
        self.assertEqual(world.similarities(self.index, "治疗"), {(1, 1): 1})

    def test_long_excerpt_keeps_matching_line(self):
        self.index.ready = False
        self.f.book["雨天"][0][1] = "雨" * 500
        self.f.book["雨天"][1][1] = "保存好船票"
        self.f.call(
            "play-turn", **self.f.start(), actors=["甲"], wish="船票", send=True
        )
        hit = self.f.calls[0][1]["context"]["related"][0]
        self.assertIn("船票", hit["text"])
        self.assertLessEqual(len(hit["text"]), 360)

    def test_dialogue_windows_reach_both_modes_without_other_routes(self):
        f = self.f
        f.book["雨天"] = [["甲", "前文"]] * 5 + [
            ["乙", "放学去哪里？"],
            ["甲", "旧校舍天台。"],
            ["乙", "说好了。"],
            ["旁白", "三天后，车站。"],
            ["丙", "未来秘密"],
        ]
        self.index.build(f.book, encode)
        card = f.call("ending-info", key="雨天", n=9)
        for ref in [
            f.call("play-start", key="雨天", n=9),
            f.call(
                "ending-start", key="雨天", n=9, title="雨", version=card["version"]
            ),
        ]:
            f.calls.clear()
            result = f.call(
                "play-turn", **ref, actors=["甲", "乙"], wish="天台", send=True
            )
            related = f.calls[0][1]["context"]["related"]
            passage = next(r for r in related if "天台" in r["text"])
            self.assertIn("放学去哪里", passage["text"])
            self.assertIn("说好了", passage["text"])
            self.assertNotIn("车站", passage["text"])
            self.assertNotIn("秘密", str(f.calls))
            self.assertEqual(sum("天台" in r["text"] for r in related), 1)
            self.assertIn(result["turn"]["trace"][0]["retrieval"]["levels"][0], (1, 2))

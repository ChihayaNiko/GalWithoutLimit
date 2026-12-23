import json
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from src import reading
from test import test_play


class Packages(TestCase):
    def setUp(self):
        self.player = test_play.Play("test_after")
        self.player.setUp()
        self.addCleanup(self.player.doCleanups)
        self.call = self.player.call
        self.turn = self.player.turn

    def after(self):
        c = self.call("ending-info", key="雨天", n=2)
        return self.call(
            "ending-start", key="雨天", n=2, title="雨", version=c["version"]
        )

    def export(self, ref, kind="save", cursor=0):
        return self.call("gwl-export", **ref, kind=kind, title="约定", cursor=cursor)[
            "content"
        ]

    def read(self, content, action="gwl-import"):
        return reading.handle(dict(action=action, content=content))

    def test_index_only_persistent_import(self):
        from src.story_index import StoryIndex
        from unittest.mock import Mock
        from contextlib import closing
        from src import storage
        from threading import Event

        content = self.export(self.turn(self.after())["ref"])
        with TemporaryDirectory() as tmp, patch.object(reading, "RUN", Path(tmp)):
            path = Path(tmp) / storage.DB
            index = StoryIndex(Path(tmp) / "vectors.sqlite3", path)
            index.encoder = Mock(side_effect=lambda texts: [bytes(1536)] * len(texts))
            finished = Event()
            repair = index.repair_history
            def track():
                repair()
                finished.set()
            with patch("src.story_index.index", index), patch.object(index, "repair_history", track):
                self.read(content)
                index.encoder.assert_not_called()
                index.ready = True
                self.read(content, "gwl-preview")
                self.assertFalse(index.repairing)
                self.read(content)
                self.assertTrue(finished.wait(5))
                self.assertFalse(index.state["history_pending"])
                with closing(storage.connect(path)) as db:
                    self.assertGreater(db.execute("SELECT count(*) FROM vectors").fetchone()[0], 0)
                self.assertFalse(index.path.exists())

    def test_after_other_device(self):
        a = self.turn(self.after())["ref"]
        b = self.turn(a)["ref"]
        content = self.export(b, cursor=1)
        for secret in ["车来了", "未来秘密", "他线", "trace", b["world"], "在这里等我"]:
            self.assertNotIn(secret, content)
        with TemporaryDirectory() as tmp, patch.object(reading, "RUN", Path(tmp)):
            self.assertTrue(self.read(content, "gwl-preview")["compatible"])
            self.assertFalse((Path(tmp) / "worldlines.sqlite3").exists())
            x = self.read(content)
            self.assertEqual(x["cursor"], 1)
            self.assertNotEqual(x["ref"]["world"], b["world"])
            self.assertEqual(self.turn(x["ref"])["ref"]["revision"], 4)
            self.assertNotEqual(x["ref"], self.read(content)["ref"])

    def test_side(self):
        a = self.turn(self.player.start())["ref"]
        content = self.export(a)
        self.call("play-close", **a)
        x = self.read(content)
        self.assertEqual(self.turn(x["ref"])["ref"]["revision"], 2)
        self.assertFalse((self.player.root / "worldlines.sqlite3").exists())

    def test_share(self):
        a = self.turn(self.after())["ref"]
        s = self.turn(self.call("play-start", **a))["ref"]
        content = self.export(s, "story")
        for field in [
            "wish",
            "events",
            "trace",
            "车来了",
            "未来秘密",
            "plan",
            "在这里等我",
        ]:
            self.assertNotIn(field, content)
        self.assertEqual(len(json.loads(content)["turns"]), 1)
        self.player.book.clear()
        x = self.read(content, "gwl-preview")
        self.assertFalse(x["compatible"])
        self.assertEqual(x["turns"][0]["lines"][0]["text"], "等车吧。")
        with self.assertRaises(ValueError):
            self.read(content)

    def test_bad_files(self):
        ref = self.turn(self.after())["ref"]
        content = self.export(ref)

        def bad(**kw):
            return json.dumps(dict(json.loads(content), **kw))

        for val in [
            "not json",
            bad(version=True),
            bad(cursor=-1),
            bad(assets=[]),
            bad(version=2),
            bad(turns=[]),
            content.replace("等车吧。", "data:image/png;base64,abc"),
        ]:
            with self.subTest(val=val[:30]), self.assertRaises(ValueError):
                self.read(val)
        self.player.book["雨天"][0][1] = "变动"
        with self.assertRaises(ValueError):
            self.read(content)
        self.assertEqual(len(self.call("world-list")["worlds"]), 1)

    def test_private_memory_and_history(self):
        self.player.results["续写事件提取"] = dict(
            events=[dict(name="甲", kind="经历", text="等车", quote="等车吧。")]
        )
        ref = self.turn(self.after())["ref"]
        s = self.turn(self.call("play-start", **ref))["ref"]
        content = self.export(s)
        raw = json.loads(content)
        self.assertEqual(len(raw["source"]["history"]), 1)
        x = self.read(content)
        self.assertEqual(x["turns"][0]["events"][0]["text"], "等车")
        self.assertEqual(x["turns"][0]["plans"], "甲：留在这里\n乙：留在这里")
        self.assertEqual(len(json.loads(self.export(x["ref"], "story"))["turns"]), 1)
        raw["turns"][0]["events"][0]["quote"] = "没说过的话"
        with self.assertRaises(ValueError):
            self.read(json.dumps(raw))

    def test_preview_metadata_and_stale_export(self):
        ref = self.turn(self.player.start())["ref"]
        content = self.call(
            "gwl-export", **ref, kind="story", title="雨", summary="在车站", cursor=0
        )["content"]
        self.assertEqual(self.read(content, "gwl-preview")["summary"], "在车站")
        self.turn(ref)
        with self.assertRaises(ValueError):
            self.export(ref)
        with self.assertRaises(ValueError):
            self.read(
                content.replace('"version":1', '"version":1,"version":1'), "gwl-preview"
            )

    def test_confirmed_promise(self):
        self.player.results["scene-writer"]["lines"] = [
            dict(speaker="甲", text="一起等车吧。"),
            dict(speaker="乙", text="一言为定。"),
        ]
        self.player.results["presentation-director"]["cues"].append(
            dict(line=2, expression="微笑", pause=120)
        )
        self.player.results["续写事件提取"] = dict(
            events=[
                dict(
                    name="甲",
                    kind="约定",
                    text="一起等车",
                    topic="等车",
                    quote="一起等车吧。",
                )
            ]
        )
        ref = self.turn(self.after())["ref"]
        x = self.read(self.export(ref))
        self.assertEqual(len(x["turns"][0]["events"]), 2)

    def test_rescue(self):
        ref = self.turn(self.after())["ref"]
        old = self.export(ref)
        db = self.player.root / "worldlines.sqlite3"
        before = db.read_bytes()
        calls = len(self.player.calls)
        original = self.player.book.pop("雨天")
        for changed in (False, True):
            if changed:
                self.player.book["雨天"] = [["甲", "变化"], original[1]]
            result = self.call("gwl-rescue", **ref)
            self.assertFalse(result["compatible"])
            self.assertNotIn("ref", result)
            self.assertEqual(result["turns"][0]["lines"][0]["text"], "等车吧。")
            rescued = self.export(ref)
            self.assertEqual(json.loads(rescued), json.loads(old))
            self.assertFalse(self.read(rescued, "gwl-preview")["compatible"])
            story = self.export(ref, "story")
            self.assertEqual(self.read(story, "gwl-preview")["turns"][0]["lines"],
                             result["turns"][0]["lines"])
            with self.assertRaises(ValueError):
                self.read(rescued)
            with self.assertRaises(ValueError):
                self.turn(ref)
        self.assertEqual(len(self.player.calls), calls)
        self.assertEqual(db.read_bytes(), before)
        self.player.book["雨天"] = original
        self.assertNotEqual(self.read(rescued)["ref"]["world"], ref["world"])

    def test_rescue_bad_sequence(self):
        import sqlite3
        from contextlib import closing
        ref = self.turn(self.after())["ref"]
        with self.assertRaises(ValueError):
            self.call("gwl-rescue", **dict(ref, revision=1))
        with closing(sqlite3.connect(self.player.root / "worldlines.sqlite3")) as db, db:
            db.execute("UPDATE worlds SET revision=revision+1")
        ref["revision"] += 1
        with self.assertRaisesRegex(ValueError, "日志"):
            self.export(ref, "story")

    def test_limits(self):
        ref = self.turn(self.after())["ref"]
        for kind, label in (("story", "句数"), ("save", "回合数")):
            obj = json.loads(self.export(ref, kind))
            obj["turns"] *= 2001
            with self.assertRaisesRegex(ValueError, label + ".*2001.*2000"):
                self.read(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        content = self.export(ref, "story")
        for limit in (1048576, 4194304):
            with self.assertRaisesRegex(ValueError, f"字节.*{limit+1}.*{limit}"):
                self.read(content + " " * (limit+1-len(content.encode())))

    def test_rescue_missing_digest(self):
        import sqlite3
        from contextlib import closing

        ref = self.turn(self.after())["ref"]
        with closing(sqlite3.connect(self.player.root / "worldlines.sqlite3")) as db, db:
            graph = json.loads(db.execute("SELECT graph FROM worlds").fetchone()[0])
            del graph["nodes"][graph["start"]]["digest"]
            db.execute("UPDATE worlds SET graph=?", (json.dumps(graph),))
        self.assertTrue(self.call("gwl-rescue", **ref)["readonly"])
        self.assertFalse(self.read(self.export(ref, "story"), "gwl-preview")["compatible"])
        with self.assertRaisesRegex(ValueError, "摘要"):
            self.export(ref)

    def test_export_limit_and_nested_fields(self):
        from src import gwl

        ref = self.turn(self.after())["ref"]
        obj = json.loads(self.export(ref))
        with self.assertRaisesRegex(ValueError, "句数.*2001.*2000"):
            gwl.encode(dict(kind="story", title="雨"), "after", obj["turns"] * 2001, None)
        obj["source"]["ranges"] *= 513
        with self.assertRaisesRegex(ValueError, "区间数.*513.*512"):
            self.read(json.dumps(obj))
        obj["source"]["ranges"] = obj["source"]["ranges"][:1]
        obj["turns"][0]["lines"][0]["text"] = "雨" * 401
        with self.assertRaisesRegex(ValueError, "lines.0.text.*401.*400"):
            self.read(json.dumps(obj))

    def test_gzip_roundtrip(self):
        import base64
        import gzip

        ref = self.turn(self.after())["ref"]
        for kind in ("story", "save"):
            plain = self.export(ref, kind).encode()
            packed = self.call("gwl-export", **ref, kind=kind, title="约定",
                               cursor=0, compression="gzip")["file"]
            self.assertEqual(gzip.decompress(base64.b64decode(packed)), plain)
            for payload in (packed, base64.b64encode(plain).decode()):
                preview = self.call("gwl-preview", file=payload)
                self.assertEqual(preview["compatible"], kind == "save")
                self.assertEqual(preview["turns"][0]["lines"][0]["text"], "等车吧。")
            if kind == "save":
                restored = self.call("gwl-import", file=packed)
                self.assertNotEqual(restored["ref"]["world"], ref["world"])
                self.player.book.clear()
                with self.assertRaisesRegex(ValueError, "不匹配"):
                    self.call("gwl-import", file=packed)

    def test_gzip_errors(self):
        import base64
        import gzip

        ref = self.turn(self.after())["ref"]
        raw = self.export(ref, "story").encode()
        packed = gzip.compress(raw)
        for blob, reason in (
            (packed[:-1], "GZIP"),
            (packed[:-8] + bytes(8), "GZIP"),
            (packed + b"junk", "GZIP"),
            (packed + packed, "GZIP"),
            (gzip.compress(b"x" * 5000000), "4194305.*4194304"),
            (gzip.compress(raw.ljust(1048577)), "1048577.*1048576"),
            (gzip.compress(b"\xff"), "UTF-8"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.call("gwl-preview", file=base64.b64encode(blob).decode())
        with self.assertRaises(ValueError):
            self.call("gwl-import", file="???")
        self.assertEqual(len(self.call("world-list")["worlds"]), 1)

    def test_gzip_side_continuation(self):
        ref = self.turn(self.player.start())["ref"]
        packed = self.call("gwl-export", **ref, kind="save", title="插曲",
                           cursor=0, compression="gzip")["file"]
        self.call("play-close", **ref)
        restored = self.call("gwl-import", file=packed)
        self.assertEqual(self.turn(restored["ref"])["ref"]["revision"], 2)
        self.assertFalse((self.player.root / "worldlines.sqlite3").exists())

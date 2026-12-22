import json
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from contextlib import closing

from src.worldlines import World, dump, validate
from src import storage


class Storage(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "worldlines.sqlite3"
        self.book = {"起点": [["甲", "你好"]]}
        self.graph = dict(start="a", nodes=dict(a=dict(scene="起点", last=1)))
        validate(self.graph, self.book)
        self.ref = dict(world="w", revision=1)

    def legacy(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
            CREATE TABLE worlds(id TEXT PRIMARY KEY,name TEXT,parent TEXT,graph TEXT,revision INTEGER);
            CREATE TABLE log(world TEXT,seq INTEGER,item TEXT,PRIMARY KEY(world,seq),FOREIGN KEY(world) REFERENCES worlds(id) ON DELETE CASCADE);
            CREATE TABLE embeddings(world TEXT,seq INTEGER,paragraph INTEGER,version TEXT,vector BLOB,PRIMARY KEY(world,seq,paragraph),FOREIGN KEY(world,seq) REFERENCES log(world,seq) ON DELETE CASCADE);
            """)
            db.execute(
                "INSERT INTO worlds VALUES('w','test',NULL,?,1)", (dump(self.graph),)
            )
            db.execute(
                "INSERT INTO log VALUES('w',1,?)", (dump(dict(node="a", end=1)),)
            )
            db.execute("INSERT INTO embeddings VALUES('w',1,1,'v',X'01')")

    def call(self, action, **kw):
        data = dict(self.ref, action=action, **kw)
        return World(self.path, self.book, data).manage(data)

    def test_upgrade_fork_and_restore(self):
        self.legacy()
        self.assertEqual(self.call("world-open")["n"], 1)
        older = next((self.root / "backups").glob("before-*"))
        with closing(sqlite3.connect(older / "worldlines.sqlite3")) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
        fork = self.call("world-fork", name="分支", at=1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(
                db.execute("select count(*) from payloads").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute("select count(*) from embeddings").fetchone()[0], 2
            )
        self.call("world-delete")
        self.assertEqual(self.call("world-open", **fork)["key"], "起点")
        (self.root / "observations.jsonl").write_text("raw")
        backup = storage.backup(self.root)
        dest = self.root / "restored"
        storage.restore(backup, dest)
        self.assertEqual(
            World(dest / self.path.name, self.book, fork).id, fork["world"]
        )
        self.assertEqual((dest / "observations.jsonl").read_text(), "raw")
        with self.assertRaises(ValueError):
            storage.restore(backup, dest)
        (backup / "observations.jsonl").write_text("bad")
        with self.assertRaises(ValueError):
            storage.restore(backup, self.root / "bad")
        self.assertFalse((self.root / "bad").exists())

    def test_broken_history_blocks_migration(self):
        self.legacy()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE worlds SET revision=2")
        with self.assertRaises(ValueError):
            self.call("world-list")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(db.execute("select count(*) from log").fetchone()[0], 1)

    def test_future_version(self):
        self.legacy()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA user_version=999")
        with self.assertRaises(ValueError):
            self.call("world-list")

    def test_relink(self):
        from src.game_library import Catalog, Game

        base = self.root / "games"
        a = self.root / "one"
        a.mkdir()
        (a / "main.txt").write_text("甲：你好")
        lib = Catalog(base)
        game = lib.register(a, start=False)
        from src.game_sources import scan

        scripts, report = scan(a)
        game.remember(scripts, report)
        old_id = game.id
        b = self.root / "two"
        a.rename(b)
        bad = self.root / "other"
        bad.mkdir()
        (bad / "main.txt").write_text("甲：错误")
        with self.assertRaises(ValueError):
            lib.relink(old_id, bad, start=False)
        new = lib.relink(old_id, b, start=False)
        self.assertEqual(new.id, old_id)
        self.assertEqual(Game(b, base).id, old_id)
        self.assertEqual(new.folder, game.folder)
        self.assertEqual(
            json.loads((new.folder / "source.json").read_text()), str(b.resolve())
        )

    def test_scan_guard(self):
        from src.game_library import Catalog

        g = Catalog(self.root / "games").register(self.root, start=False)
        g.knowledge.sync(self.book)
        self.assertFalse(g.remember({}, dict(skipped=1)))
        self.assertFalse(g.remember({}, {}))
        self.assertTrue(g.remember(self.book, {}))

    def test_cleanup(self):
        self.legacy()
        from src.world_jobs import DDL

        with closing(sqlite3.connect(self.root / "world_state.sqlite3")) as db, db:
            db.executescript(DDL)
            db.execute("INSERT INTO world_snapshots VALUES('w',1,'dep','{}')")
        self.call("world-delete")
        with closing(sqlite3.connect(self.root / "world_state.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM world_snapshots").fetchone()[0], 0
            )

    def test_routes_and_drafts_cas(self):
        self.legacy()
        payload = dict(
            action="editor-save", key="gal.routes.", body='[{"name":"线"}]', version=0
        )
        self.assertEqual(storage.editor(self.path, payload)["version"], 1)
        with self.assertRaises(ValueError):
            storage.editor(self.path, dict(payload, body="[]"))
        self.assertEqual(
            storage.editor(self.path, dict(action="editor-get", key="gal.routes."))[
                "body"
            ],
            payload["body"],
        )
        with self.assertRaises(ValueError):
            storage.editor(
                self.path, dict(payload, key='gal.world.{"world":"w","revision":22}')
            )

    def test_checkpoint_recovery_and_index(self):
        from src.evolution import replay

        self.legacy()
        for i in range(52):
            w = World(self.path, self.book, self.ref)
            event = dict(
                name="甲",
                kind="成长" if i % 2 else "经历",
                text="等车",
                quote="车票" + str(i),
                topic="约定",
            )
            self.ref = w.append(
                dict(turn=dict(events=[event], paragraphs=["等车"], wish="等"))
            )
        w = World(self.path, self.book, self.ref)
        self.assertEqual(w.replay("等车"), replay(w.ledger, "等车"))
        with closing(w.connect()) as db, db:
            self.assertEqual(
                db.execute("select count(*) from event_index").fetchone()[0], 52
            )
            self.assertEqual(
                db.execute("select turns from checkpoints").fetchone()[0], 50
            )
            db.execute("UPDATE checkpoints SET body='{}'")
        self.assertEqual(w.replay(), replay(w.ledger))
        self.assertEqual(w.replay("等车"), replay(w.ledger, "等车"))

    def test_position_and_request_recovery(self):
        from test import test_play

        player = test_play.Play("test_after")
        player.setUp()
        self.addCleanup(player.doCleanups)
        c = player.call("ending-info", key="雨天", n=2)
        ref = player.call(
            "ending-start", key="雨天", n=2, title="雨", version=c["version"]
        )
        result = player.turn(ref, requestId="ticket")
        calls = len(player.calls)
        self.assertEqual(player.turn(ref, requestId="ticket"), result)
        self.assertEqual(len(player.calls), calls)
        with self.assertRaises(ValueError):
            player.call(
                "play-turn",
                **ref,
                actors=["甲"],
                send=True,
                wish="改动",
                requestId="ticket",
            )
        ref = result["ref"]
        new = player.turn(ref, requestId="second")["ref"]
        self.assertEqual(player.call("world-open", **new)["cursor"], 1)
        player.call("reading-position", **new, cursor=0)
        self.assertEqual(player.call("world-open", **new)["cursor"], 0)
        for change, pos in [(ref, 0), (new, 2), (new, -1)]:
            with self.assertRaises(ValueError):
                player.call("reading-position", **change, cursor=pos)

    def test_scheduled_backup_and_delete(self):
        self.legacy()
        w = World(self.path, self.book, self.ref)
        self.ref = w.append(
            dict(turn=dict(lines=[{}], wish="第一次", events=[], paragraphs=["你好"]))
        )
        w = World(self.path, self.book, self.ref)
        self.ref = w.append(
            dict(turn=dict(lines=[{}], wish="第二次", events=[], paragraphs=["好"]))
        )
        self.assertEqual(len(list((self.root / "backups").glob("daily-*"))), 1)
        self.call("world-delete")
        deleted = next((self.root / "backups").glob("delete-*"))
        storage.restore(deleted, self.root / "undo")
        recovered = World(self.root / "undo" / self.path.name, self.book, self.ref)
        self.assertEqual(len(recovered.turns), 2)

    def test_broken_upgrade_rollback(self):
        self.legacy()
        with (
            patch.object(storage, "DDL", storage.DDL + ["invalid ddl"]),
            self.assertRaises(sqlite3.OperationalError),
        ):
            self.call("world-list")
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("select count(*) from log").fetchone()[0], 1)
            self.assertEqual(
                db.execute("select count(*) from embeddings").fetchone()[0], 1
            )
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
        self.assertEqual(len(self.call("world-list")["worlds"]), 1)

    def test_position_survives_import(self):
        from test import test_play

        p = test_play.Play("test_after")
        p.setUp()
        self.addCleanup(p.doCleanups)
        c = p.call("ending-info", key="雨天", n=2)
        r = p.call("ending-start", key="雨天", n=2, title="雨", version=c["version"])
        r = p.turn(p.turn(r)["ref"])["ref"]
        content = p.call("gwl-export", **r, kind="save", title="新档", cursor=0)[
            "content"
        ]
        imported = p.call("gwl-import", content=content)
        self.assertEqual(p.call("world-open", **imported["ref"])["cursor"], 0)

    def test_history_page(self):
        self.legacy()
        for i in range(53):
            w = World(self.path, self.book, self.ref)
            self.ref = w.append(
                dict(
                    turn=dict(
                        wish="甲",
                        paragraphs=["出发"],
                        events=[
                            dict(name="甲", kind="经历", text="出发", quote="出发")
                        ],
                    )
                )
            )
        first = storage.handle(self.root, dict(action="world-history", **self.ref))[
            "items"
        ]
        self.assertEqual(len(first), 50)
        self.assertEqual(
            len(
                storage.handle(
                    self.root, dict(action="world-history", after=50, **self.ref)
                )["items"]
            ),
            4,
        )
        self.assertEqual(
            len(
                storage.handle(
                    self.root, dict(action="world-events", person="甲", **self.ref)
                )["events"]
            ),
            53,
        )

    def test_restore_game_identity(self):
        self.legacy()
        (self.root / "source.json").write_text(json.dumps("/games/test"))
        storage.editor(
            self.path,
            dict(
                action="editor-save",
                key="gal.routes." + self.root.name,
                version=0,
                body="[]",
            ),
        )
        key = "gal.reader.v2." + dump(dict(game=self.root.name, n=10))
        storage.editor(
            self.path,
            dict(action="editor-save", key=key, version=0, body='{"draft":"草稿"}'),
        )
        dest = self.root / "other-id"
        storage.restore(storage.backup(self.root), dest)
        for k in [
            "gal.routes." + dest.name,
            "gal.reader.v2." + dump(dict(game=dest.name, n=10)),
        ]:
            self.assertEqual(
                storage.editor(dest / self.path.name, dict(action="editor-get", key=k))[
                    "version"
                ],
                1,
            )

    def test_preference_independent_of_draft_revision(self):
        self.legacy()
        payload = dict(
            action="editor-save", key="gal.activeWorld.", version=0, body="w"
        )
        storage.editor(self.path, payload)
        self.assertEqual(
            storage.editor(self.path, dict(payload, body=""))["version"], 2
        )

    def test_compact_avoids_duplicate_text(self):
        self.legacy()
        self.ref = World(self.path, self.book, self.ref).append(
            dict(
                turn=dict(
                    wish="打招呼",
                    lines=[dict(speaker="甲", text="你好")],
                    paragraphs=["甲：你好"],
                    events=[],
                    trace=["内部记录"],
                )
            )
        )
        short = self.call("world-open", compact=True)["turns"][0]
        self.assertNotIn("trace", short)
        self.assertNotIn("paragraphs", short)
        self.assertEqual(
            self.call("world-open")["turns"][0]["paragraphs"], ["甲：你好"]
        )

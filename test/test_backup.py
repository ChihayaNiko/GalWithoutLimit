import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src import asset_agent, game_library, gwl_media, storage
from src.game_sources import scan
from src.gwl_knowledge import fingerprint
from src.media import Library
from test.test_media import png


class Backups(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        root = self.base / "source"
        root.mkdir()
        (root / "bg_school.png").write_bytes(png())
        (root / "scene.ks").write_text(
            "[bg storage=bg_school]甲：你好", encoding="utf8"
        )
        self.game = game_library.Catalog(self.base / "games").register(
            root, start=False
        )
        self.folder = self.game.folder
        self.game.book = scan(root)[0]
        self.game.knowledge.sync(self.game.book)
        self.game.knowledge.toggle(False)
        self.lib = Library(root, self.folder)
        self.lib.scan("full")
        self.item = self.lib.listing("background")[0]
        self.generated = self.folder / "assets/generated/pictures/新图.png"
        self.generated.parent.mkdir(parents=True)
        self.generated.write_bytes(png("green"))

    def world(self):
        with closing(storage.connect(self.folder / storage.DB)):
            pass

    def test_wal_and_labels_without_world(self):
        self.lib.label(self.item["id"], "background", {"location": "教室"})
        with closing(self.game.knowledge.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            gwl_media.store(
                db,
                [
                    {
                        "scene": "scene.ks",
                        "line": 1,
                        "kind": "background",
                        "hash": self.item["hash"],
                        "labels": {"time": "傍晚"},
                    }
                ],
                {"scene.ks": fingerprint(self.game.book["scene.ks"])},
            )
            db.commit()
            self.assertTrue(Path(str(self.game.knowledge.path) + "-wal").exists())
            bundle = storage.backup(self.folder)
        target = storage.restore(bundle, self.base / "restored")
        self.assertFalse((target / storage.DB).exists())
        self.assertFalse((target / "assets").exists())
        self.assertTrue((target / "knowledge.paused").exists())
        restored = game_library.Game(self.game.root, self.base, "restored")
        restored.book = self.game.book
        self.assertEqual(
            gwl_media.annotations(
                restored, "scene.ks", self.game.book["scene.ks"], 1, 1
            )[1, "background", self.item["hash"]]["time"],
            "傍晚",
        )
        view = asset_agent.scope(restored, "scene.ks", 1)
        self.assertEqual(view.items[self.item["id"]]["labels"]["location"], "教室")
        identity = target / "identity.json"
        if identity.exists():
            self.assertEqual(json.loads(identity.read_text())["id"], "restored")

    def test_modes_daily_and_legacy(self):
        self.world()
        quick = storage.backup(self.folder, mode="quick")
        self.assertFalse((quick / "assets.sqlite3").exists())
        self.assertFalse((quick / "knowledge.sqlite3").exists())
        legacy = {
            "version": 1,
            "files": {storage.DB: storage.checksum(quick / storage.DB)},
        }
        (quick / "manifest.json").write_text(json.dumps(legacy))
        storage.restore(quick, self.base / "v1")
        storage.daily(self.folder / storage.DB)
        daily = next((self.folder / "backups").glob("daily-*"))
        self.assertTrue((daily / "knowledge.sqlite3").is_file())
        self.assertTrue((daily / "assets.sqlite3").is_file())
        result = storage.handle(
            self.folder, {"action": "storage-backup", "mode": "full"}
        )
        self.assertEqual(result["mode"], "full")
        self.assertEqual(result["generated"], 1)
        restored = storage.restore(Path(result["path"]), self.base / "full")
        self.assertEqual(
            (restored / self.generated.relative_to(self.folder)).read_bytes(),
            self.generated.read_bytes(),
        )
        self.assertFalse((restored / "assets/original").exists())
        with self.assertRaises(ValueError):
            storage.backup(self.folder, mode="invalid")

    def test_tamper_and_traversal(self):
        self.world()
        bundle = storage.backup(self.folder, mode="full")
        manifest = bundle / "manifest.json"
        meta = json.loads(manifest.read_text())
        bad = self.base / "invalid"
        for name in (
            "../unsafe",
            "assets/generated/../../unsafe",
            "assets/generated/C:/bad",
            "assets/original/cache",
        ):
            manifest.write_text(
                json.dumps({**meta, "files": {**meta["files"], name: "a" * 64}})
            )
            with self.assertRaises(ValueError):
                storage.restore(bundle, bad)
            self.assertFalse(bad.exists())
        manifest.write_text(json.dumps(meta))
        (bundle / "assets.sqlite3").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            storage.restore(bundle, bad)
        self.assertFalse(bad.exists())

    def test_corrupt_db_no_publication(self):
        self.world()
        self.lib.path.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            storage.backup(self.folder)
        self.assertFalse(list((self.folder / "backups").glob("manual-*")))

    def test_link_not_followed(self):
        self.world()
        (self.generated.parent / "outside").symlink_to(
            self.game.root, target_is_directory=True
        )
        with self.assertRaises(ValueError):
            storage.backup(self.folder, mode="full")

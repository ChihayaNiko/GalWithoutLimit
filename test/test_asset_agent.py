import asyncio
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src import asset_agent, game_library, reading
from src.game_sources import scan
from src.knowledge_mcp import call_tools
from test import test_media


class AssetAgent(TestCase):
    def setUp(self):
        fixture = test_media.Media("test_scan_and_get")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.lib = fixture.lib
        root = fixture.game
        (root / "cg_future.png").write_bytes(test_media.png("black"))
        (root / "other.ks").write_text("[cg storage=cg_future]\n未来", encoding="utf8")
        self.game = SimpleNamespace(root=root, folder=fixture.store, book=scan(root)[0])
        self.scene = "data.xp3!/chapter.ks"
        self.lib.scan()

    def plan(self, requests, **params):
        with patch.dict(game_library.catalog.games, {"local": self.game}):
            return reading.handle(
                dict(
                    action="asset-plan",
                    game="local",
                    scene=self.scene,
                    line=1,
                    requests=requests,
                    **params,
                )
            )

    def test_plan(self):
        result = self.plan(
            [
                {"kind": "background", "query": {"location": "school"}},
                {"kind": "sprite", "query": {"character": "lin", "expression": "sad"}},
                {"kind": "voice"},
                {"kind": "cg"},
                {"kind": "bgm", "query": {"mood": "quiet"}},
            ]
        )
        self.assertEqual(
            [r["decision"] for r in result["results"]],
            ["reuse", "fallback", "generate", "generate", "generate"],
        )
        self.assertNotIn("source", json.dumps(result))
        self.assertNotIn("future", json.dumps(result))
        self.assertFalse(self.lib.cache.exists())
        self.assertTrue(result["revision"])

    def test_voice_and_range(self):
        req = {"kind": "voice", "speaker": "林", "text": "你好", "original": True}
        self.assertEqual(self.plan([req])["results"][0]["decision"], "reuse")
        for changes in ({"speaker": "乙"}, {"text": "新对白"}, {"original": False}):
            self.assertEqual(
                self.plan([{**req, **changes}])["results"][0]["decision"], "generate"
            )
        for requests in (
            [],
            [{"kind": "sprite", "path": "secret"}],
            [req] * 17,
            [{"kind": "voice", "scene": "other.ks"}],
        ):
            with self.assertRaises(ValueError):
                self.plan(requests)

    def test_mcp_scope(self):
        scope = asset_agent.scope(self.game, self.scene, 1)
        hidden = self.lib.listing("cg")[0]["id"]
        server = asset_agent.server_for(scope)
        result = asyncio.run(
            call_tools(
                server,
                [
                    ("asset.search", {"kind": "background"}),
                    ("asset.inspect", {"asset_id": hidden}),
                    ("asset.get_variants", {"character": "lin"}),
                    ("asset.get_scene_assets", {}),
                    (
                        "asset.get_voice",
                        {"speaker": "林", "text": "你好", "original": True},
                    ),
                ],
            )
        )
        self.assertFalse(result[1])
        self.assertTrue(result[0] and result[2] and result[3])
        self.assertEqual(result[4][0]["decision"], "reuse")
        self.assertNotIn(hidden, json.dumps(result))
        self.assertNotIn("data.xp3", json.dumps(result))
        self.assertFalse(self.lib.cache.exists())

    def test_empty_and_stale(self):
        (self.game.root / "data.xp3").unlink()
        self.assertEqual(
            self.plan([{"kind": "background"}])["results"][0]["decision"], "generate"
        )
        self.lib.path.unlink()
        self.plan([{"kind": "background"}])
        self.assertFalse(self.lib.path.exists())

    def test_read_only_allowlist(self):
        from mcp import Client

        async def names(server):
            async with Client(server) as client:
                return {t.name for t in (await client.list_tools()).tools}

        scope = asset_agent.scope(self.game, self.scene, 1)
        tools = asyncio.run(names(asset_agent.server_for(scope)))
        self.assertEqual(
            tools,
            {
                "asset." + name
                for name in (
                    "search",
                    "inspect",
                    "get_variants",
                    "get_scene_assets",
                    "evaluate_match",
                    "get_sprite",
                    "get_background",
                    "get_bgm",
                    "get_sfx",
                    "get_cg",
                    "get_voice",
                )
            }
            | {
                "visual.get_profile",
                "visual.search_similar",
                "visual.plan_composition",
            },
        )
        restricted = asset_agent.server_for(scope, {"asset.search", "asset.delete"})
        self.assertEqual(asyncio.run(names(restricted)), {"asset.search"})
        results = asyncio.run(
            call_tools(
                asset_agent.server_for(scope),
                [
                    (
                        "asset.evaluate_match",
                        {
                            "request": {
                                "kind": "background",
                                "query": {"location": "school"},
                            }
                        },
                    ),
                    ("asset.get_sfx", {"filters": {"effect": "door"}}),
                ],
            )
        )
        self.assertEqual([x[0]["decision"] for x in results], ["reuse", "generate"])

    def test_lower_boundary_and_cg(self):
        self.assertFalse(asset_agent.scope(self.game, self.scene, 2, 2).items)
        earlier = asset_agent.scope(self.game, self.scene, 2, 1)
        self.assertEqual(
            {x["kind"] for x in earlier.items.values()}, {"sprite", "background"}
        )
        self.scene = "other.ks"
        res = self.plan([{"kind": "cg", "original": True}, {"kind": "cg"}])
        self.assertEqual([x["decision"] for x in res["results"]], ["reuse", "generate"])
        with self.assertRaises(ValueError):
            self.plan([{"kind": "cg"}], lower=2)

    def test_rescan_legacy_and_stale_book(self):
        from contextlib import closing

        with closing(self.lib.connect()) as db, db:
            db.execute("DELETE FROM settings WHERE key='scripts'")
        req = [{"kind": "background"}]
        self.assertEqual(self.plan(req)["status"], "rescan")
        self.lib.scan()
        self.assertEqual(self.plan(req)["status"], "ready")
        self.game.book[self.scene][0][1] = "不同版本"
        self.assertEqual(self.plan(req)["status"], "rescan")
        self.assertEqual(self.plan(req)["results"][0]["decision"], "generate")

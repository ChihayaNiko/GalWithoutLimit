"""No database, file, network or model access inside the tool handlers."""

import json

from .asset_agent import KINDS, evaluate


def build(view, allowed, limit):
    from mcp.server import MCPServer

    server = MCPServer("asset-manager")

    def tool(name):
        return server.tool(name=name) if name in allowed else lambda fn: fn

    def select(predicate):
        out = []
        for x in view.items.values():
            if predicate(x):
                out.append(x)
                if len(out) >= limit:
                    break
        return out

    @tool("visual.get_profile")
    async def profile(character: str):
        """Visible character attributes, without paths or vector bytes."""
        from .visual import profiles

        item = profiles(view).get(character)
        return [{k: v[:limit] for k, v in item.items()}] if item else []

    @tool("visual.search_similar")
    async def similar(asset_id: str, region: str = "full"):
        """Compare existing visible image descriptors in memory."""
        from .visual import search

        if asset_id not in view.vectors:
            return []
        return [
            r
            for r in search(view, "", asset_id, region=region, native=False)
            if r["id"] != asset_id
        ][:limit]

    @tool("visual.plan_composition")
    async def composition(character: str, expression: str):
        """List compatible base and overlay pairs for one visible character."""
        return [
            dict(id=i, layers=list(pair))
            for i, pair in view.recipes.items()
            if view.items[i]["labels"].get("character") == character
            and view.items[i]["labels"].get("expression") == expression
        ][:limit]

    @tool("asset.search")
    async def search(kind: str, term: str = ""):
        """Search visible labels and tags within this scene."""
        return select(
            lambda x: (
                x["kind"] == kind
                and term.casefold()
                in json.dumps([x["labels"], x["tags"]], ensure_ascii=False).casefold()
            )
        )

    @tool("asset.inspect")
    async def inspect(asset_id: str):
        """Return metadata only for an ID in this snapshot."""
        return [view.items[asset_id]] if asset_id in view.items else []

    @tool("asset.get_variants")
    async def variants(character: str):
        """Find visible sprites for one explicitly named character."""
        return select(
            lambda x: (
                x["kind"] == "sprite"
                and character.strip()
                and x["labels"].get("character", "").casefold() == character.casefold()
            )
        )

    @tool("asset.get_scene_assets")
    async def current():
        """List the current line's cues only."""
        return select(lambda x: x["id"] in view.current)

    @tool("asset.evaluate_match")
    async def match(request: dict):
        """Evaluate a single typed request under the local thresholds."""
        return [evaluate(view, request)]

    def register(kind, suffix):
        @tool("asset.get_" + suffix)
        async def lookup(filters: dict[str, str] | None = None):
            """Rank matching assets without reading their contents."""
            return [evaluate(view, {"kind": kind, "query": filters or {}})]

    for kind, suffix in KINDS.items():
        if kind not in ("voice", "cg"):
            register(kind, suffix)

    @tool("asset.get_voice")
    async def voice(speaker: str = "", text: str = "", original: bool = False):
        """Only reuse an exact original line with a unique voice cue."""
        return [
            evaluate(
                view,
                {
                    "kind": "voice",
                    "speaker": speaker,
                    "text": text,
                    "original": original,
                },
            )
        ]

    @tool("asset.get_cg")
    async def cg(original: bool = False):
        """Only reuse a unique original event cue at this position."""
        return [evaluate(view, {"kind": "cg", "original": original})]

    return server

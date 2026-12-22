"""Read-only tools over a materialized, route-scoped evidence set."""

from .knowledge_agent import dump

KINDS = {
    "source.read_lines": {"原文"},
    "source.search": {"原文", "续写"},
    "source.get_scene": {"路径", "事件", "变化", "终幕"},
    "knowledge.search": {"事件", "关系", "变化", "约定", "知情"},
    "knowledge.get_events": {"事件", "变化", "续写"},
    "knowledge.get_promises": {"约定"},
    "knowledge.get_disclosures": {"知情"},
    "knowledge.find_conflicts": {"冲突", "关系", "变化", "事实", "未知"},
    "profile.get": {"档案", "关系", "知情"},
    "profile.get_history": {"档案", "关系", "知情", "约定"},
    "relationship.get_history": {"关系"},
    "cognition.get_history": {"知情"},
    "world.get_timeline": {"时间", "事件", "变化", "路径", "续写"},
    "world.get_state": {"事实", "变化", "关系", "终幕", "物品", "地点"},
    "world.get_rules": {"规则", "事实"},
    "world.get_items": {"物品", "变化", "事件"},
    "world.get_locations": {"地点", "路径", "变化"},
    "world.get_open_threads": {"线索", "未知", "约定"},
    "route.get_path": {"路径"},
    "route.get_choices": {"选择"},
}


def server_for(rows, allowed):
    from mcp.server import MCPServer

    server = MCPServer("world-builder")

    def register(name):
        @server.tool(name=name)
        async def lookup(
            query: str = "", scene: str = "", first: int = 1, last: int = 2147483647
        ):
            """Search up to six authorized records, optionally by scene and line."""
            if not 1 <= first <= last or len(scene) > 512:
                raise ValueError("范围无效")
            result = []
            for row in reversed(rows):
                kinds = {row["kind"]}
                if name.startswith("world."):
                    kinds.update(p["kind"] for p in row.get("候选", []))
                if not kinds.intersection(KINDS[name]) or (
                    scene and row["scene"] != scene
                ):
                    continue
                if not first <= row["line"] <= last or query not in dump(row):
                    continue
                result.append(row)
                if len(result) == 6 or name == "profile.get":
                    break
            return result[::-1]

    for name in sorted(allowed):
        register(name)
    return server

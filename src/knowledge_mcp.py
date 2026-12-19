"""Read-only MCP server bound to one original scene snapshot, never a worldline."""

import json


def server_for(db, scene, start, end, allowed, *, people=()):
    from mcp.server import MCPServer

    server = MCPServer("original-knowledge")

    def tool(name):
        return server.tool(name=name) if name in allowed else lambda fn: fn

    def source(lo, hi, query=""):
        rows = db.execute(
            """SELECT num,speaker,body FROM source_lines WHERE scene=?
               AND num BETWEEN ? AND ? AND instr(speaker||body,?)>0
               ORDER BY num DESC LIMIT 6""",
            (scene, lo, min(hi, end), query),
        )
        return [{"line": i, "speaker": w[:30], "text": t[:160]} for i, w, t in rows][
            ::-1
        ]

    def history(query, tag=None, participants=()):
        # Only previously committed facts. Use bound parameters even for nicknames.
        rows = db.execute(
            """SELECT id,body FROM agent1_facts JOIN blocks USING(scene,start)
               WHERE scene=? AND last<? AND state='done' AND confirmed=1
               AND (? IS NULL OR json_extract(body,'$.tag')=?)
               AND instr(body,?)>0 ORDER BY id DESC LIMIT 80""",
            (scene, start, tag, tag, query),
        )
        results = []
        for record, raw in rows:
            fact = json.loads(raw)
            if all(p in fact["people"] for p in participants):
                results.append(dict(fact, id=record))
                if len(results) == 5:
                    break
        return results

    @tool("source.read_lines")
    async def read_lines(first: int, last: int):
        """读取本场景最多六行原文。"""
        if not 1 <= first <= last <= end or last - first >= 6:
            raise ValueError("超出可读范围")
        return source(first, last)

    @tool("source.search")
    async def search(query: str):
        """按字面检索已发生的原文。"""
        return source(1, end, query)

    @tool("entity.resolve")
    async def resolve(query: str):
        """返回历史称呼和发言人证据，供判断指代。"""
        return source(1, start - 1, query)

    @tool("knowledge.search")
    async def events(query: str):
        """查历史事件。"""
        return history(query)

    @tool("knowledge.find_conflicts")
    async def conflicts(query: str):
        """按主体召回可能冲突的历史说法，需逐条核对。"""
        return history(query)

    @tool("knowledge.get_promises")
    async def promises(participants: list[str]):
        """按参与者查询历史约定。"""
        return history("", "promise", participants)

    @tool("knowledge.get_disclosures")
    async def disclosures(query: str):
        """按人物或主题查信息传递记录。"""
        return history(query, "disclosure")

    if people:
        from .profile_mcp import register

        register(tool, db, scene, end, people)
    return server


async def call_tools(server, calls):
    from jsonschema import Draft202012Validator
    from mcp import Client

    async with Client(server, read_timeout_seconds=5) as client:
        schemas = {t.name: t.input_schema for t in (await client.list_tools()).tools}
        for name, args in calls:
            if name not in schemas or not Draft202012Validator(
                dict(schemas[name], additionalProperties=False)
            ).is_valid(args):
                raise ValueError("工具或参数无效")
            if any(
                type(x) is not str or not 0 < len(x.strip()) <= 60
                for x in args.get("participants", [])
            ):
                raise ValueError("人物参数无效")
            if "participants" in args and not 1 <= len(args["participants"]) <= 6:
                raise ValueError("参与人数无效")
            if "query" in args and not 0 < len(args["query"].strip()) <= 60:
                raise ValueError("查询长度无效")
        results = []
        for name, args in calls:
            result = await client.call_tool(name, args)
            if result.is_error:
                raise ValueError("MCP 查询失败")
            results.append([json.loads(item.text) for item in result.content])
        return results

"""Bounded investigations. Model proposals never become authoritative facts."""

import asyncio
import json
from pathlib import Path

from .knowledge_agent import dump, load_agent
from .knowledge_mcp import call_tools
from .world_mcp import server_for

ROOT = Path(__file__).resolve().parents[1] / "agents/world-builder"


def investigate(rows, phase, model, trace, history=()):
    cfg, system, skills, validator, _ = load_agent(ROOT)
    budget = cfg[phase]
    active, extra, used = [], [], 0
    initial = {r["id"] for r in rows}
    for i in range(budget["max_model_calls"]):
        seen = {r["id"]: r["text"] for r in [*rows, *extra]}
        task = dict(
            phase=phase,
            evidence=rows,
            results=extra,
            instructions=[skills[k][1] for k in cfg["required"] + active],
            kinds=validator.schema["properties"]["kind"]["enum"],
            finish='{"action":"finish","facts":[{"kind":"事件","text":"结论","refs":["证据ID"],"quote":"首条证据的连续原文"}]}。最多8条，可为空。',
        )
        if i + 1 < budget["max_model_calls"] and used < budget["max_tools"]:
            task.update(
                optional={
                    k: [skills[k][0]["description"], v]
                    for k, v in cfg["optional"].items()
                },
                investigate='{"action":"investigate","skills":[],"calls":[{"tool":"工具名","args":{}}]}。参数可选 query,scene,first,last。',
                remaining_tools=budget["max_tools"] - used,
                max_skills=budget["max_skills"],
            )
        answer = model(system, task, budget)
        if not isinstance(answer, dict):
            raise ValueError("世界整合返回格式无效")
        trace.append(
            dict(phase=phase, action=answer.get("action"), skills=active.copy())
        )
        if answer.get("action") == "finish":
            facts = answer.get("facts")
            if not isinstance(facts, list) or len(facts) > 8:
                raise ValueError("世界条目数量无效")
            for f in facts:
                if not validator.is_valid(f):
                    raise ValueError("世界条目格式无效")
                refs = set(f["refs"])
                if (
                    not refs <= seen.keys()
                    or not refs & initial
                    or not f["quote"].strip()
                    or f["quote"] not in seen[f["refs"][0]]
                    or not f["text"].strip()
                    or (f["kind"] in ("因果", "冲突") and len(refs) < 2)
                ):
                    raise ValueError("世界条目缺少有效证据")
            return facts
        selected, calls = answer.get("skills", []), answer.get("calls", [])
        if (
            answer.get("action") != "investigate"
            or "optional" not in task
            or not isinstance(selected, list)
            or not isinstance(calls, list)
            or any(not isinstance(k, str) or k not in cfg["optional"] for k in selected)
        ):
            raise ValueError("无效的世界调查请求")
        new = list(dict.fromkeys(active + selected))
        if (
            len(new) > budget["max_skills"]
            or used + len(calls) > budget["max_tools"]
            or (not calls and new == active)
        ):
            raise ValueError("调查预算不足")
        active = new
        allowed = {t for k in active for t in cfg["optional"][k]}
        batch = []
        for c in calls:
            if (
                not isinstance(c, dict)
                or not isinstance(c.get("tool"), str)
                or c["tool"] not in allowed
                or not isinstance(c.get("args"), dict)
            ):
                raise ValueError("未授权的世界工具")
            batch.append((c["tool"], c["args"]))
        used += len(batch)
        trace[-1].update(selected=active, calls=calls)
        if batch:
            try:
                hits = asyncio.run(
                    call_tools(server_for([*history, *rows], allowed), batch)
                )
            except Exception as exc:
                raise ValueError("世界工具参数或查询失败") from exc
            trace[-1]["hits"] = list(map(len, hits))
            for group in hits:
                for row in group:
                    if (
                        row["id"] not in seen
                        and len(dump(extra + [row])) <= cfg["max_result_chars"]
                    ):
                        extra.append(row)
                        seen[row["id"]] = row["text"]
    raise ValueError("调查未完成")


def local_model(system, task, budget):
    from .local_qwen import ask

    return json.loads(
        ask(
            dump(task),
            budget["max_output_tokens"],
            system=system,
            temperature=budget["temperature"],
        )
    )

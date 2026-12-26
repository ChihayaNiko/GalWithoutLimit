"""Bounded local knowledge agent. Only Knowledge.step may commit proposals."""

import asyncio
import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path
from time import monotonic

from .knowledge_mcp import call_tools, server_for
from .local_qwen import ContextOverflow
from .skills import SKILL_ROOT

ROOT = Path(__file__).resolve().parents[1] / "agents" / "knowledge-extractor"
PARAMETERS = {
    "source.read_lines": "first,last 整数，最多6行",
    "knowledge.get_promises": "participants 人名数组",
}


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


@lru_cache(maxsize=2)
def load_agent(root=ROOT):
    from jsonschema import Draft202012Validator

    config = json.loads((root / "agent.json").read_text("utf8"))
    system = (root / "system.md").read_text("utf8")
    schema = json.loads((root / "output.schema.json").read_text("utf8"))
    skills = {}
    for name in [*config["required"], *config["optional"]]:
        group = "optional" if name in config["optional"] else "core"
        folder = SKILL_ROOT / config["id"] / group
        if name == "evidence-binding":
            folder = SKILL_ROOT / "shared"
        raw = (folder / name / "SKILL.md").read_text("utf8")
        header, body = raw.split("\n---\n", 1)
        meta = dict(line.split(": ", 1) for line in header.splitlines()[1:])
        if meta["name"] != name or not body.strip():
            raise ValueError("知识技能无效 " + name)
        skills[name] = (meta, body.strip())
    revision = hashlib.sha256(
        dump([config, system, schema, skills]).encode()
    ).hexdigest()[:16]
    return config, system, skills, Draft202012Validator(schema), revision


def validate(items, validator, lines, first, start, seen):
    if not isinstance(items, list) or len(items) > 6:
        raise ValueError("条目数量无效")
    names = {w for w, _ in lines} - {"旁白", "未知", "", "???", "？？？", "未知人物"}
    facts = []
    for item in items:
        if not validator.is_valid(item) or (
            "related" in item and type(item["related"]) is not int
        ):
            raise ValueError("字段或类型无效")
        refs = sorted(item["refs"])
        kind, people = item["kind"], item["people"]
        if not item["summary"].strip():
            raise ValueError("摘要不能为空")
        if not set(people) <= names:
            raise ValueError("people 只能使用原文发言人原名 " + dump(sorted(names)) + "。其他事件可填 []")
        if not refs or any(type(i) is not int or not first <= i < first+len(lines) for i in refs) or refs[-1] < start:
            raise ValueError(f"refs 必须来自原文行号，且至少一行不低于 {start}")
        if len(people) < {"事件": 0, "变化": 1, "关系": 2}[kind]:
            raise ValueError("关系至少两名发言人，变化至少一名。单纯经过用事件")
        if kind == "变化" and len(refs) < 2:
            raise ValueError("变化需引用变化前后至少两行，单一状态用事件")
        if "related" in item and item["related"] not in seen:
            raise ValueError("请省略没有通过工具查到的 related")
        if any(
            not any(w == p or p in t for w, t in (lines[i - first] for i in refs))
            for p in people
        ):
            raise ValueError("人物缺乏引用依据")
        if not any(f["summary"] == item["summary"] for f in facts):
            facts.append(dict(item, refs=refs))
    return facts


FORMAT = """完成时输出 {"action":"finish","notes":[{"kind":"事件","people":["甲"],"summary":"甲决定明天出发","refs":[1],"certainty":"explicit","tag":"event"}]}。
kind 仅事件、关系、变化。certainty 仅 explicit(明说)、observed(行为)、inferred、uncertain、conflicting。tag 仅 promise(约定)、disclosure(信息传播)、event(其他)。related 可省略，仅填查到的历史数字 id。最多6条，每条摘要≤60字，无事用空数组。"""


def run(db, scene, lines, first, start, end, ask, trace):
    cfg, system, skills, validator, revision = load_agent()
    trace.update(revision=revision, required=cfg["required"], rounds=[])
    loaded, evidence, seen = [], [], set()
    used = 0
    feedback = ""
    width = 130
    for index in range(cfg["max_model_calls"]):
        material = dump(
            [[i, w[:30], t[:width]] for i, (w, t) in enumerate(lines, first)]
        )
        final = index == cfg["max_model_calls"] - 1
        step = {"skills": loaded.copy(), "tools": []}
        trace["rounds"].append(step)
        prompt = [f"新增第{start}至{end}行，之前仅供比较。", FORMAT]
        prompt.extend(skills[name][1] for name in cfg["required"] + loaded)
        if not final and used < cfg["max_tools"]:
            prompt.append(
                '确需调查时可改为 {"action":"investigate","skills":["promise-tracking"],'
                '"calls":[{"tool":"knowledge.get_promises","arguments":{"participants":["甲"]}}]}。'
                "可先只选技能，calls 给空数组。新增行提到过去约定但缺少具体内容时优先查约定。普通片段直接 finish。"
            )
            prompt.append(
                f"最多共选{cfg['max_skills']}项技能，剩余{cfg['max_tools'] - used}次工具。技能及允许的工具参数如下"
            )
            for name, tools in cfg["optional"].items():
                params = [
                    t + "(" + PARAMETERS.get(t, "query 字符串") + ")" for t in tools
                ]
                prompt.append(
                    name + " " + skills[name][0]["description"] + " " + " ".join(params)
                )
        else:
            prompt.append("本轮必须 finish，不再调查。")
        if feedback:
            prompt.append(feedback)
        if evidence:
            prompt.append("已查资料 " + dump(evidence))
        prompt.append(
            f"原文 {material}\n只抽取第{start}至{end}行新发生的事，refs 必须含该范围行号。people 不填未发言的人。"
        )
        if (
            not final
            and not evidence
            and start > 1
            and used < cfg["max_tools"]
            and "promise-tracking" in cfg["optional"]
        ):
            prompt.append(
                "先判断是否需要调查。若提及‘之前的约定’、‘还记得约定’等且具体内容缺失，请先 investigate，选择 promise-tracking 和 knowledge.get_promises，查证后再完成。"
            )
        limit = cfg["max_output_tokens"]
        if final and feedback and not evidence:
            prompt.append("降级为仅提取一个最重要事件，无依据返回空数组。")
            limit = 260
            step["fallback"] = True
        begin = monotonic()
        try:
            raw = ask(
                "\n".join(prompt), limit, system=system, temperature=cfg["temperature"]
            )
            data = json.loads(raw)
            if not isinstance(data, dict) or not data:
                raise ValueError("需要 JSON 对象")
            action = data.get("action")
            if action == "finish" and set(data) == {"action", "notes"}:
                facts = validate(data["notes"], validator, lines, first, start, seen)
                step.update(action="finish", count=len(facts))
                return facts
            if (
                final
                or action != "investigate"
                or set(data) != {"action", "skills", "calls"}
            ):
                raise ValueError("动作无效")
            selected, calls = data["skills"], data["calls"]
            if not isinstance(selected, list) or not all(
                isinstance(s, str) and s in cfg["optional"] for s in selected
            ):
                raise ValueError("技能无效")
            active = list(dict.fromkeys(loaded + selected))
            if (
                len(active) > cfg["max_skills"]
                or not isinstance(calls, list)
                or used + len(calls) > cfg["max_tools"]
                or (not calls and active == loaded)
            ):
                raise ValueError("检查调查预算")
            allowed = {t for s in active for t in cfg["optional"][s]}
            batch = []
            for call in calls:
                if (
                    not isinstance(call, dict)
                    or set(call) != {"tool", "arguments"}
                    or not isinstance(call["tool"], str)
                    or call["tool"] not in allowed
                    or not isinstance(call["arguments"], dict)
                ):
                    raise ValueError("工具未授权")
                batch.append((call["tool"], call["arguments"]))
            step.update(action=action, selected=active, tools=calls)
            if batch:
                used += len(batch)
                try:
                    results = asyncio.run(
                        call_tools(server_for(db, scene, start, end, allowed), batch)
                    )
                except Exception as exc:
                    logging.getLogger(__name__).warning(
                        "Agent 1 MCP: %s", type(exc).__name__
                    )
                    raise ValueError("查询失败，核对参数或据原文完成") from exc
                for (tool, args), rows in zip(batch, results):
                    entry = {"tool": tool, "arguments": args, "rows": []}
                    evidence.append(entry)
                    for row in rows:
                        entry["rows"].append(row)
                        if len(dump(evidence)) > cfg["max_result_chars"]:
                            entry["rows"].pop()
                            entry["truncated"] = True
                            break
                        if "id" in row:
                            seen.add(row["id"])
                step["hits"] = list(map(len, results))
                if any(results):
                    trace["history"] = True
            loaded = active
            feedback = ""
        except ContextOverflow:
            step["error"] = "上下文过长"
            if final:
                raise
            width //= 2
            feedback = "原文已按行截短，仅引用可见内容。"
        except ValueError as exc:
            step["error"] = str(exc)[:100]
            feedback = "上轮无效，请修正。" + step["error"]
            if final:
                raise
        finally:
            step["ms"] = round((monotonic() - begin) * 1000)

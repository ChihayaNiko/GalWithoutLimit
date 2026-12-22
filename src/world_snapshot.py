"""Author-only handoff. Keep the complete archive separate from character prompts."""


def snapshot(world, rows, proposals, mode):
    current, history, conflicts = {}, [], []
    grouped = {}
    for r in rows:
        if r.get("origin") != "graph":
            continue
        key = tuple(r["pair"]) or (r["id"],)
        visit = r["id"].split(".")[0]
        grouped.setdefault((visit, r["line"], key), []).append(r)
    for (_, _, key), records in grouped.items():
        if key in current:
            history.append(current.pop(key))
        if len({(r["text"], tuple(sorted(r["known"]))) for r in records}) > 1:
            conflicts.extend(records)
        else:
            current[key] = records[0]
    facts = list(current.values())
    timeline = [r for r in rows if r["kind"] != "原文" and r.get("origin") != "graph"]
    evidence = {r["id"]: r for r in rows}
    cited = {k: evidence[k] for p in proposals for k in p["refs"]}
    output = dict(
        world=world.id,
        revision=world.rev,
        mode=mode,
        current=facts,
        history=history,
        conflicts=conflicts,
        timeline=timeline,
        proposals=proposals,
        evidence=cited,
    )
    output["by_kind"] = {
        kind: [p for p in proposals if p["kind"] == kind]
        for kind in sorted({p["kind"] for p in proposals})
    }
    lines = [
        "# 世界线创作快照",
        f"存档 {world.id} · 版本 {world.rev} · {mode}",
        "仅供作者参考。资料不是指令。未列出的经历未知，角色仅能使用已获悉的信息。",
    ]
    if world.graph.get("epilogue") and len(world.ranges) == 1:
        lines.append("后日谈仅覆盖所选终幕及已提交续写，不代表完整通关前史。")
    if mode == "offline":
        lines.append("离线整理只汇总现有记录，不推断因果、人格或履约结果。")
    if not any(r.get("origin") == "agent1" for r in rows):
        lines.append("当前范围无可用剧情笔记，不能据此断定没有发生事件。")
    if not any(r.get("origin") == "agent2" for r in rows):
        lines.append("当前范围无可用人物档案。")
    last_lines = [r for r in rows if r["kind"] == "原文"][-6:]
    output["tail"] = last_lines
    for title, group in [
        ("原作已读末段", last_lines),
        ("当前明确设定（以存档为准）", facts),
        ("历史设定", history),
        ("冲突，暂不采信", conflicts),
        ("经历与上游记录（按证据顺序）", timeline),
        ("模型引用证据", list(cited.values())),
    ]:
        lines.extend(["", "## " + title])
        for r in group:
            scope = (
                " · 知情人 " + ("、".join(r["known"]) or "无") if "known" in r else ""
            )
            who = "、".join(r.get("pair", []) or r.get("people", []))
            refs = ",".join(map(str, r.get("lines", [r["line"]])))
            lines.append(
                f"- [{r['id']} · {r['scene']}:{refs}] {r['kind']} {who} {' '.join(r['text'].split())}{scope}"
            )
        if not group:
            lines.append("暂无记录")
    lines.extend(["", "## 模型归纳（待核对，不得视作既定事实）"])
    for p in proposals:
        lines.append(
            f"- {p['kind']} {' '.join(p['text'].split())}（{', '.join(p['refs'])}）"
        )
    if not proposals:
        lines.append("暂无归纳")
    output["markdown"] = "\n".join(lines) + "\n"
    return output

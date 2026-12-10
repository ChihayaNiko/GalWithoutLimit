"""Convert committed chapters into validated Galgame playback scripts."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .skills import load_skill


BRANCH_RULES = """
若用户启用了短分支，本段规则覆盖上文的单线要求。主线四元组仍完整保留，
可在真正有抉择的主线节点额外提供顶层 choices 对象（没有合适抉择则省略）。
choices 的键是抉择节点 ID，值为 2–3 个 {"label":"选项文本","target":"分支首节点ID"}。
每个选项从独立节点开始，写 1–4 句符合人设的动作或回应，最后一条指回抉择节点
四元组中的下一节点（共同汇合点）。分支内不得再出现选项、提前结束或跳到其他主线节点。
主线所有原有情节必须保留，选项不得改变既定剧情、关系状态或角色知情范围。
"""


def validate_script(graph, *, allow_branches=True):
    if not isinstance(graph, dict):
        raise ValueError("CoT Agent：剧本必须是 JSON 对象。")
    title, start, nodes = (graph.get(key) for key in ("title", "start", "nodes"))
    if not isinstance(title, str) or not title.strip() or not isinstance(nodes, dict) or not nodes:
        raise ValueError("CoT Agent：缺少标题或四元组。")
    if not isinstance(start, str) or start not in nodes:
        raise ValueError("CoT Agent：起始节点不存在。")
    for node, row in nodes.items():
        if not isinstance(node, str) or not node.strip() or not isinstance(row, list) or len(row) != 4:
            raise ValueError("CoT Agent：每个节点必须包含四个元素。")
        if any(not isinstance(field, str) or not field.strip() for field in row[:3]):
            raise ValueError(f"CoT Agent：节点 {node} 的场景、角色和台词必须为非空文本。")
        successor = row[3]
        if successor is not None and (not isinstance(successor, str) or successor not in nodes):
            raise ValueError(f"CoT Agent：节点 {node} 指向不存在的节点。")

    cursor = start
    mainline = set()
    while cursor is not None:
        if cursor in mainline:
            raise ValueError("CoT Agent：台词链中存在循环。")
        mainline.add(cursor)
        cursor = nodes[cursor][3]

    choices = graph.get("choices", {})
    if not isinstance(choices, dict) or (choices and not allow_branches):
        raise ValueError("CoT Agent：短分支格式无效或未启用。")
    branch_nodes = set()
    for node, options in choices.items():
        if node not in mainline or nodes[node][3] is None:
            raise ValueError("CoT Agent：抉择必须是有后续剧情的主线节点。")
        if not isinstance(options, list) or not 2 <= len(options) <= 3:
            raise ValueError(f"CoT Agent：节点 {node} 必须有 2–3 个选项。")
        join = nodes[node][3]
        labels = set()
        for option in options:
            if not isinstance(option, dict):
                raise ValueError(f"CoT Agent：节点 {node} 的选项必须是对象。")
            label, target = option.get("label"), option.get("target")
            if not isinstance(label, str) or not label.strip() or label.strip() in labels:
                raise ValueError(f"CoT Agent：节点 {node} 的选项文本为空或重复。")
            if not isinstance(target, str) or target not in nodes or target in mainline:
                raise ValueError(f"CoT Agent：节点 {node} 的选项必须指向独立的分支节点。")
            labels.add(label.strip())
            path = set()
            cursor = target
            while cursor != join:
                if cursor is None or cursor in mainline:
                    raise ValueError(f"CoT Agent：节点 {node} 的分支未回到指定汇合点。")
                if cursor in path:
                    raise ValueError(f"CoT Agent：节点 {node} 的分支存在循环。")
                if cursor in branch_nodes:
                    raise ValueError(f"CoT Agent：节点 {node} 的分支与其他选项共用节点。")
                path.add(cursor)
                cursor = nodes[cursor][3]
            branch_nodes.update(path)

    if len(mainline) + len(branch_nodes) != len(nodes):
        raise ValueError("CoT Agent：存在无法播放的节点。")
    result = {"title": title, "start": start, "nodes": nodes}
    if choices:
        result["choices"] = choices
    return result


def export_script(model, chapter, assets=(), *, branches=False):
    content = chapter.read_text(encoding="utf-8")
    prompt = load_skill("gal-cot")
    if branches:
        prompt += BRANCH_RULES
    context = {"chapter": content, "assets": [
        {key: asset[key] for key in ("id", "location", "description")} for asset in assets
    ]}
    fingerprint = hashlib.sha256(
        json.dumps([prompt, context], ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    suffix = ".branches.json" if branches else ".json"
    target = chapter.parent.parent / "gal" / (chapter.stem + suffix)
    if target.is_file():
        try:
            saved = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(saved, dict) and saved.get("source_sha256") == fingerprint:
                return target, validate_script(saved, allow_branches=branches)
        except (ValueError, UnicodeError):
            pass

    for attempt in range(2):
        response = model.complete("CoT Agent", prompt, context, 16384)
        try:
            graph = validate_script(response, allow_branches=branches)
        except ValueError as error:
            if attempt:
                raise
            context["repair"] = str(error)
        else:
            break

    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump({**graph, "source_sha256": fingerprint}, file, ensure_ascii=False, indent=2)
            file.close()
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return target, graph

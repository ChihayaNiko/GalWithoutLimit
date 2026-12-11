"""Creator-facing scene editing, route evidence, and browser handoff."""
import base64
import binascii
import hashlib
import json
import re
from copy import deepcopy
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from .cot import validate_script


SNAPSHOT_FIELDS = {
    "title": ("作品名", 100), "route": ("路线与结局", 120),
    "relationship": ("关系状态", 1600), "events": ("关键事件", 3000),
    "characters": ("人物性格与知情范围", 5000), "openThreads": ("未解线索及禁用信息", 3000),
    "evidence": ("本路线原文摘录与出处", 16000),
}
AUDIT_FIELDS = ("relationship", "events", "characters", "openThreads", "evidence")


def require_text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{label}需要填写 1–{limit} 字。")
    return value.strip()


def validate_snapshot(data):
    if not isinstance(data, dict):
        raise ValueError("需要提供结局快照。")
    return {key: require_text(data.get(key), *spec) for key, spec in SNAPSHOT_FIELDS.items()}


def snapshot_brief(snapshot, instruction, assets):
    sections = ["# " + snapshot["title"], "只写一章可接在指定结局之后的中文番外。使用明确说话人的对白和少量旁白。"]
    sections.extend(
        "## " + label + "\n" + snapshot[key] for key, (label, _) in SNAPSHOT_FIELDS.items() if key != "title"
    )
    if assets:
        sections.append("## 可用插画\n" + "\n".join(f"- {a['id']}：{a['description']}" for a in assets))
    sections.extend(["## 玩家愿望", instruction, "沿用本路线已经发生的事件、关系和知情范围。遇到冲突时，以结局快照为准。"])
    return "\n\n".join(sections) + "\n"


def rewrite_lines(model, graph, snapshot, selected, locked, instruction):
    script = deepcopy(validate_script(graph))
    nodes = script["nodes"]
    if (not isinstance(selected, list) or not 1 <= len(selected) <= 8
            or any(not isinstance(node, str) or node not in nodes for node in selected)
            or len(set(selected)) != len(selected)):
        raise ValueError("请选择 1–8 条不同的有效台词。")
    if not isinstance(locked, list) or any(not isinstance(node, str) or node not in nodes for node in locked):
        raise ValueError("锁定台词列表无效。")
    if set(selected).intersection(locked):
        raise ValueError("选中的台词包含已锁定内容。")
    instruction = require_text(instruction, "重写要求", 1200)
    result = model.complete(
        "台词重写",
        '按要求仅重写 selected 指定的台词，不改变角色、场景、情节事实及走向。'
        '输出 {"lines":{"节点ID":"新台词"}}，为每个选中节点恰好提供一条。',
        {"snapshot": snapshot, "script": script, "selected": selected, "instruction": instruction}, 4096,
    )
    lines = result.get("lines")
    if not isinstance(lines, dict) or set(lines) != set(selected):
        raise ValueError("模型返回了选区以外的内容，请重试。")
    for node, line in lines.items():
        nodes[node][2] = require_text(line, "重写台词", 2000)
    return script


def audit_scene(model, graph, snapshot):
    script = validate_script(graph)
    result = model.complete(
        "剧本审稿",
        '检查选定结局、人设、知情范围与台词的实际冲突，只指出有直接证据的地方。'
        '返回 {"issues":[{"node":"节点ID","quote":"逐字引用该节点台词","source":"逐字引用结局快照中的一句话",'
        '"field":"relationship|events|characters|openThreads|evidence","fix":"修改建议"}]}。若没有可靠冲突，issues 为空。',
        {"snapshot": snapshot, "script": script}, 4096,
    )
    issues = result.get("issues")
    if not isinstance(issues, list):
        raise ValueError("模型返回的审稿报告无效。")
    grounded = []
    for item in issues[:30]:
        if not isinstance(item, dict):
            continue
        node, quote, field, source, fix = (item.get(key) for key in ("node", "quote", "field", "source", "fix"))
        if (all(isinstance(value, str) and value.strip() for value in (node, quote, field, source, fix))
                and node in script["nodes"] and quote in script["nodes"][node][2]
                and field in AUDIT_FIELDS and source in snapshot[field]):
            grounded.append({"node": node, "quote": quote, "field": SNAPSHOT_FIELDS[field][0], "source": source, "fix": fix})
    return {"issues": grounded, "unverified": len(issues) - len(grounded)}


def uploaded_backgrounds(value, used):
    if not isinstance(value, dict) or len(value) > len(used) or value.keys() - used:
        raise ValueError("只能为本稿已有的场景绑定背景。")
    result = {}
    for location, data in value.items():
        if not isinstance(data, str) or len(data) > 2_800_000:
            raise ValueError("每张背景需要小于 2 MB。")
        match = re.fullmatch(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)", data)
        if not match:
            raise ValueError("背景仅支持 JPEG、PNG 或 WebP。")
        mime, encoded = match.groups()
        try:
            image = base64.b64decode(encoded, validate=True)
        except binascii.Error:
            raise ValueError("背景图片编码无效。") from None
        valid = {
            "jpeg": image.startswith(b"\xff\xd8\xff"),
            "png": image.startswith(b"\x89PNG\r\n\x1a\n"),
            "webp": image.startswith(b"RIFF") and image[8:12] == b"WEBP",
        }
        if not valid[mime] or len(image) > 2_000_000:
            raise ValueError("背景的文件格式不匹配，或超过 2 MB。")
        suffix = "jpg" if mime == "jpeg" else mime
        name = "assets/bg-" + hashlib.sha256(image).hexdigest()[:24] + "." + suffix
        result[location] = name, image
    return result


def web_bundle(graph, assets, public, uploads=None):
    script = validate_script(graph)
    used = {row[0] for row in script["nodes"].values()}
    indexed = {name: asset for asset in assets for name in (asset["id"], asset["location"])}
    packaged = {}
    manifest = {}
    for location in sorted(used):
        asset = indexed.get(location)
        if asset is None:
            continue
        source = public / asset["path"].lstrip("/")
        if not source.is_file():
            continue
        relative = "assets/" + source.name
        packaged[relative] = source
        manifest[location] = relative

    custom = uploaded_backgrounds({} if uploads is None else uploads, used)
    for location, (name, _) in custom.items():
        manifest[location] = name
    document = {"schemaVersion": 1, "scene": script, "assets": manifest}
    payload = json.dumps(document, ensure_ascii=False, indent=2)
    escaped = payload.replace("<", "\\u003c")
    html = (public / "playback.html").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="/style.css">', "<style>" + (public / "style.css").read_text(encoding="utf-8") + "</style>")
    javascript = (public / "player.js").read_text(encoding="utf-8")
    html = html.replace('<!-- PLAYER -->',
                        '<script type="application/json" id="game-data">' + escaped + '</script><script defer src="player.js"></script>')
    missing = sorted(used - manifest.keys())
    buffer = BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("index.html", html)
        archive.writestr("player.js", javascript + '\nmountPlayer(JSON.parse(document.getElementById("game-data").textContent));\n')
        archive.writestr("story.json", payload)
        for relative, source in packaged.items():
            if relative in manifest.values():
                archive.write(source, relative)
        for name, image in dict(custom.values()).items():
            archive.writestr(name, image)
        archive.writestr("README.txt", "解压后双击 index.html，或将整个目录上传到静态站点。\n"
                         "story.json 是跨引擎交换文件。缺少背景的场景将以纯色显示。\n"
                         + ("未配背景：" + "、".join(missing) + "\n" if missing else ""))
    return buffer.getvalue(), missing

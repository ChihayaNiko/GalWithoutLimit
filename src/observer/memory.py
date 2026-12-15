"""Local timeline and evidence for the creator studio."""
import json
import re
from html import escape

NAME = re.compile(r"^[【〖〔\[]\s*([^】〗〕\]]{1,16})\s*[】〗〕\]]")
MENU = ("恢复默认设置", "回到标题界面", "读取存档", "新游戏", "自动模式速度", "系统设置", "结束游戏")
LABELS = {"dialogue": "对白", "narration": "旁白", "menu": "菜单", "unknown": "待核对", "choice": "选项"}


def classify(frame):
    full = "\n".join(frame["lines"])
    if sum(word in full for word in MENU) >= 2:
        return "menu", "", "游戏菜单"
    region = frame.get("dialogue", [])
    lines = region or frame["lines"]
    text = "".join(line for line in lines if not re.fullmatch(
        r"(?i)\W*CH\s*APTER.*|VOICE.*|SAVE|LOAD|AUTO|SKIP|0", line.strip()))
    match = NAME.match(text)
    if region and not match:
        nameplate = next((NAME.match(line) for line in frame["lines"] if NAME.match(line)), None)
        if nameplate and text.strip("〖【〔〕】〗 ") == nameplate[1].strip():
            return "unknown", nameplate[1].strip(), "文字缺失"
    speaker = match[1].strip() if match else ""
    if match:
        text = text[match.end():].strip()
    if not text or not re.search(r"[\w\u3040-\u30ff]", text):
        return "unknown", speaker, "文字缺失"
    if speaker or text.startswith(("「", "『", "“")):
        return "dialogue", speaker or "未知", text
    if region and len(text) >= 4 and re.search("[。！？…，、]", text):
        return "narration", "旁白", text
    return "unknown", "", text


def timeline(frames):
    items = []
    for frame in frames:
        kind, speaker, text = classify(frame)
        item = dict(kind=kind, speaker=speaker, text=text,
                    frame=frame["frame"], time_ms=frame["time_ms"])
        previous = items[-1] if items and not frame.get("scene_change") else None
        if (previous and previous["kind"] == kind == "unknown"
                and (len(text) <= 4 or text == "文字缺失")
                and (len(previous["text"]) <= 4 or previous["text"] == "文字缺失")
                and not (speaker and previous["speaker"] and speaker != previous["speaker"])):
            if not previous["speaker"] and speaker:
                items[-1] = item
            continue
        if previous and previous["kind"] == kind and previous["speaker"] == speaker:
            if text == previous["text"]:
                continue
            if (kind in ("dialogue", "narration") and
                    frame["time_ms"] - previous["time_ms"] < 3000 and
                    text.startswith(previous["text"]) and
                    not previous["text"].endswith(("」", "』", "。"))):
                items[-1] = item
                continue
        items.append(item)
    return items


def write_review(folder, frames, reports=None):
    items = timeline(frames)
    if not items:
        raise ValueError("没有可供整理的截图记录。")
    events = [event for report in reports or [] for event in report["events"]]
    story = [event for event in (events if reports is not None else items)
             if event["kind"] in ("dialogue", "narration", "choice")]
    notes = ["# 剧情记忆" if reports else "# OCR 候选摘录（待核对）"]
    cards = []
    for event in story:
        sources = event.get("sources") or [event["frame"]]
        who = event.get("speaker") or LABELS[event["kind"]]
        if event["kind"] == "narration":
            who = "旁白"
        notes.append(f"- {who} · {event['text']} （{'、'.join(sources)}）")
    if not story:
        notes.append("未提取到可确认的剧情。")
    for report in reports or []:
        if any(event["kind"] in ("dialogue", "narration", "choice") for event in report["events"]):
            notes.extend(["", "## 文本 Agent 摘要", report["summary"]])
        notes.extend("待核实 · " + issue for issue in report.get("uncertain", []))
    for item in items:
        name = item["frame"]
        if not re.fullmatch(r"frame-\d+\.png", name):
            raise ValueError("截图名称无效。")
        title = escape(item["speaker"] or LABELS[item["kind"]])
        cards.append(f'<article><a href="{name}"><img loading="lazy" src="{name}" alt="{name}"></a>'
                     f'<div><small>{name} · {LABELS[item["kind"]]}</small><h3>{title}</h3>'
                     f'<p>{escape(item["text"])}</p></div></article>')
    memory = "\n".join(notes) + "\n"
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>采集回看</title>
<style>body{margin:4vw auto;padding:0 5%;max-width:980px;background:#f7f5ef;color:#192f32;font:17px/1.7 system-ui}
article{display:flex;gap:24px;align-items:center;border-top:1px solid #ccd3cd;padding:24px 0}
article>a{width:45%;flex:none}img{width:100%;display:block;border-radius:6px}small{color:#53706d}
h3,p{margin:6px 0}pre{white-space:pre-wrap;font:inherit;overflow-wrap:anywhere;background:#e4ede8;padding:22px}
@media(max-width:620px){article{display:block}article>a{display:block;width:100%}}</style>
<h1>剧情采集回看</h1>"""
    linked = re.sub(r"frame-\d+\.png", lambda match: f'<a href="{match[0]}">{match[0]}</a>', escape(memory))
    page += "<pre>" + linked + "</pre><h2>截图与 OCR</h2>" + "".join(cards) + "</html>"
    (folder / "timeline.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    (folder / "memory.md").write_text(memory, encoding="utf-8")
    (folder / "review.html").write_text(page, encoding="utf-8")

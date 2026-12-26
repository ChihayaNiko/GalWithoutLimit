"""Sabbat of the Witch: visible window dialogue and user-supplied UTF-8 transcripts."""
import json
import re
from pathlib import Path

from .observer.memory import classify

TITLE = "魔女的夜宴"
EXE = "sabbatofthewitch.exe"
FILE = "witch-scenes.json"
PREFIX = "剧本 · "
PLATE = re.compile(r"^[【〖〔\[]([^】〗〕\]]{1,16})[】〗〕\]]$")
INLINE = re.compile(r"^([\w·・]{1,12})\s*[:：]\s*(.+)$")
CONTROLS = re.compile(r"(?i)^(?:(?:Q[. ]?)?(?:SAVE|LOAD)|AUTO|SKIP|LOG|BACKLOG|CONFIG|SYSTEM|TITLE|HIDE|MENU|回想|快存|快读|设置)(?:[\s|·/]+|$)")


def matches(source):
    return bool(source) and Path(source).name.casefold() == EXE


def dialogue(frame):
    """Use the dialogue crop, never interpret menu commands as spoken lines."""
    if sum(word in " ".join(frame["lines"]).upper() for word in ("NEW GAME", "CONTINUE", "CONFIG", "EXIT")) >= 3:
        return "menu", "", "游戏菜单"
    lines = []
    for raw in frame.get("dialogue", []):
        part = raw.strip()
        if part and all(CONTROLS.fullmatch(word) for word in re.split(r'[\s|·/]+', part)):
            continue
        if part and part != "0":
            lines.append(part)
    if not lines:
        return classify(frame) if not frame.get("dialogue") else ("unknown", "", "文字缺失")
    first = lines[0]
    match = INLINE.fullmatch(first)
    if match:
        lines[0] = f"【{match[1]}】{match[2]}"
    elif len(lines) > 1 and re.fullmatch(r"[\w·・]{1,10}", first) and lines[1].startswith(("「", "『", "“")):
        lines[0] = f"【{first}】"
    elif first.startswith(("「", "『", "“")):
        plates = {s for s in frame["lines"] if PLATE.fullmatch(s)}
        if len(plates) == 1:
            lines.insert(0, plates.pop())
    return classify({**frame, "dialogue": lines})


def parse(text, name):
    if not isinstance(text, str) or not isinstance(name, str) or len(text.encode("utf8")) > 5 * 1024**2:
        raise ValueError("请选择 5 MiB 以内的 UTF-8 剧本。")
    text = text.lstrip("\ufeff")
    if "\x00" in text or "\ufffd" in text:
        raise ValueError("无法识别文件编码，请另存为 UTF-8。")
    scenes = {}

    def add(label, rows):
        if not isinstance(label, str) or not re.fullmatch(r"[^\x00-\x1f]{1,100}", label.strip()):
            raise ValueError("场景名称无效或过长。")
        key = PREFIX + label.strip()
        if key in scenes or not isinstance(rows, list) or not rows:
            raise ValueError("场景重复或缺少对白。")
        result = []
        for row in rows:
            if isinstance(row, dict):
                row = [row.get("speaker") or "旁白", row.get("text")]
            if not (isinstance(row, list) and len(row) == 2 and all(isinstance(s, str) for s in row)
                    and len(row[0]) <= 48 and row[1].strip() and len(row[1]) <= 4000):
                raise ValueError("每行应包含说话人和非空正文。")
            result.append([row[0].strip() or "旁白", row[1].strip()])
        scenes[key] = result

    stem = Path(name).stem
    if name.lower().endswith(".txt"):
        from .game_sources import parse as read_lines
        add(stem, list(read_lines(text, ".txt")))
    elif name.lower().endswith(".json"):
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            raise ValueError("JSON 格式有误，请检查文件。") from None
        if isinstance(data, list):
            add(stem, data)
        elif isinstance(data, dict) and isinstance(data.get("lines"), list):
            add(stem, data["lines"])
        elif isinstance(data, dict):
            for chapter, group in data.items():
                if not isinstance(group, dict) or not isinstance(group.get("scenes"), list):
                    raise ValueError("章节应包含 scenes 数组。")
                for i, scene in enumerate(group["scenes"], 1):
                    if not isinstance(scene, dict) or not isinstance(scene.get("lines"), list):
                        raise ValueError("场景应包含 lines 数组。")
                    if scene["lines"]:
                        add(f"{chapter}/{i}", scene["lines"])
    if not scenes or len(scenes) > 2000 or sum(map(len, scenes.values())) > 100000:
        raise ValueError("请提供有效的 TXT 或 JSON 剧本，最多 2000 个场景、10 万行。")
    return scenes


def attach(folder, scripts):
    path = folder / FILE
    if path.is_file():
        extra = json.loads(path.read_text("utf8"))
        if scripts.keys() & extra.keys():
            raise ValueError("补充剧本与游戏目录中的场景同名。")
        scripts.update(extra)

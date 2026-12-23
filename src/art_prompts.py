"""Short local prompts for the English CLIP encoder. Never include dialogue."""

import re

SCENES = {
    "车站|駅|站台|月台": "train station",
    "列车|电车|電車|火车": "train interior",
    "教室": "classroom",
    "图书馆|図書館": "library",
    "走廊|廊下": "hallway",
    "天台|屋上": "rooftop",
    "操场|校庭": "schoolyard",
    "学校|校园|校門": "school",
    "卧室|寝室|房间|部屋": "bedroom",
    "客厅|居間": "living room",
    "厨房|台所": "kitchen",
    "咖啡|喫茶|カフェ": "cafe",
    "餐厅|食堂": "restaurant",
    "商店|商场|商店街": "shopping district",
    "海边|沙滩|海岸|海辺": "seaside beach",
    "公园|公園": "park",
    "河|川": "riverside",
    "森林|树林|森": "forest",
    "神社": "shrine",
    "医院|病院": "hospital",
    "街|路口|道路": "city street",
    "家|住宅": "house",
    "花园|庭院": "garden",
}
LIGHT = {
    "夜|night": "at night",
    "夕|黄昏|傍晚|dusk": "at sunset",
    "早|晨|朝": "at sunrise",
    "白天|日中|昼|午": "in daylight",
    "暖|warm": "warm light",
    "柔": "soft light",
    "雪|snow": "snowy",
    "雨|rain": "rainy",
    "雾|霧|fog": "foggy",
    "晴": "sunny",
    "阴|陰|曇|多云": "overcast",
    "春": "spring",
    "夏": "summer",
    "秋": "autumn",
    "冬": "winter",
}
FACES = {
    "笑|高兴|开心|喜": "smile gently",
    "泣|哭|流泪": "look tearful",
    "悲|伤心|难过|落寞": "look sad",
    "怒|生气": "look angry",
    "惊|驚": "look surprised",
    "羞|害羞|照れ": "blush",
    "困惑|疑惑": "look puzzled",
    "怕|恐": "look scared",
    "平静|普通|真顔|冷静": "look calm",
}


def terms(table, text):
    return [label for pattern, label in table.items() if re.search(pattern, text, re.I)]


def prompt(stage, op, line):
    if op == "sprite":
        expression = stage["cues"][line - 1]["expression"]
        actions = terms(FACES, expression)
        if not actions:
            if not re.fullmatch(r"[a-zA-Z -]{1,40}", expression):
                raise ValueError("轻量模型暂不支持这个表情，请保留原画或切换选装模型")
            actions = ["look " + expression]
        return (
            "Make the character "
            + actions[0]
            + ", keep the same face, hair, clothing, pose and framing."
        )
    scene = stage["scene"]
    details = " ".join(
        stage.get(k, "") for k in ("time", "weather", "lighting", "season")
    )
    mood = stage.get("mood", "")
    if mood == "rain" and stage.get("weather") or mood == "night" and stage.get("time"):
        mood = ""
    atmosphere = terms(LIGHT, " ".join((scene, details, mood)))
    if op == "background":
        return (
            "Change the lighting and weather to "
            + (", ".join(atmosphere) or "soft natural light")
            + ", preserve the scene and composition."
        )
    places = terms(SCENES, scene) or [scene]
    return ", ".join(
        [
            "anime visual novel background",
            *places,
            *atmosphere,
            "hand painted scenery",
            "wide view",
            "empty scene",
            "no people",
        ]
    )


def original(stage, op, line):
    if op == "sprite":
        return (
            "仅修改表情为"
            + stage["cues"][line - 1]["expression"]
            + "，保持人物身份、发型、服装、姿势、轮廓及构图不变。"
        )
    scene = "，".join(
        stage[k]
        for k in ("scene", "time", "season", "weather", "lighting", "mood")
        if stage.get(k)
    )
    if op == "background":
        return "保持原场景构图及画风，调整氛围为" + scene
    return "原创视觉小说横版场景背景，细致手绘，无人，无文字，无水印，" + scene

def has_text(value, limit):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit


def valid_list(value, check, maximum, minimum=0):
    return isinstance(value, list) and minimum <= len(value) <= maximum and all(map(check, value))


def check_scene(scene, source):
    issues = []
    names = tuple(character["name"] for character in source["characters"])
    assets = tuple(asset["id"] for asset in source["assets"])

    def add(kind, evidence, fix):
        issues.append({"type": kind, "evidence": evidence, "fix": fix})

    def valid_beat(beat):
        return (
            isinstance(beat, dict) and beat.get("character") in names
            and has_text(beat.get("action"), 500)
        )

    def valid_line(line):
        return (
            isinstance(line, dict) and line.get("speaker") in (*names, "旁白")
            and has_text(line.get("text"), 1200)
        )

    if not has_text(scene.get("title"), 100):
        add("format", "title", "填写场景标题。")
    if "assetId" not in scene or scene["assetId"] not in (None, *assets):
        add("asset", f"assetId={str(scene.get('assetId'))[:100]}", "使用素材库中的 ID 或 null。")
    if not valid_list(scene.get("beats"), valid_beat, 8, 1):
        add("format", "beats", "提供 1–8 条由已有角色执行的行动。")
    if not valid_list(scene.get("lines"), valid_line, 10, 4):
        add("format", "lines", "提供 4–10 段正文，只使用已知角色或旁白。")
    return issues

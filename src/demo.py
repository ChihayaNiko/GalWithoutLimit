import json
import re
from pathlib import Path


DEMO = json.loads((Path(__file__).resolve().parents[1] / "fixtures/demo.json").read_text(encoding="utf-8"))
EXAMPLES = DEMO["examples"]
VARIANTS = DEMO["variants"]


class DemoAgents:
    def interpret(self, context):
        instruction = context["instruction"]
        patterns = [
            (r"等雨|坐下|先等", "wait", "等雨时留意信件"),
            (r"去.*站台|到.*站台|前往.*站台", "platform", "与许澄去站台查看"),
            (r"许澄.*见过|检查.*信|信封|追查", "clue", "与许澄查看信封线索"),
        ]
        for pattern, route, goal in patterns:
            if re.search(pattern, instruction):
                break
        else:
            raise ValueError("离线演示支持追查信封、去站台或等雨三种示例。配置 DeepSeek 后可输入自定义剧情要求。")

        conflicts = []
        if re.search(r"揭晓寄件人|公布寄件人|说出寄件人", instruction):
            conflicts.append("本场保留寄件人身份。")
        if re.search(r"末班车进站|搭上末班车", instruction):
            conflicts.append("线路已停运，末班车不会进站。")
        return {
            "route": route, "goal": goal, "must": [VARIANTS[route]["action"]],
            "avoid": ["揭晓寄件人身份", "让末班车进站"], "tone": "克制、悬疑", "conflicts": conflicts,
        }

    def write(self, context):
        variant = VARIANTS[context["intent"]["route"]]
        return {
            "title": variant["title"], "assetId": variant["assetId"],
            "beats": [{"character": "许澄", "action": variant["action"]}],
            "lines": [{"speaker": speaker, "text": text} for speaker, text in variant["lines"]],
        }

    def audit(self, context):
        scene = context["scene"]
        issues = []
        if VARIANTS[context["intent"]["route"]]["assetId"] != scene["assetId"]:
            issues.append({"type": "asset", "evidence": scene["assetId"], "fix": "改用与当前地点相符的插画。"})
        for line in scene["lines"]:
            text = line["text"]
            if re.search(r"末班车(?:缓缓)?进站|寄件人就是", text):
                issues.append({"type": "logic", "evidence": text, "fix": "遵守车站停运和寄件人保密的设定。"})
            if re.search(r"因该|已径|的的", text):
                issues.append({"type": "copy", "evidence": text, "fix": "改正错字或重复字。"})
        return issues

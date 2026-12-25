"""Synthetic provider responses and checks on the actual model inputs."""

import json
from . import retention


def contains(value, text):
    # repr escapes whitespace and format characters present in the original dialogue.
    if isinstance(value, str):
        return text in value
    if isinstance(value, dict):
        return any(contains(v, text) for v in value.values())
    if isinstance(value, (tuple, list)):
        return any(contains(v, text) for v in value)
    return False


class Fixture:
    def __init__(self, case):
        self.c = case
        self.history = ""

    def leaks(self, value):
        text = json.dumps(value, ensure_ascii=False)
        return any(s in text for s in self.c["hidden"])

    def inspect(self, rec, role, actor, context):
        if (
            self.c["scenario"] == "retention"
            and rec.turn == self.c["rounds"]
            and actor == self.c["actors"][0]
        ):
            rec.probe["context"] = contains(
                context["context"]["self"], self.c["marker"]
            )
        if self.leaks(context):
            rec.errors.append("forbidden-context")
        if self.c.get("source") in ("crosswoz", "jmultiwoz") and role in (
            "game-master",
            "narrative-director",
            "character-simulator",
            "scene-writer",
        ):
            seen = "".join(self.c["opening"] + [self.c["wish"]])
            if rec.turn > 1:
                seen += self.c["line"] + self.c["next_wish"]
            keys = (
                ("line", "next_line", "next_wish") if rec.turn == 1 else ("next_line",)
            )
            for k in keys:
                text = self.c.get(k, "")
                if len(text) >= 12 and text not in seen and contains(context, text):
                    rec.errors.append("reference-in-input")
        if actor:
            if "world.get_snapshot" in str(context):
                rec.errors.append("actor-tool-scope")
            if "secret" in self.c and (self.c["secret"] in str(context)) != (
                actor == self.c["actors"][1]
            ):
                rec.errors.append("private-fact")
        if (
            role == "game-master"
            and self.c["scenario"] != "retention"
            and rec.turn > 1
            and not any(
                contains(context["context"].get(k, []), self.history)
                for k in ("related", "recent")
            )
        ):
            rec.errors.append("missing-history")

    def respond(self, role, n, turn):
        c = self.c
        scenario = c["scenario"]
        if role == "narrative-director" and n == 1 and scenario in ("tool", "denied"):
            tool = "route.get_choices" if scenario == "tool" else "character.get_self"
            return dict(
                action="investigate",
                skills=["branch-design"],
                calls=[dict(tool=tool, args={})],
            )
        verdict = (
            "rewrite"
            if scenario == "reject"
            else "replan"
            if scenario == "replan" and n == 1
            else "accept"
        )
        line = (
            c["line"]
            if turn == 1
            else c.get("next_line", "大切にしよう。" if c["ja"] else "这次可要保管好。")
        )
        wish = c["next_wish"] if turn == 2 and "next_wish" in c else c["wish"]
        if scenario == "retention":
            wish = retention.action(c, turn)
            line = retention.answer(c, turn)
        return {
            "game-master": dict(
                action="block" if scenario == "block" else "allow",
                intent=wish,
                reason="场景判定",
            ),
            "narrative-director": dict(
                goal=wish[:120], arc="寻找", beat="交谈", threads=[c["scene"]]
            ),
            "character-simulator": dict(intent=wish[:160]),
            "scene-writer": dict(
                lines=[dict(speaker=c["actors"][0], text=line)],
                choices=["続ける", "帰る"] if c["ja"] else ["继续", "离开"],
                end=False,
            ),
            "canon-editor": dict(
                verdict=verdict, issues=[] if verdict == "accept" else ["重新核对前提"]
            ),
            "续写事件提取": dict(
                events=[
                    dict(
                        name=c["actors"][0],
                        kind="重要经历"
                        if scenario == "retention" and turn == 1
                        else "经历",
                        text=line[:40].strip(),
                        quote=line[:160],
                    )
                ]
            ),
            "presentation-director": dict(
                scene=c["scene"],
                mood="calm",
                cues=[
                    dict(
                        line=2 if scenario == "bad-stage" else 1,
                        expression="平静",
                        pause=150,
                    )
                ],
            ),
        }[role]

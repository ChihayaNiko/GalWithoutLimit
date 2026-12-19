"""Character tools use the same scene snapshot and authorization as Agent 1."""

import json

from .profiles import FIELDS


def history(db, scene, end, name):
    rows = db.execute(
        """
        SELECT a.facts FROM agent2_runs a JOIN blocks USING(scene,start)
        WHERE scene=? AND last<=? AND a.state='done' AND (a.person='' OR a.person=?)
        ORDER BY start DESC, a.person DESC""",
        (scene, end, name),
    )
    for (raw,) in rows:
        for fact in json.loads(raw):
            if fact["name"] == name:
                yield fact


def register(tool, db, scene, end, people):
    def check(name):
        if name not in people:
            raise ValueError("超出本次人物范围")

    def lines(name, query=""):
        check(name)
        rows = db.execute(
            """SELECT num,speaker,body FROM source_lines s
             WHERE scene=? AND num<=? AND speaker=?
             ORDER BY instr(body,?)>0 DESC, num DESC LIMIT 6""",
            (scene, end, name, query),
        )
        return [{"line": i, "speaker": w, "text": t[:140]} for i, w, t in rows]

    @tool("source.get_dialogues")
    async def dialogues(name: str):
        return lines(name)

    @tool("source.get_interactions")
    async def interactions(name: str, target: str):
        check(name)
        if not 0 < len(target) <= 60 or target == name:
            raise ValueError("对象无效")
        rows = db.execute(
            """SELECT num,speaker,body FROM source_lines s
          WHERE scene=? AND num<=? AND speaker IN (?,?) AND EXISTS (
          SELECT 1 FROM source_lines t WHERE t.scene=s.scene AND t.num BETWEEN s.num-1 AND s.num+1
          AND t.num<=? AND t.speaker IN (?,?) AND t.speaker<>s.speaker)
          ORDER BY num DESC LIMIT 6""",
            (scene, end, name, target, end, name, target),
        )
        return [{"line": i, "speaker": w, "text": t[:140]} for i, w, t in rows][::-1]

    @tool("profile.find_counterexamples")
    async def counter(name: str, query: str):
        """Search for an opposing behavior, then sample other distinct utterances."""
        check(name)
        # If the model supplied a trait description instead of an antonym,
        # sample earlier and later utterances instead of just the latest six.
        rows = db.execute(
            """SELECT num,speaker,body FROM source_lines
            WHERE scene=? AND num<=? AND speaker=? ORDER BY num""",
            (scene, end, name),
        ).fetchall()
        matches = [r for r in rows if query in r[2]]
        sample = [rows[i * (len(rows) - 1) // 5] for i in range(6)] if rows else []
        return [
            {"line": i, "speaker": w, "text": t[:140]}
            for i, w, t in list(dict.fromkeys(matches + sample))[:6]
        ]

    def records(name, section=None, field=None, latest=False):
        check(name)
        rows = []
        keys = set()
        for fact in history(db, scene, end, name):
            if (
                section
                and FIELDS.get(fact["field"]) != section
                and not (section == "认知边界" and fact["field"] == "认知观察")
            ):
                continue
            if field and fact["field"] != field:
                continue
            key = (fact["field"], fact.get("target", ""), fact.get("topic", ""))
            if latest and (key in keys or fact["status"] in ("candidate", "disputed")):
                continue
            keys.add(key)
            rows.append(fact)
            if len(rows) >= 6:
                break
        return rows

    @tool("profile.get")
    async def current(name: str):
        return records(name, latest=True)

    @tool("profile.get_history")
    async def past(name: str, field: str):
        return records(name, field=field)

    @tool("relationship.get_history")
    async def relationships(name: str):
        return records(name, section="人物关系")

    @tool("cognition.get_history")
    async def cognition(name: str):
        return records(name, section="认知边界")

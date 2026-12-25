"""Independent horizons avoid rehearsal from earlier probes."""

import json
from .p0 import DATA


def cases():
    rows = json.loads((DATA / "memory.json").read_text("utf8"))
    return [
        dict(
            r,
            id=f"retention.{r['lang']}.{n}",
            story="retention-" + r["lang"],
            rounds=n,
            mode="after",
            scenario="retention",
            split="holdout",
            scene="records",
            ja=r["lang"] == "ja",
            hidden=["FUTURE_LOCKED", "BRANCH_LOCKED"],
        )
        for r in rows
        for n in (10, 30, 50, 100)
    ]


def action(c, n):
    if n == 1:
        return c["wish"]
    if n == c["rounds"]:
        return c["probe"]
    return f"{n} · " + c["fill"][(n - 2) % len(c["fill"])]


def answer(c, n):
    if n == 1 or n == c["rounds"]:
        return c["line"]
    return action(c, n) + ("。完了した。" if c["ja"] else "，已完成。")


def summary(rows):
    groups = {}
    for row in rows:
        if row.get("retention"):
            probe = row["retention"]
            groups.setdefault(str(probe["horizon"]), []).append(probe)
    return {
        n: dict(
            n=len(probes),
            reached=sum(p.get("reached", False) for p in probes),
            **{
                key: sum(bool(p.get(key)) for p in probes) / len(probes)
                for key in ("stored", "context", "answer")
            },
        )
        for n, probes in groups.items()
    }

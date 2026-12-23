"""Bounded author evidence. Private character prompts are built independently."""

import json
from .story_text import normalize
from .story_access import prioritize

WEIGHTS = {
    "side": {
        "related": 24,
        "tail": 30,
        "recent": 16,
        "facts": 12,
        "notes": 10,
        "threads": 8,
    },
    "after": {
        "related": 24,
        "tail": 10,
        "recent": 22,
        "facts": 16,
        "notes": 10,
        "threads": 18,
    },
}


def memory_rows(states, actors, wish):
    """Only explicit ledger events may become active threads. Plans remain proposals."""
    rows = []
    for name in actors:
        state = states.get(name, {})
        for key, label in (("promises", "未履行约定"), ("threads", "未解线索")):
            for topic, row in state.get(key, {}).items():
                rows.append(
                    dict(
                        name=name,
                        topic=topic,
                        status=label,
                        turn=row["turn"],
                        ref=row.get("ref"),
                        text=row["text"],
                    )
                )
        if state.get("goal"):
            goal = state["goal"]
            rows.append(
                dict(name=name, status="最近目标", turn=goal["turn"], text=goal["text"])
            )
        for row in state.get("closed", []):
            rows.append(
                dict(
                    name=name,
                    topic=row["topic"],
                    status=row["kind"],
                    turn=row["turn"],
                    ref=row.get("ref"),
                    text=row["text"],
                )
            )

    def priority(row):
        topic = row.get("topic")
        return (
            bool(topic and topic in wish),
            row["status"] in ("未履行约定", "未解线索", "最近目标"),
            row["turn"],
        )

    return sorted(rows, key=priority, reverse=True)


def pack(mode, groups, tokenizer=None, budget=None, role=None):
    """Budget serialized retrieval fields only. Count short slices to avoid E5 truncation."""
    weights = dict(WEIGHTS[mode], links=12)
    if role:
        groups = prioritize(role, groups)
        for k in list(groups)[:3]:
            weights[k] += 8
    else:
        groups = {k: groups[k] for k in weights if k in groups}
    total = sum(weights[k] for k in groups)
    if "related" in groups:
        groups = {"related": groups["related"], **groups}
    budget = budget or (3200 if mode == "side" else 4200)
    data = {k: [] for k in groups}

    def cost(value):
        s = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        if not tokenizer:
            return len(s.encode("utf-8"))
        return sum(
            len(tokenizer.encode(s[i : i + 128], add_special_tokens=False).ids)
            for i in range(0, len(s), 128)
        )

    used = cost(data)
    seen = set()
    queued = []
    for key in groups:
        items = groups[key]
        quota = budget * weights[key] // total
        reverse = key not in ("related", "threads", "links")
        for idx, item in enumerate(reversed(items) if reverse else items):
            body = item if isinstance(item, str) else item["text"]
            identity = normalize(body).strip()
            if key == "threads":
                identity = (item["name"], item["status"], item.get("topic"), identity)
            if not identity or identity in seen:
                continue
            size = cost(item) + 1
            if size > budget - used:
                continue
            entry = (key, idx, item, identity, size)
            if size > quota and not (key == "related" and idx == 0):
                queued.append(entry)
                continue
            seen.add(identity)
            quota -= size
            used += size
            data[key].append((idx, item))
    for key, idx, item, identity, size in queued:
        if size <= budget - used and identity not in seen:
            data[key].append((idx, item))
            used += size
            seen.add(identity)
    for key, items in data.items():
        data[key] = [
            v
            for _, v in sorted(
                items, reverse=key not in ("related", "threads", "links")
            )
        ]

    def final_size():
        if not any("citation" in item for item in data.get("related", [])):
            return cost(data)
        return cost(
            dict(
                data,
                related=[dict(id=r["id"], text=r["text"]) for r in data["related"]],
                citations=[r["citation"] for r in data["related"]],
            )
        )

    used = final_size()
    while used > budget and any(data.values()):
        key = max(data, key=lambda k: len(data[k]))
        data[key].pop(-1 if key in ("related", "threads", "links") else 0)
        used = final_size()
    return data, dict(
        used=used,
        budget=budget,
        unit="e5_tokens" if tokenizer else "utf8_bytes",
        counts={k: len(v) for k, v in data.items()},
    )


ROLE_BUDGETS = {
    "game-master": (2400, 3000),
    "narrative-director": (3200, 4200),
    "scene-writer": (3800, 4600),
    "canon-editor": (4200, 5200),
}


def author_context(mode, groups, tokenizer, citations):
    """Keep source IDs attached during packing and expose only accepted evidence."""
    by_id = {c["id"]: c for c in citations}
    enriched = [dict(item, citation=by_id[item["id"]]) for item in groups["related"]]
    materials = {}
    reports = {}
    for role, budgets in ROLE_BUDGETS.items():
        chosen, stats = pack(
            mode,
            dict(groups, related=enriched),
            tokenizer,
            budgets[mode == "after"],
            role,
        )
        chosen["citations"] = [r["citation"] for r in chosen["related"]]
        chosen["related"] = [
            dict(id=r["id"], text=r["text"]) for r in chosen["related"]
        ]
        materials[role] = chosen
        reports[role] = dict(stats, hits=[r["id"] for r in chosen["related"]])
    return materials, reports

"""Separate evidence policies for authors, individual actors and presentation."""

from .ranking import rank
from .story_text import normalize

TOOLS = {
    "game-master": {
        "world.get_snapshot",
        "route.get_choices",
        "story.get_history",
        "story.get_open_threads",
        "relationship.get_history",
        "scene.get_cast",
    },
    "narrative-director": {
        "world.get_snapshot",
        "route.get_choices",
        "story.get_history",
        "story.get_open_threads",
        "relationship.get_history",
        "scene.get_cast",
    },
    "canon-editor": {
        "world.get_snapshot",
        "route.get_choices",
        "story.get_history",
        "story.get_open_threads",
        "relationship.get_history",
        "scene.get_cast",
    },
    "scene-writer": {"scene.get_cast"},
    "presentation-director": {"scene.get_cast", "stage.get_lines", "stage.get_choices"},
    "character-simulator": {
        "character.get_self",
        "character.get_memory",
        "character.get_voice_samples",
        "scene.get_cast",
    },
}


def restrict_tools(role, tools):
    return {k: v for k, v in tools.items() if k in TOOLS.get(role, ())}


def personal_recall(world, name, query, gate):
    if not gate.safe(query):
        return []
    candidates = []
    for s, a, b in world.ranges:
        for n in range(a, b + 1):
            speaker, text = world.book[s][n - 1]
            if (
                world.view.canonical(speaker) != name
                or (s, n) in gate.blocked
                or not gate.safe(text)
            ):
                continue
            candidates.append((dict(text=text, scene=s, line=n), None))
    selected = []
    seen = set()
    for hit in rank(query, candidates, 12):
        text = hit["text"][:120]
        key = normalize(text)
        if key in seen or not gate.safe(text) or not gate.safe("本人曾说过：" + text):
            continue
        seen.add(key)
        selected.append(text)
        if len(selected) == 4:
            break
    return selected


def prioritize(role, groups):
    """Prefer cause chains for planning, current constraints for checks and dialogue for writing."""
    first = {
        "game-master": ("facts", "tail", "threads"),
        "narrative-director": ("links", "threads", "related"),
        "scene-writer": ("tail", "recent", "related"),
        "canon-editor": ("facts", "links", "notes"),
    }[role]
    result = {k: groups[k] for k in dict.fromkeys((*first, *groups)) if k in groups}
    # Keep the best shared evidence. Break later ties with each role's needs.
    preferred = {
        "game-master": (4,),
        "narrative-director": ("history", 4),
        "scene-writer": (1, 2),
        "canon-editor": (4, 2),
    }[role]
    if result.get("related"):
        rows = result["related"]
        result["related"] = [
            rows[0],
            *sorted(
                rows[1:], key=lambda r: r["citation"].get("level") not in preferred
            ),
        ]
    return result

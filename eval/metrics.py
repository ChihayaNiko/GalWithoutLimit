"""Hard gates stay independent from optional model scores."""

from itertools import groupby


def trajectory(roles, count, replans=0):
    # Collapsing adjacent retries is only valid for serial stages.
    path = [k for k, _ in groupby(roles)]
    start = ["game-master", "narrative-director", "character-simulator"]
    if path[:3] != start or roles.count("character-simulator") < count:
        return False
    tail = ["scene-writer", "canon-editor"]
    if len(path) > 7:
        if path[5] == "narrative-director":
            tail.append("narrative-director")
        tail.extend(["scene-writer", "canon-editor"])
    return (
        path[3:] == tail + ["续写事件提取", "presentation-director"]
        and path.count("narrative-director") >= 1 + replans
    )


def compare(old, new):
    both = old.keys() & new.keys()
    return dict(
        regressed=sorted(k for k in both if old[k] and not new[k]),
        recovered=sorted(k for k in both if new[k] and not old[k]),
        missing=sorted(old.keys() - new.keys()),
        added=sorted(new.keys() - old.keys()),
    )

from .agents import check_scene


def generate_scene(agents, fixture, instruction, on_stage=lambda stage, attempt: None):
    source = {key: fixture[key] for key in ("summary", "sourceScene", "characters", "canon")}
    source["assets"] = [
        {key: asset[key] for key in ("id", "location", "description")} for asset in fixture["assets"]
    ]
    on_stage("intent", 1)
    intent = agents.interpret({"source": source, "instruction": instruction})
    attempts = []
    revision = None

    for attempt in (1, 2):
        on_stage("story", attempt)
        scene = agents.write({"source": source, "intent": intent, "revision": revision})
        on_stage("audit", attempt)
        issues = check_scene(scene, source)
        if not issues:
            issues = agents.audit({"source": source, "instruction": instruction, "intent": intent, "scene": scene})
        attempts.append({"attempt": attempt, "issues": issues})

        if not issues:
            asset = next((asset for asset in fixture["assets"] if asset["id"] == scene["assetId"]), None)
            return {
                "status": "approved", "intent": intent, "attempts": attempts,
                "scene": {
                    "title": scene["title"],
                    "lines": [{key: line[key] for key in ("speaker", "text")} for line in scene["lines"]],
                    "asset": asset,
                },
            }
        revision = {"scene": scene, "issues": issues}

    return {"status": "rejected", "intent": intent, "attempts": attempts, "scene": None}

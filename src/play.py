"""Browser play. Side stories live only in memory; after stories use revisioned Worlds."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from threading import Lock
from time import monotonic
from types import SimpleNamespace

from .deepseek import MODEL, DeepSeek
from .evolution import clean, extract_events, recall, replay, unlock
from .identity import confirmed_route
from .play_agents import run
from .profiles import Visibility, for_writer
from .rag import RagEngine
from .story_graph import traverse
from .story_access import personal_recall
from .story_context import author_context, memory_rows
from .world_snapshot import snapshot
from .world_state import collect, digest
from .worldlines import World

_sessions = {}
_guard = Lock()
_running = set()


def source(data, book, folder):
    if "world" in data:
        return World(folder / "worldlines.sqlite3", book, data)
    key, n = data.get("key"), data.get("n")
    if (
        not isinstance(key, str)
        or key not in book
        or type(n) != int
        or not 1 <= n <= len(book[key])
    ):
        raise ValueError("请先定位原作进度。")
    view = confirmed_route(book, key, n, data.get("route"))
    return SimpleNamespace(
        id="side",
        rev=0,
        key=key,
        end=n,
        first=1,
        book=book,
        view=view,
        ranges=view.ranges,
        visits=[dict(node="start") for _ in view.ranges],
        nodes={"start": {"facts": []}},
        graph={},
        facts=[],
        turns=[],
        ledger=[],
    )


def register(scope, w, revision):
    token = secrets.token_urlsafe(24)
    # Freeze the visited ranges and detach all extension history from the source save.
    w = copy(w)
    w.temporary = True
    w.turns = list(w.turns)
    w.ledger = list(w.ledger)
    with _guard:
        if len(_sessions) >= 64:
            raise ValueError("临时插曲过多，请关闭闲置插曲。")
        _sessions[token] = SimpleNamespace(
            scope=scope, world=w, rev=revision, expires=monotonic() + 7200
        )
    return dict(session=token, revision=revision)


def handle(data, book, knowledge, folder, index, api_key, game=None, *, client=None):
    action = data["action"]
    scope = str(folder.resolve())
    now = monotonic()
    with _guard:
        for token, item in list(_sessions.items()):
            if item.expires < now and token not in _running:
                del _sessions[token]
    if action in ("gwl-preview", "gwl-import"):
        from .gwl import restore

        result, temporary = restore(data, book, folder)
        if temporary is None:
            if (
                action == "gwl-import"
                and result.get("ref")
                and hasattr(index, "queue_history")
            ):
                index.queue_history()
            return result
        result["ref"] = register(scope, temporary, len(result["turns"]))
        return result
    if action == "play-start":
        w = source(data, book, folder)
        if not w.view.cast:
            raise ValueError("当前还没有已出场的人物，请选择稍后的节点。")
        return register(scope, w, 0)
    token = data.get("session")
    if "session" in data and (not clean(token) or "world" in data):
        raise ValueError("插曲引用无效。")
    key = token or (scope, str(data.get("world")))
    media = action in ("play-media", "play-asset", "play-voice", "play-image")
    with _guard:
        if not media and key in _running:
            raise ValueError("此存档正在生成，请稍候。")
        session = _sessions.get(token)
        if token and (
            not session
            or session.scope != scope
            or type(data.get("revision")) != int
            or session.rev != data["revision"]
        ):
            raise ValueError("插曲已结束或版本已变化。")
        if action == "play-close":
            if session:
                del _sessions[token]
            return {}
        if (
            not media
            and action != "gwl-export"
            and (action != "play-turn" or data.get("send") is not True or not api_key)
        ):
            raise ValueError("请配置 DeepSeek 并确认发送本轮资料。")
        if not media:
            _running.add(key)
        elif session:
            w = copy(session.world)
            w.turns = list(w.turns)
    if media:
        from .stage_media import handle as stage_media

        if not session:
            if "world" not in data:
                raise ValueError("请指定插曲或后日谈")
            w = source(data, book, folder)
            if not w.graph.get("epilogue"):
                raise ValueError("请选择后日谈")
        return stage_media(game, w, data, data["revision"] if session else len(w.turns))
    try:
        receipt = None
        if action == "play-turn" and not session and "requestId" in data:
            from .storage import retry

            receipt, previous = retry(folder, data)
            if previous:
                return previous
        if action == "gwl-export" and not session and "world" in data:
            from .gwl import rescue

            return rescue(data, folder, book, game)
        if session:
            w = session.world
            mode = "side"
        else:
            w = source(data, book, folder)
            if not w.graph.get("epilogue"):
                raise ValueError("请从指定结局建立后日谈。")
            mode = "after"
        if action == "gwl-export":
            from .gwl import export

            return export(data, w, mode, session.rev if session else len(w.turns), game)
        if w.turns and w.turns[-1].get("end") and (not session or session.rev):
            raise ValueError("本段故事已结束，可另开插曲或从历史分支。")
        if client is None:
            client = DeepSeek(api_key)
        turn = generate(w, knowledge, mode, data, client, index)
        if session:
            with _guard:
                w.turns.append(turn)
                w.ledger.append(turn["events"])
                session.rev += 1
                session.expires = monotonic() + 7200
                ref = dict(session=token, revision=session.rev)
        else:
            # Revision-checked append remains the only write to persistent play history.
            ref = w.append(dict(turn=turn), index, receipt=receipt)
        return dict(turn=turn, ref=ref)
    finally:
        with _guard:
            _running.discard(key)


def personal(w, knowledge, name, actors, wish, state):
    profile = knowledge.profile(w.key, w.end, name, w.view, w.book)
    gate = Visibility(profile, name, w.view.canonical)
    if isinstance(w, World):
        w.restrict(name, gate)
    unlock(gate, name, (state or {}).get("memory", []))
    card = for_writer(profile, name, w.view.canonical, wish, actors, 650, gate)
    if isinstance(w, World):
        card = w.personal(name, wish, gate) + "\n" + card
    samples = [
        t[:80]
        for s, a, b in w.ranges
        for i, (speaker, t) in enumerate(w.book[s][a - 1 : b], a)
        if w.view.canonical(speaker) == name
        and (s, i) not in gate.blocked
        and gate.safe(t)
    ][-8:]
    memories = [s for s in recall(state, wish).splitlines() if gate.safe(s)]
    memories.extend("本人曾说过：" + s for s in personal_recall(w, name, wish, gate))
    return dict(name=name, profile=card, voice=samples, memory=memories), gate


def validate_draft(draft, gates):
    lines = draft["lines"]
    choices = draft["choices"]
    if (
        sum(len(x["text"]) + len(x["speaker"]) + 1 for x in lines) > 2400
        or (draft["end"] and choices)
        or (not draft["end"] and len(choices) < 2)
        or len({c.strip() for c in choices}) != len(choices)
    ):
        raise ValueError("对白长度或选项无效。")
    if any(not gate.safe(choice) for gate in gates.values() for choice in choices):
        raise ValueError("选项可能泄露未获悉信息，本轮未入档。")
    spoken = {}
    for line in lines:
        speaker = line["speaker"]
        spoken[speaker] = spoken.get(speaker, "") + line["text"]
        if speaker != "旁白" and (
            speaker not in gates or not gates[speaker].safe(spoken[speaker])
        ):
            raise ValueError("出现未授权的发言者或角色未知信息。")


def generate(w, knowledge, mode, data, client, index=None):
    actors, wish = data.get("actors"), data.get("wish")
    brief = data.get("brief", "")
    if (
        not isinstance(actors, list)
        or not 1 <= len(actors) <= 3
        or any(not isinstance(a, str) or a not in w.view.cast for a in actors)
        or len(set(actors)) != len(actors)
        or not clean(wish, 500)
        or not isinstance(brief, str)
        or len(brief) > 1600
    ):
        raise ValueError("请指定 1–3 位已出场人物和本轮行动（最多 500 字）。")
    trace = []
    groups = collect(w, knowledge, people=actors)
    rows = [r for group in groups for r in group]
    snap = snapshot(w, rows, [], mode)
    recent = w.turns[-1] if w.turns else {}
    previous = recent.get("plan", {}) if recent.get("mode") == mode else {}
    states = (w.replay(wish) if isinstance(w, World) else replay(w.ledger, wish))[
        "states"
    ]
    history = [p for turn in w.turns[-20:] for p in turn["paragraphs"]]
    current = {r["id"] for r in snap["current"]}
    visible = [
        r
        for r in rows
        if (r.get("origin") != "graph" or r["id"] in current)
        and ("known" not in r or set(actors).issubset(map(w.view.canonical, r["known"])))
    ]
    notes = [r for r in visible if r.get("origin") == "agent1"]
    facts = [r for r in visible if r["id"] in current]
    tail = [dict(row, text=row["text"][-450:]) for row in snap["tail"]]
    memories = memory_rows(states, actors, wish)
    related, retrieval = RagEngine(index).for_play(
        w, wish, actors, visible, mode, memories
    )
    links = traverse(visible, w.ranges, actors, wish)
    retrieval["graph"] = [{k: r[k] for k in ("type", "refs", "hops")} for r in links]
    materials, reports = author_context(
        mode,
        dict(
            related=related,
            threads=memories,
            links=links,
            tail=tail,
            facts=facts,
            notes=notes[-40:],
            recent=history,
        ),
        getattr(getattr(index, "encoder", None), "tokenizer", None),
        retrieval["citations"],
    )
    retained = {k for report in reports.values() for k in report["hits"]}
    citations = [c for c in retrieval["citations"] if c["id"] in retained]
    retrieval.update(
        roles=reports,
        citations=citations,
        hits=[c["id"] for c in citations],
        levels=[c["level"] for c in citations],
    )
    closed = {
        m["topic"]
        for m in memories
        if m.get("topic") and m["status"] not in ("未履行约定", "未解线索")
    }
    closed.difference_update(
        m.get("topic") for m in memories if m["status"] in ("未履行约定", "未解线索")
    )
    previous = (
        dict(
            previous,
            threads=[t for t in previous.get("threads", []) if t not in closed],
        )
        if previous
        else {}
    )
    base = dict(
        mode=mode,
        范围="临时插曲，只处理当下情境"
        if mode == "side"
        else "结局后日谈，延续长期目标",
        actors=actors,
        player=wish,
        brief=brief,
        previous=previous,
    )
    tools = {
        "world.get_snapshot": notes[-24:] + facts[-12:] + links,
        "route.get_choices": [
            r["text"] for r in snap["timeline"] if r["kind"] == "选择"
        ],
        "story.get_history": history,
        "story.get_open_threads": [
            dict(proposal=t) for t in previous.get("threads", [])
        ]
        + [
            m
            for m in reversed(memories)
            if m["status"] in ("未履行约定", "未解线索", "最近目标")
        ],
        "relationship.get_history": [r for r in visible if r["kind"] == "关系"],
        "scene.get_cast": actors,
    }

    def agent(role, context, scope=tools):
        if role in materials:
            context = dict(context, **materials[role])
        return run(client, role, context, scope, trace)

    ruling = agent("game-master", base)
    trace[0]["retrieval"] = retrieval
    if ruling["action"] != "allow":
        raise ValueError("本轮未执行：" + ruling["reason"])
    base["attempt"] = ruling["intent"]
    plan = agent("narrative-director", base)
    cards, gates, plans = {}, {}, {}

    def simulate(name):
        actor_trace = []
        card, gate = personal(w, knowledge, name, actors, wish, states.get(name))
        private = {
            "character.get_self": [card["profile"]],
            "character.get_memory": card["memory"],
            "character.get_voice_samples": card["voice"],
            "scene.get_cast": actors,
        }
        intent = run(
            client,
            "character-simulator",
            dict(
                self=card,
                cast=actors,
                attempt=wish if gate.safe(wish) else "按当前可知信息行动",
            ),
            private,
            actor_trace,
        )["intent"]
        if not gate.safe(intent):
            raise ValueError("人物意向含未获悉信息，未入档。")
        return name, card, gate, intent, actor_trace

    with ThreadPoolExecutor(max_workers=len(actors)) as pool:
        for name, card, gate, intent, actor_trace in pool.map(simulate, actors):
            cards[name], gates[name], plans[name] = card, gate, intent
            trace.extend(actor_trace)
    feedback = []
    previous_draft = None
    for attempt in range(2):
        draft = agent(
            "scene-writer",
            dict(
                **base,
                plan=plan,
                characters=cards,
                intentions=plans,
                corrections=feedback,
                previous_draft=previous_draft,
            ),
            {"scene.get_cast": actors},
        )
        validate_draft(draft, gates)
        review = agent(
            "canon-editor",
            dict(
                **base,
                draft=draft,
                plan=plan,
                characters=cards,
                intentions=plans,
                restrictions={a: sorted(g.phrases)[:15] for a, g in gates.items()},
            ),
        )
        trace[-1]["verdict"] = review["verdict"]
        if review["verdict"] == "accept" and not review["issues"]:
            break
        if attempt or not review["issues"]:
            raise ValueError("场景未通过审查，本轮未入档。可调整行动后重试。")
        feedback = review["issues"]
        previous_draft = draft
        if review["verdict"] == "replan":
            plan = agent("narrative-director", dict(**base, corrections=feedback))
    lines = draft["lines"]
    paragraphs = [x["speaker"] + "：" + x["text"] for x in lines]
    events = extract_events(paragraphs, actors, states, client)
    for e in events:
        gate = gates[e["name"]]
        unlock(gate, e["name"], [e])
        if not gate.safe(e["text"] + e.get("topic", "")):
            raise ValueError("新记忆涉及人物未知信息。")
    if isinstance(w, World):
        w.replay(extra=events)
    else:
        replay([*w.ledger, events])
    stage = agent(
        "presentation-director",
        draft,
        {
            "scene.get_cast": actors,
            "stage.get_lines": lines,
            "stage.get_choices": draft["choices"],
        },
    )
    if [c["line"] for c in stage["cues"]] != list(range(1, len(lines) + 1)):
        raise ValueError("演出未逐行覆盖已审对白，本轮未入档。")
    turn = dict(
        **draft,
        paragraphs=paragraphs,
        events=events,
        actors=actors,
        wish=wish,
        plans="\n".join(f"{k}：{v}" for k, v in plans.items()),
        plan=plan,
        presentation=stage,
        mode=mode,
        trace=trace,
        model=MODEL,
        source=digest(rows),
    )
    if wish in recent.get("choices", []):
        turn["selected"] = wish
    return turn

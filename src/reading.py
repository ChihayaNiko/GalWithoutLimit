"""Hybrid prose notebook. Keep whole-book analysis separate from scene context."""

import json
import re
from collections import deque
from functools import lru_cache
from pathlib import Path

from .identity import Perspective
from .profiles import Visibility, for_writer, consensus
from .local_qwen import MODEL, ask

RUN = Path(__file__).resolve().parents[1] / "runs"


@lru_cache(maxsize=1)
def library():
    if not (RUN / "senren.json").exists():
        return {}
    book = json.loads((RUN / "senren.json").read_text(encoding="utf8"))
    return {
        f'{name[:4].rstrip("・")}/{i+1}': scene["lines"]
        for name, chapter in book.items()
        for i, scene in enumerate(chapter["scenes"])
        if scene["lines"]
    }


def normalize(text):
    return re.sub(r"\W+", "", text)


def locate(book, timeline):
    rows = [
        normalize(r["text"])
        for r in timeline
        if r.get("kind") in ("dialogue", "narration")
    ]
    rows = [r for r in rows if len(r) >= 4][-3:]
    if not rows:
        raise ValueError("没有足够的对白。")
    hits = []
    for key, lines in book.items():
        texts = [normalize(t) for _, t in lines]
        for j, t in enumerate(texts):
            if rows[-1] == t and texts[max(0, j + 1 - len(rows)) : j + 1] == rows:
                hits.append((key, j + 1))
    if len(hits) != 1:
        raise ValueError("无法唯一定位，请手动选择场景和行号。")
    return hits[0]


def sample_lines(who, lines):
    samples = [f"{i} {t[:75]}" for i, (w, t) in enumerate(lines, 1) if w == who]
    if not samples:
        return []
    return [
        samples[i * len(samples) // min(20, len(samples))]
        for i in range(min(20, len(samples)))
    ]


def profile(who, lines):
    picked = sample_lines(who, lines)
    if not picked:
        return ""
    if len(picked) < 5:
        return f"仅有{len(picked)}句，暂不推断稳定性格。最近用语：" + " / ".join(
            picked[-3:]
        )
    result = ask(
        f"根据{who}的台词，概括说话习惯和可能的性格，证据不足时只描述语气。直接写一段80字的概括，不分条，不列行号。\n"
        + "\n".join(picked),
        220,
    )
    end = result.rfind("。")
    return result[: end + 1] if end > 0 else result


def handle(data, api_key=""):
    from .continuation import DEMO, OPENING, write

    from .story_index import index

    from .game_library import catalog

    action = data.get("action")
    if action == "pick":
        return dict(game=catalog.choose(data.get("mode")))
    if action == "games":
        games = {g.id: g.title for g in list(catalog.games.values())}
        return dict(
            games={
                **({"": "千恋＊万花"} if library() else {}),
                **games,
                **({} if library() else {"": "原创示例"}),
            }
        )
    game_id = data.get("game", "")
    if not isinstance(game_id, str) or (game_id and game_id not in catalog.games):
        raise ValueError("请重新选择游戏")
    game = catalog.games.get(game_id)
    from .knowledge import legacy

    knowledge = game.knowledge if game else legacy
    if action == "evolution":
        from .evolution import replay

        return replay(data.get("ledger", []), data.get("wish", ""))
    if action == "knowledge-toggle":
        if type(data.get("enabled")) is not bool:
            raise ValueError("请指定分析开关")
        knowledge.toggle(data["enabled"])
        return knowledge.status()
    if game:
        index = game.index
        if action == "rescan":
            game.update()
        if action in ("status", "rescan"):
            if type(data.get("enabled")) is bool:
                game.toggle(data["enabled"])
            return dict(**game.status(), knowledge=knowledge.status())
    if data.get("action") == "status":
        from .live_reader import watcher

        if type(data.get("enabled")) is bool:
            watcher.toggle(data["enabled"])
        if not library():
            return dict(
                phase="欢迎使用", stage="请添加游戏", count=0, total=0, live=False
            )
        return dict(**watcher.status(), **index.state, knowledge=knowledge.status())
    if data.get("action") == "write":
        return write(data, api_key)
    book = game.book.copy() if game else {**library(), DEMO: OPENING}
    if "timeline" in data:
        rows = data["timeline"]
        if not isinstance(rows, list) or not all(
            isinstance(r, dict) and isinstance(r.get("text"), str) for r in rows
        ):
            raise ValueError("需要观察器的 timeline.json。")
        key, n = locate(book, rows)
        return dict(key=key, n=n)
    if "key" not in data:
        return dict(
            title=game.title if game else "千恋＊万花",
            model=MODEL,
            demo=DEMO,
            cloud=bool(api_key),
            scenes={k: len(v) for k, v in book.items()},
        )
    key, n = data["key"], data.get("n")
    if (
        not isinstance(key, str)
        or key not in book
        or type(n) != int
        or not 1 <= n <= len(book[key])
    ):
        raise ValueError("场景或行号无效。")
    if action == "search":
        query = data.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise ValueError("请输入 1–200 字检索内容。")
        if not game and key == DEMO:
            raise ValueError("请先选择已建库的游戏。")
        if not index.ready:
            raise ValueError("向量索引尚未就绪。")
        return dict(evidence=index.search(key, n, query.strip()))
    if action == "knowledge":
        knowledge.priority = key
        return dict(notes=knowledge.read(key, n) if key != DEMO else [])
    if key != DEMO:
        knowledge.priority = key
    lines = book[key][:n]
    context = "\n".join(f"{w}：{t}" for w, t in lines[-12:])[-1100:]
    route = data.get("route")
    if route and (
        key == DEMO
        or (
            isinstance(route, dict)
            and isinstance(route.get("scenes"), list)
            and DEMO in route["scenes"]
        )
    ):
        raise ValueError("试玩场景不能加入游戏路线。")
    view = Perspective(book, key, n, route)
    cast = view.cast
    if action not in ("analyze", "profile", "decide", "review") and "wish" not in data:
        return dict(context=context, cast=cast)
    who = data.get("who")
    if not isinstance(who, str) or view.canonical(who) not in (cast or ["旁白"]):
        raise ValueError("请选择当前进度已出现的人物。")
    who = view.canonical(who)
    if action in ("decide", "review"):
        from .evolution import process

        return process(data, view, book, knowledge, key == DEMO, who)
    dossier = knowledge.profile(key, n, who, view, book) if key != DEMO else {}
    if action == "profile":
        return dict(
            profile=dossier,
            traits=consensus(dossier),
            path=view.path,
            visible=for_writer(dossier, who, view.canonical),
        )
    # Only the character's own utterances cross into this prompt. Search results,
    # narration, raw notes and other speakers remain in the author's local view.
    visibility = Visibility(dossier, who, view.canonical)
    own = deque(maxlen=12)
    for scene, end in view.path:
        for i, (w, t) in enumerate(book[scene][:end], 1):
            if (
                view.canonical(w) == who
                and (scene, i) not in visibility.blocked
                and visibility.safe(t)
                and who != "旁白"
            ):
                own.append((scene, i, t))
    recent = list(own)
    evidence = [dict(scene=s, first=i, last=i, text=t) for s, i, t in recent]
    samples = "\n".join(t[:90] for _, _, t in recent)
    wish = data.get("wish", "")
    query = (wish[:500] if isinstance(wish, str) else "") + samples[-350:]
    active = {view.canonical(w) for w, _ in lines[-12:]}
    memory = for_writer(dossier, who, view.canonical, query, active, 1800)
    if not samples and not memory:
        return dict(
            brief="当前没有可确认的人物视角信息，请手动补充已知前情。",
            model=MODEL,
            evidence=[],
        )
    brief = ask(
        f"为续写者整理{who}的中文人物视角笔记。仅据本人台词和可见档案提炼语气、称呼、稳定人格、关系与未完成约定，保留与当前情境相关的多条记忆。"
        "少于五句且没有稳定证据时只描述语气。区分推测和事实，不猜测他人心理、秘密、场景或未来。以本人可确认的最后行动收尾。限360字。"
        f"\n可见档案：{memory}\n本人台词（按剧情顺序）：{samples}",
        650,
    )
    if not visibility.safe(brief):
        raise ValueError("摘要含角色不可见的信息，请重新分析。")
    return dict(brief=brief, model=MODEL, evidence=evidence, memory=memory)


if __name__ == "__main__":
    lines = [row for scene in library().values() for row in scene]
    result = {}
    for name in "芳乃 茉子 丛雨 蕾娜 小春 芦花 将臣".split():
        result[name] = dict(
            model=MODEL,
            count=sum(w == name for w, _ in lines),
            questions=sum(w == name and "？" in t for w, t in lines),
            exclamations=sum(w == name and "！" in t for w, t in lines),
            samples=sample_lines(name, lines),
            analysis=profile(name, lines),
        )
        (RUN / "profiles-qwen35.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print(name, flush=True)

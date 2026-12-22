"""GWL v1 portable story and private save codec. Never execute package content."""

import json
import re
import unicodedata

from .evolution import event, replay
from pathlib import Path
from functools import lru_cache
from .worldlines import World, digest, dump, validate

ROOT = Path(__file__).resolve().parents[1] / "agents" / "package-manager"
POLICY = json.loads((ROOT / "agent.json").read_text("utf8"))
LIMIT = POLICY["limits"]["save"]


@lru_cache(maxsize=1)
def validators():
    from jsonschema import Draft202012Validator

    # Freeze the wire format independently of changes to live generation prompts.
    defs = json.loads((ROOT / "v1.schema.json").read_text("utf8"))["$defs"]
    return {role: Draft202012Validator(value) for role, value in defs.items()}


FIELDS = "actors lines choices end presentation wish plan plans events mode".split()


def check(ok, message="GWL 文件格式不正确或含不支持的字段。"):
    if not ok:
        raise ValueError(message)


def shape(item, keys):
    check(isinstance(item, dict) and set(item) == set(keys.split()))


def unique(pairs):
    result = dict(pairs)
    check(len(result) == len(pairs), "GWL 文件有重复字段。")
    return result


def text(s, limit, public=False):
    check(isinstance(s, str) and 0 < len(s) <= limit and s.strip())
    if public:
        check(
            not any(unicodedata.category(c).startswith("C") for c in s)
            and not re.search(
                r"[<>]|(?:data|javascript|https?|file)\s*:|[a-z0-9+/]{100}", s, re.I
            ),
            "分享版不支持链接、标记、换行或编码素材。",
        )


def read(content):
    try:
        check(
            isinstance(content, str) and len(content.encode()) <= LIMIT,
            "GWL 文件超过 4 MiB。",
        )
        obj = json.loads(content, object_pairs_hook=unique)
        shape(obj, "format version kind title mode source turns cursor")
        check(
            obj["format"] == "gwl"
            and type(obj["version"]) is int
            and obj["version"] == 1,
            "仅支持 GWL v1。",
        )
        check(obj["kind"] in ("story", "save") and obj["mode"] in ("side", "after"))
        public = obj["kind"] == "story"
        text(obj["title"], 80, public)
        # Check decoded text too, including escaped JSON strings.
        decoded = dump(obj)
        decoded.encode()
        check(
            not re.search(
                r"(?:data|javascript|file)\s*:|[A-Za-z0-9+/]{256}", decoded, re.I
            ),
            "文件不能包含嵌入素材或脚本地址。",
        )
        raw = obj["turns"]
        check(isinstance(raw, list) and 1 <= len(raw) <= POLICY["limits"]["turns"])
        if public:
            check(
                len(content.encode()) <= POLICY["limits"]["story"], "分享版最多 1 MiB。"
            )
            shape(obj["source"], "scene summary")
            text(obj["source"]["scene"], 160, True)
            text(obj["source"]["summary"], 500, True)
            for line in raw:
                shape(line, "speaker text")
                text(line["speaker"], 40, True)
                text(line["text"], 2000, True)
            cues = [
                dict(line=i, expression="", pause=0) for i in range(1, len(raw) + 1)
            ]
            turns = [
                dict(
                    lines=raw,
                    choices=[],
                    end=True,
                    presentation=dict(
                        scene=obj["source"]["scene"], mood="calm", cues=cues
                    ),
                )
            ]
        else:
            turns = unpack(raw, obj["mode"])
            route(obj["source"])
        check(
            type(obj["cursor"]) is int
            and 0 <= obj["cursor"] < sum(len(t["lines"]) for t in turns)
        )
        return obj, turns
    except (
        KeyError,
        TypeError,
        IndexError,
        UnicodeError,
        RecursionError,
        json.JSONDecodeError,
        OverflowError,
    ) as e:
        raise ValueError("无法解析 GWL，请选择完整的 UTF-8 文件。") from e


def unpack(raw, mode):
    turns = []
    for i, t in enumerate(raw):
        shape(t, " ".join(FIELDS))
        check(t["mode"] == mode and (i == len(raw) - 1 or not t["end"]))
        actors = t["actors"]
        check(isinstance(actors, list) and 1 <= len(actors) <= 3)
        for name in actors:
            text(name, 100)
        check(len(set(actors)) == len(actors))
        text(t["wish"], 500)
        text(t["plans"], 4000)
        for role, obj in (
            ("scene-writer", {k: t[k] for k in ("lines", "choices", "end")}),
            ("presentation-director", t["presentation"]),
            ("narrative-director", t["plan"]),
        ):
            check(validators()[role].is_valid(obj), "回合内容或演出指令不符合 GWL v1。")
        check(all(row["speaker"] in actors + ["旁白"] for row in t["lines"]))
        check(
            len(set(t["choices"])) == len(t["choices"])
            and (not t["choices"] if t["end"] else len(t["choices"]) >= 2)
        )
        cues = t["presentation"]["cues"]
        check(
            len(cues) == len(t["lines"])
            and all(
                type(c["line"]) is int and c["line"] == n and type(c["pause"]) is int
                for n, c in enumerate(cues, 1)
            )
        )
        paragraphs = [x["speaker"] + "：" + x["text"] for x in t["lines"]]
        check(isinstance(t["events"], list) and len(t["events"]) <= 20)
        for e in t["events"]:
            canonical = event(e, actors, paragraphs)
            if "confirmation" in e:
                at = canonical["ref"]
                check(canonical["kind"] == "约定" and at < len(paragraphs))
                canonical.update(confirmation=paragraphs[at], confirmationRef=at + 1)
            check(canonical == e, "人物记忆与剧情引文不符。")
        turn = dict(t, paragraphs=paragraphs)
        if turns and t["wish"] in turns[-1]["choices"]:
            turn["selected"] = t["wish"]
        turns.append(turn)
    replay([t["events"] for t in turns])
    return turns


def route(source):
    shape(source, "ranges aliases history")
    ranges, aliases = source["ranges"], source["aliases"]
    check(
        isinstance(ranges, list)
        and 1 <= len(ranges) <= 512
        and isinstance(aliases, dict)
        and len(aliases) <= 2000
    )
    for a, b in aliases.items():
        text(a, 100)
        text(b, 100)
    total = 0
    for r in ranges:
        shape(r, "scene first last digest facts label")
        text(r["scene"], 512)
        text(r["label"], 160)
        check(re.fullmatch("[0-9a-f]{64}", r["digest"]))
        check(
            type(r["first"]) is int
            and type(r["last"]) is int
            and 1 <= r["first"] <= r["last"]
        )
        total += r["last"] - r["first"] + 1
        check(total <= 1000000 and isinstance(r["facts"], list))
        for f in r["facts"]:
            shape(f, "line text known pair" if "pair" in f else "line text known")
    h = source["history"]
    check(isinstance(h, list) and len(h) <= 2000)
    if h:
        unpack(h, "after")


def portable(turn):
    check(all(k in turn for k in FIELDS), "当前存档含旧版编辑器回合，暂不能无损迁移。")
    return {k: turn[k] for k in FIELDS}


def export(data, w, mode, count):
    check(count > 0, "请先完成一轮剧情。")
    turns = w.turns[-count:]
    kind = data.get("kind")
    check(kind in ("story", "save"))
    title = data.get("title")
    if kind == "story":
        check(all("lines" in t for t in turns), "请使用新版播放器生成的剧情。")
        source = dict(
            scene=turns[0]["presentation"]["scene"],
            summary=data.get("summary") or title,
        )
        raw = [
            dict(speaker=line["speaker"], text=" ".join(line["text"].splitlines()))
            for t in turns
            for line in t["lines"]
        ]
    else:
        ranges = []
        for (scene, first, last), visit in zip(w.ranges, w.visits):
            r = dict(scene=scene, first=first, last=last)
            facts = w.nodes[visit["node"]]["facts"]
            ranges.append(
                dict(
                    r,
                    digest=digest(w.book, r),
                    label=visit.get("label", "起点"),
                    facts=[
                        {k: f[k] for k in ("line", "text", "known", "pair") if k in f}
                        for f in facts
                        if first <= f["line"] <= last
                    ],
                )
            )
        source = dict(
            ranges=ranges,
            aliases={a: b for a, b in w.view.names.items() if a != b},
            history=[portable(t) for t in w.turns[:-count]],
        )
        raw = [portable(t) for t in turns]
    obj = dict(
        format="gwl",
        version=1,
        kind=kind,
        mode=mode,
        title=title,
        source=source,
        turns=raw,
        cursor=0 if kind == "story" else data.get("cursor"),
    )
    content = dump(obj)
    read(content)
    return dict(content=content)


def project(obj, turns, book):
    src = obj["source"]
    check(not src["history"] or obj["mode"] == "side")
    nodes = {}
    items = []
    for i, r in enumerate(src["ranges"]):
        check(
            r["scene"] in book
            and r["last"] <= len(book[r["scene"]])
            and digest(book, r) == r["digest"],
            "当前游戏的已读剧本与文件不匹配，可只读回放。",
        )
        key = str(i)
        nodes[key] = {k: r[k] for k in ("scene", "first", "last", "facts")}
        item = dict(node=key, end=r["last"])
        if i:
            edge = dict(id=f"path-{i}", label=r["label"], to=key)
            nodes[str(i - 1)]["next"] = [edge]
            item.update(edge=edge["id"], label=edge["label"])
        items.append(item)
    graph = dict(start="0", nodes=nodes, aliases=src["aliases"])
    validate(graph, book)
    history = unpack(src["history"], "after")
    items.extend(dict(turn=t) for t in history + turns)
    w = World.preview(book, graph, items)
    check(
        all(set(t["actors"]).issubset(w.view.cast) for t in w.turns),
        "人物名单与本地路线不匹配。",
    )
    return w


def restore(data, book, folder):
    obj, turns = read(data.get("content"))
    result = {k: obj[k] for k in ("mode", "kind", "title", "cursor")}
    result.update(turns=turns, compatible=False, actors=turns[-1].get("actors", []))
    preview = data["action"] == "gwl-preview"
    if obj["kind"] == "story":
        result["summary"] = obj["source"]["summary"]
        check(preview, "分享剧情仅供回放。")
        return result, None
    try:
        w = project(obj, turns, book)
    except ValueError as exc:
        if not preview:
            raise
        return dict(result, reason=str(exc)), None
    result.update(compatible=True)
    if preview:
        return result, None
    if obj["mode"] == "side":
        return result, w
    request = dict(
        action="world-create", name=("导入 · " + obj["title"])[:60], graph=w.graph
    )
    folder.mkdir(parents=True, exist_ok=True)
    store = World(folder / "worldlines.sqlite3", book, request)
    ending = dict(title=obj["title"], tail="", points=[])
    result["ref"] = store.manage(request, ending=ending, imported_turns=turns)
    return result, None

"""GWL v1 stories and v1/v2 private saves. Never execute package content."""

import base64
import binascii
import gzip
import json
import re
import sqlite3
import unicodedata
import zlib
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from .evolution import event, replay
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


def maximum(label, actual, limit):
    if actual > limit:
        raise ValueError(f"GWL {label}超限，实际 {actual}，上限 {limit}。")


def text(s, limit, public=False, label="文本"):
    check(isinstance(s, str) and s.strip())
    maximum(label + "字符数", len(s), limit)
    if public:
        check(
            not any(unicodedata.category(c).startswith("C") for c in s)
            and not re.search(
                r"[<>]|(?:data|javascript|https?|file)\s*:|[a-z0-9+/]{100}", s, re.I
            ),
            "分享版不支持链接、标记、换行或编码素材。",
        )


def file_content(data, *, magic=b"", expanded=LIMIT):
    """Decode binary browser uploads while keeping the v1 text API intact."""
    if "file" not in data:
        return data.get("content")
    encoded = data["file"]
    check(isinstance(encoded, str) and "content" not in data)
    try:
        blob = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("GWL 文件传输编码无效。") from exc
    maximum("文件字节数", len(blob), LIMIT)
    if magic:
        check(blob.startswith(magic + b"\x1f\x8b"))
        blob = blob[len(magic):]
    if blob.startswith(b"\x1f\x8b"):
        # One GZIP member only. Stop before materializing an oversized payload.
        stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            blob = stream.decompress(blob, expanded + 1)
        except zlib.error as exc:
            raise ValueError("GZIP 文件损坏或校验失败。") from exc
        check(len(blob) <= expanded,
              f"GWL 解压字节数超限，实际至少 {len(blob)}，上限 {expanded}。")
        check(stream.eof and not stream.unused_data,
              "GZIP 文件不完整或包含多余数据。")
    try:
        return blob.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("GWL 内容必须是 UTF-8 文本。") from exc


def read(content):
    try:
        check(isinstance(content, str))
        size = len(content.encode())
        maximum("文件字节数", size, LIMIT)
        obj = json.loads(content, object_pairs_hook=unique)
        extended = isinstance(obj, dict) and obj.get("version") in (2, 3)
        shape(obj, "format version kind title mode source turns cursor" + (" media" if extended else ""))
        check(
            obj["format"] == "gwl"
            and type(obj["version"]) is int
            and (obj["version"] == 1 or (extended and obj["kind"] == "save")),
            "仅支持 GWL v1 和含素材映射的 v2/v3 私人存档。",
        )
        check(obj["kind"] in ("story", "save") and obj["mode"] in ("side", "after"))
        public = obj["kind"] == "story"
        if public:
            maximum("分享版文件字节数", size, POLICY["limits"]["story"])
        text(obj["title"], 80, public, "标题")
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
        check(isinstance(raw, list) and raw)
        maximum("分享版句数" if public else "私人版回合数", len(raw), POLICY["limits"]["turns"])
        if public:
            shape(obj["source"], "scene summary")
            text(obj["source"]["scene"], 160, True, "场景")
            text(obj["source"]["summary"], 500, True, "简介")
            for line in raw:
                shape(line, "speaker text")
                text(line["speaker"], 40, True, "说话人")
                text(line["text"], 2000, True, "对白")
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
            if extended:
                from . import gwl_media
                gwl_media.unpack(obj["media"], turns, obj["version"])
        check(type(obj["cursor"]) is int and obj["cursor"] >= 0, "GWL 游标须为非负整数。")
        maximum("游标", obj["cursor"], sum(len(t["lines"]) for t in turns) - 1)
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
        check(isinstance(actors, list) and actors)
        maximum("每回合人物数", len(actors), 3)
        for name in actors:
            text(name, 100, label="人物名")
        check(len(set(actors)) == len(actors))
        text(t["wish"], 500, False, "玩家输入")
        text(t["plans"], 4000, False, "人物意向")
        for role, obj in (
            ("scene-writer", {k: t[k] for k in ("lines", "choices", "end")}),
            ("presentation-director", t["presentation"]),
            ("narrative-director", t["plan"]),
        ):
            for error in validators()[role].iter_errors(obj):
                if error.validator in ("maxLength", "maxItems", "maximum"):
                    path = ".".join(map(str, error.path))
                    value = error.instance
                    unit = {"maxLength": "字符数", "maxItems": "项数", "maximum": "值"}
                    maximum(f"第 {i+1} 回合 {role}.{path} {unit[error.validator]}",
                            value if error.validator == "maximum" else len(value),
                            error.validator_value)
                raise ValueError("回合内容或演出指令不符合 GWL v1。")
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
        check(isinstance(t["events"], list))
        maximum("每回合事件数", len(t["events"]), 20)
        for e in t["events"]:
            check(isinstance(e, dict))
            for key, limit in (("name", 100), ("target", 100), ("text", 120),
                               ("quote", 160), ("topic", 40)):
                if isinstance(e.get(key), str):
                    maximum(f"人物事件 {key} 字符数", len(e[key].strip()), limit)
            if type(e.get("delta")) is int:
                maximum("关系变化绝对值", abs(e["delta"]), 10)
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
    check(isinstance(ranges, list) and ranges and isinstance(aliases, dict))
    maximum("已读区间数", len(ranges), 512)
    maximum("别名数", len(aliases), 2000)
    for a, b in aliases.items():
        text(a, 100, label="别名")
        text(b, 100, label="本名")
    total = 0
    for r in ranges:
        shape(r, "scene first last digest facts label")
        text(r["scene"], 512, False, "场景")
        text(r["label"], 160, False, "路线标签")
        check(re.fullmatch("[0-9a-f]{64}", r["digest"]))
        check(
            type(r["first"]) is int
            and type(r["last"]) is int
            and 1 <= r["first"] <= r["last"]
        )
        total += r["last"] - r["first"] + 1
        check(isinstance(r["facts"], list))
        for f in r["facts"]:
            shape(f, "line text known pair" if "pair" in f else "line text known")
    maximum("已读行数", total, 1000000)
    h = source["history"]
    check(isinstance(h, list))
    maximum("继承回合数", len(h), 2000)
    if h:
        unpack(h, "after")


def portable(turn):
    check(all(k in turn for k in FIELDS), "当前存档含旧版编辑器回合，暂不能无损迁移。")
    result = {k: turn[k] for k in FIELDS}
    # Keep the frozen v1 turn schema. v2 stores sound cues separately.
    stage = result["presentation"]
    if isinstance(stage, dict) and isinstance(stage.get("cues"), list):
        result["presentation"] = {
            "scene": stage.get("scene"),
            "mood": stage.get("mood"),
            "cues": [
                {k: v for k, v in cue.items() if k not in ("effect", "outfit", "pose")}
                if isinstance(cue, dict) else cue
                for cue in stage["cues"]
            ],
        }
    return result


def portable_range(node, visit, span, original_digest):
    return dict(
        span,
        digest=original_digest,
        label=visit.get("label", "起点"),
        facts=[
            {k: f[k] for k in ("line", "text", "known", "pair") if k in f}
            for f in node["facts"]
            if span["first"] <= f["line"] <= span["last"]
        ],
    )


def export(data, w, mode, count, game=None):
    check(count > 0, "请先完成一轮剧情。")
    turns = w.turns[-count:]
    source = None
    if data.get("kind") == "save":
        ranges = []
        for (scene, first, last), visit in zip(w.ranges, w.visits):
            r = dict(scene=scene, first=first, last=last)
            node = w.nodes[visit["node"]]
            ranges.append(portable_range(node, visit, r, digest(w.book, r)))
        source = dict(
            ranges=ranges,
            aliases={a: b for a, b in w.view.names.items() if a != b},
            history=[portable(t) for t in w.turns[:-count]],
        )
    return encode(data, mode, turns, source, game, w)


def encode(data, mode, turns, source, game=None, w=None):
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
    maximum("分享版句数" if kind == "story" else "私人版回合数",
            len(raw), POLICY["limits"]["turns"])
    if kind == "save" and data.get("includeMedia", True) is True:
        from . import gwl_media
        mappings = gwl_media.pack(turns, game, w)
        if mappings:
            obj.update(version=3 if any("visual" in m for m in mappings) else 2, media=mappings)
    content = dump(obj)
    read(content)
    if data.get("compression") == "gzip":
        packed = gzip.compress(content.encode(), compresslevel=6, mtime=0)
        maximum("压缩文件字节数", len(packed), LIMIT)
        return dict(file=base64.b64encode(packed).decode("ascii"))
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
    obj, turns = read(file_content(data))
    result = {k: obj[k] for k in ("mode", "kind", "title", "cursor")}
    result.update(turns=turns, compatible=False, actors=turns[-1].get("actors", []))
    result["mediaCount"] = sum(len(m["hashes"]) for m in obj.get("media", []))
    result["effectCount"] = sum(len(m["effects"]) for m in obj.get("media", []))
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
    result["ref"] = store.manage(
        request, ending=ending, imported_turns=turns, imported_cursor=obj["cursor"]
    )
    return result, None


def rescue(data, folder, book=None, game=None):
    """Read one committed ending without constructing a playable World."""
    world, revision = data.get("world"), data.get("revision")
    check(isinstance(world, str) and world and type(revision) is int, "请指定存档和版本。")
    uri = (folder / "worldlines.sqlite3").resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT graph,revision FROM worlds WHERE id=?", (world,)
            ).fetchone()
            check(row and row[1] == revision, "存档已变化或不存在，请重新载入世界线。")
            graph = json.loads(row[0], object_pairs_hook=unique)
            items = []
            for seq, raw in db.execute(
                "SELECT seq,item FROM log WHERE world=? ORDER BY seq", (world,)
            ):
                check(seq == len(items) + 1, "存档日志序号不连续。")
                items.append(json.loads(raw, object_pairs_hook=unique))
            check(len(items) == revision, "存档日志与版本不一致。")
        return recover_ending(data, graph, items, book, game)
    except sqlite3.Error as exc:
        raise ValueError("无法只读访问世界线数据库。") from exc
    except (KeyError, TypeError, IndexError, AttributeError, json.JSONDecodeError,
            RecursionError, UnicodeError) as exc:
        raise ValueError("存档日志或剧情图损坏，无法安全救援。") from exc


def recover_ending(data, graph, items, book, game=None):
    ending = graph.get("epilogue")
    check(ending, "请选择已生成剧情的后日谈存档。")
    # Ending creation records one full visit per node on a linear path.
    nodes = graph["nodes"]
    start = ending.get("from_revision", 1)
    check(type(start) is int and start == len(nodes) and 0 < start <= len(items),
          "存档路线与日志不一致。")
    expected = dict(node=graph["start"])
    visited = set()
    ranges = []
    for i, visit in enumerate(items[:start]):
        key = expected["node"]
        node = nodes[key]
        check(key not in visited and visit == dict(expected, end=node["last"]),
              "存档日志与原路线不一致，无法核对已读区间。")
        visited.add(key)
        if data["action"] == "gwl-export" and data.get("kind") == "save":
            check(isinstance(node.get("digest"), str)
                  and re.fullmatch("[0-9a-f]{64}", node["digest"]),
                  "缺少原始已读区间摘要，只能导出分享剧情。")
            span = {k: node[k] for k in ("scene", "first", "last")}
            ranges.append(portable_range(node, visit, span, node["digest"]))
        if i + 1 < start:
            check(len(node["next"]) == 1, "存档路线不唯一。")
            edge = node["next"][0]
            expected = dict(node=edge["to"], edge=edge["id"], label=edge["label"])
    check(len(items) > start, "请先完成一轮剧情。")
    raw = []
    for item in items[start:]:
        shape(item, "turn")
        raw.append(portable(item["turn"]))
    if data["action"] == "gwl-export" and data.get("kind") == "save":
        maximum("私人版回合数", len(raw), POLICY["limits"]["turns"])
    turns = unpack(raw, "after")
    if data["action"] == "gwl-rescue":
        return dict(mode="after", title=ending["title"], turns=turns, cursor=0,
                    compatible=False, readonly=True, actors=turns[-1]["actors"])
    w = None
    aliases = graph.get("aliases", {})
    # Preserve v1's visible-name mapping on matching installations. Never
    # project a different script or replace the original range digests.
    if ranges and book and all(digest(book, r) == r["digest"] for r in ranges):
        w = World.preview(book, graph, items)
        view = w.view
        aliases = {a: b for a, b in view.names.items() if a != b}
    source = dict(ranges=ranges, aliases=aliases, history=[])
    return encode(data, "after", [item["turn"] for item in items[start:]], source, game, w)

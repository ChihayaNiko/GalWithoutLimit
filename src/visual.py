"""Content-addressed local visual index. Visibility is always inherited from Asset Agent."""

import io
import math
import json
import sqlite3
import threading
from array import array
from contextlib import closing
from pathlib import PurePosixPath

from . import visual_models as models
from .media import Library, digest
from .storage import readonly

DDL = """
CREATE TABLE IF NOT EXISTS images(hash TEXT PRIMARY KEY,thumb BLOB,box TEXT,descriptor BLOB);
CREATE TABLE IF NOT EXISTS analysis(hash TEXT,version TEXT,labels TEXT,PRIMARY KEY(hash,version));
CREATE TABLE IF NOT EXISTS vectors(hash TEXT,version TEXT,region TEXT,vector BLOB,PRIMARY KEY(hash,version,region));
CREATE TABLE IF NOT EXISTS bindings(id TEXT PRIMARY KEY,hash TEXT,labels TEXT);
CREATE TABLE IF NOT EXISTS layers(id TEXT PRIMARY KEY,hash TEXT,role TEXT,group_id TEXT);
CREATE TABLE IF NOT EXISTS profiles(character TEXT,id TEXT PRIMARY KEY,hash TEXT);
"""
KINDS = {"sprite", "background", "image", "cg"}
FIELDS = {
    "location",
    "time",
    "weather",
    "season",
    "lighting",
    "pose",
    "outfit",
    "expression",
    "hair",
    "eyes",
    "tags",
}
TYPES = KINDS | {"expression", "body", "outfit", "item", "effect", "ui", "unknown"}
VL = models.VERSIONS["vl"] + "-prompt1"
SIG = models.VERSIONS["siglip"] + "-rgb1"
JOBS = {}
LOCK = threading.Lock()


def connect(game):
    db = sqlite3.connect(game.folder / "visual.sqlite3", timeout=20)
    db.executescript(DDL)
    return db


def image(raw):
    from PIL import Image

    with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP", "BMP"]) as im:
        if im.width * im.height > 40_000_000:
            raise ValueError("图片过大")
        return im.convert("RGBA")


def png(im):
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def rgb(im):
    from PIL import Image

    result = Image.new("RGB", im.size, (128, 128, 128))
    result.paste(im, mask=im.getchannel("A"))
    return result


def unit(values):
    norm = math.sqrt(sum(x * x for x in values))
    if not norm or not math.isfinite(norm):
        raise ValueError("无效的图片向量")
    return array("f", (x / norm for x in values))


class InvalidSample(ValueError):
    pass


def clean(data):
    if not isinstance(data, dict):
        raise InvalidSample("图片分析结果格式不正确")
    out = {
        k: v.strip()
        for k, v in data.items()
        if k in FIELDS and isinstance(v, str) and 0 < len(v.strip()) <= 100
    }
    if isinstance(data.get("type"), str) and data["type"] in TYPES:
        out["type"] = data["type"]
    box = data.get("face_box")
    if (
        isinstance(box, list)
        and len(box) == 4
        and all(type(v) is int and 0 <= v <= 1000 for v in box)
        and box[2] > box[0]
        and box[3] > box[1]
    ):
        out["face_box"] = box
    return out


def regions(im, box, labels):
    yield "full", im
    if box and list(box) != [0, 0, *im.size]:
        yield "subject", im.crop(box)
    if "face_box" in labels:
        rect = [
            round(x * im.size[i % 2] / 1000) for i, x in enumerate(labels["face_box"])
        ]
        if rect[2] > rect[0] and rect[3] > rect[1]:
            yield "face", im.crop(rect)


def index_one(db, lib, row, mode):
    h = row["hash"]
    basic = db.execute("SELECT box FROM images WHERE hash=?", (h,)).fetchone()
    semantics = db.execute(
        "SELECT labels FROM analysis WHERE hash=? AND version=?", (h, VL)
    ).fetchone()
    labels = json.loads(semantics[0]) if semantics else {}
    present = {
        x[0]
        for x in db.execute(
            "SELECT region FROM vectors WHERE hash=? AND version=?", (h, SIG)
        )
    }
    if basic and (
        mode == "basic"
        or mode == "describe"
        and semantics
        or mode == "embed"
        and "full" in present
        and ("face_box" not in labels or "face" in present)
    ):
        return False
    raw = lib.read(row["id"])
    if digest(raw) != h:
        raise ValueError("素材已变更")
    im = image(raw)
    box = im.getchannel("A").getbbox()
    if not box:
        raise InvalidSample("空白图层")
    if not basic:
        thumb = im.copy()
        thumb.thumbnail((240, 240))
        descriptor = unit([v + 1 for v in rgb(thumb).resize((8, 8)).tobytes()])
        db.execute(
            "INSERT OR REPLACE INTO images VALUES(?,?,?,?)",
            (
                h,
                png(thumb),
                json.dumps(
                    {
                        "bounds": box,
                        "transparent": im.getchannel("A").getextrema()[0] < 255,
                    }
                ),
                descriptor.tobytes(),
            ),
        )
    if mode == "describe" and not semantics:
        preview = rgb(im)
        preview.thumbnail((768, 768))
        labels = clean(models.describe(preview))
        db.execute(
            "INSERT OR REPLACE INTO analysis VALUES(?,?,?)", (h, VL, json.dumps(labels))
        )
    if mode == "embed":
        for name, crop in regions(im, box, labels):
            if name not in present:
                vector = unit(models.encode_image(rgb(crop)))
                db.execute(
                    "INSERT OR REPLACE INTO vectors VALUES(?,?,?,?)",
                    (h, SIG, name, vector.tobytes()),
                )
    return True


def layer(row):
    stem = PurePosixPath(row["member"] or row["source"]).stem
    tokens = stem.split("_")
    for i, t in enumerate(tokens):
        if i and t.lower() in (
            "body",
            "身体",
            "素体",
            "face",
            "表情",
            "expression",
            "差分",
        ):
            role = "body" if t.lower() in ("body", "身体", "素体") else "face"
            return role, "_".join(tokens[:i]), "_".join(tokens[i + 1 :])
    return "", "", ""


def build(game, mode, progress=None):
    if mode not in ("basic", "embed", "describe"):
        raise ValueError("未知分析模式")
    lib = Library(game.root, game.folder)
    if not lib.path.exists():
        raise ValueError("请先扫描本地素材")
    rows = [r for r in lib.listing() if r["kind"] in KINDS]
    unique = {r["hash"]: r for r in rows}
    stats = dict(total=len(rows), unique=len(unique), processed=0, skipped=0, done=0)
    with closing(connect(game)) as db:
        with db:
            for row in rows:
                role, who, _ = layer(row)
                if row["kind"] == "sprite":
                    name = who or row["labels"].get("character")
                    if name:
                        db.execute(
                            "INSERT OR REPLACE INTO profiles VALUES(?,?,?)",
                            (name, row["id"], row["hash"]),
                        )
                    if role:
                        db.execute(
                            "INSERT OR REPLACE INTO layers VALUES(?,?,?,?)",
                            (row["id"], row["hash"], role, who),
                        )
        for row in unique.values():
            if progress:
                progress(stats.copy())
            try:
                with db:
                    stats["processed"] += int(index_one(db, lib, row, mode))
            except (OSError, ValueError) as exc:
                if mode != "basic" and not isinstance(
                    exc, (json.JSONDecodeError, InvalidSample)
                ):
                    raise
                stats["skipped"] += 1
            stats["done"] += 1
    return stats


def enrich(game, view, *, labels_only=False):
    path = game.folder / "visual.sqlite3"
    if not path.is_file() or view.status != "ready":
        return
    view.visual_path = path
    with closing(readonly(path)) as db:
        for key, item in view.items.items():
            # Portable labels can differ between script lines sharing one file.
            ident = item["id"] if labels_only else key
            if item["kind"] not in ("background", "sprite"):
                continue
            h = view.hashes[key]
            record = db.execute(
                """SELECT a.labels,b.labels,l.role,l.group_id,i.descriptor,p.character,i.box
              FROM images i LEFT JOIN analysis a ON i.hash=a.hash AND a.version=?
              LEFT JOIN bindings b ON b.hash=i.hash AND b.id=?
              LEFT JOIN layers l ON l.hash=i.hash AND l.id=?
              LEFT JOIN profiles p ON p.hash=i.hash AND p.id=? WHERE i.hash=?""",
                (VL, ident, ident, ident, h),
            ).fetchone()
            if not record:
                continue
            auto, manual, role, group, desc, who, box = record
            data = json.loads(auto or "{}")
            labels = {
                **{k: v for k, v in data.items() if k in FIELDS},
                **item["labels"],
            }
            if (
                not item.get("manual")
                and labels.get("expression", "").isdigit()
                and data.get("expression")
            ):
                labels["expression"] = data["expression"]
            if role and not item.get("manual"):
                labels["character"] = who
                if role == "body":
                    labels.pop("expression", None)
            labels.update(json.loads(manual or "{}"))
            role = labels.pop("layer", role)
            group = labels.pop("group", group)
            item["labels"] = labels
            item["visual_type"] = data.get("type", role or item["kind"])
            if role == "face":
                item["transparent"] = json.loads(box)["transparent"]
            if role == "complete":
                item.pop("layer", None)
                item.pop("group", None)
            if role and role != "complete":
                item["layer"] = role
                item["group"] = group
            if labels_only:
                continue
            vectors = {
                r: array("f", v)
                for r, v in db.execute(
                    "SELECT region,vector FROM vectors WHERE hash=? AND version=?",
                    (h, SIG),
                )
            }
            view.vectors[ident] = {**vectors, "color": array("f", desc)}


def profiles(view):
    result = {}
    for ident, item in view.items.items():
        labels = item["labels"]
        who = labels.get("character")
        if not who or item["kind"] != "sprite":
            continue
        info = result.setdefault(
            who,
            dict(
                references=[],
                layers=[],
                expression=[],
                pose=[],
                outfit=[],
                hair=[],
                eyes=[],
            ),
        )
        info["layers" if item.get("layer") else "references"].append(ident)
        for field in ("expression", "pose", "outfit", "hair", "eyes"):
            if labels.get(field) and labels[field] not in info[field]:
                info[field].append(labels[field])
    return result


def cosine(a, b):
    return max(-1, min(1, sum(x * y for x, y in zip(a, b, strict=True))))


def distances(path, hashes, query, region):
    """Run native cosine only over the content hashes allowed by this snapshot."""
    from .story_index import load_vec

    if not path or region == "color":
        return {}
    try:
        with closing(readonly(path)) as db:
            load_vec(db)
            result = {}
            for start in range(0, len(hashes), 400):
                batch = hashes[start : start + 400]
                slots = ",".join("?" for _ in batch)
                result.update(
                    db.execute(
                        f"""SELECT hash, 1-vec_distance_cosine(vector,?)
                  FROM vectors WHERE version=? AND region=? AND hash IN ({slots})""",
                        (query.tobytes(), SIG, region, *batch),
                    )
                )
            return result
    except (ImportError, sqlite3.Error, AttributeError, OSError):
        return {}


def search(view, text, reference=None, kind=None, region="full", limit=20, native=True):
    if region not in ("full", "face", "subject") or kind not in (
        None,
        "sprite",
        "background",
    ):
        raise ValueError("无效的检索区域或类别")
    if reference is not None:
        if not isinstance(reference, str) or reference not in view.vectors:
            raise ValueError("参考图片不可用")
        vectors = view.vectors[reference]
        if region == "full" and region not in vectors:
            region = "color"
        query = vectors.get(region)
        if query is None:
            raise ValueError("请先计算该区域向量")
    else:
        if not isinstance(text, str) or not 0 < len(text.strip()) <= 200:
            raise ValueError("请填写图片描述")
        query = unit(models.encode_text(text))
    hashes = list({view.hashes[i] for i in view.vectors if region in view.vectors[i]})
    native_scores = distances(view.visual_path, hashes, query, region) if native else {}
    scores = []
    for ident, features in view.vectors.items():
        if region in features and (not kind or view.items[ident]["kind"] == kind):
            similarity = native_scores.get(view.hashes[ident])
            if similarity is None:
                similarity = cosine(query, features[region])
            scores.append(dict(id=ident, score=round(similarity, 5), region=region))
    return sorted(scores, key=lambda x: (-x["score"], x["id"]))[:limit]


def compose_options(view):
    """Only pair unambiguous, aligned layers already in this route."""
    bodies = {}
    faces = []
    for ident, item in view.items.items():
        role = item.get("layer")
        if not role or item["kind"] != "sprite":
            continue
        labels = item["labels"]
        who = labels.get("character")
        if not who or not item.get("group"):
            continue
        key = (who, item["group"], item["meta"]["width"], item["meta"]["height"])
        if role == "body":
            bodies.setdefault(key, []).append(ident)
        elif role == "face" and item.get("transparent") and labels.get("expression"):
            faces.append((key, ident))
    for key, face in faces:
        matches = bodies.get(key, [])
        if len(matches) != 1:
            continue
        body = matches[0]
        base = view.items[body]
        diff = view.items[face]
        labels = base["labels"].copy()
        if any(
            labels.get(k) and diff["labels"].get(k) and labels[k] != diff["labels"][k]
            for k in ("outfit", "pose")
        ):
            continue
        labels["expression"] = diff["labels"]["expression"]
        recipe = (body, face)
        h = digest(("compose1" + "".join(view.hashes[i] for i in recipe)).encode())
        ident = digest((h + body + face).encode())
        view.recipes[ident] = recipe
        view.hashes[ident] = h
        view.items[ident] = {
            **base,
            "id": ident,
            "labels": labels,
            "layer": None,
            "composed": True,
        }


def compose(lib, view, ident):
    pair = view.recipes[ident]
    layers = []
    for source in pair:
        raw = lib.read(source)
        if digest(raw) != view.hashes[source]:
            raise ValueError("图层已变化")
        layers.append(image(raw))
    base, face = layers
    if base.size != face.size or face.getchannel("A").getextrema()[0] == 255:
        raise ValueError("图层画布或透明度不兼容")
    base.alpha_composite(face)
    return png(base)


def prepare(view, request):
    """Freeze text scores before Agent 10 evaluates a request."""
    if request["kind"] not in ("sprite", "background") or not view.vectors:
        return
    text = " ".join(
        v for k, v in sorted(request.get("query", {}).items()) if k != "character"
    )
    if (
        not text
        or text in view.scores
        or not any("full" in v for v in view.vectors.values())
    ):
        return
    try:
        view.scores[text] = {
            r["id"]: r["score"] for r in search(view, text, limit=None)
        }
    except (ImportError, OSError, RuntimeError, ValueError):
        view.scores[text] = {}


def rank(view, kind, query, items):
    from .media_rules import TYPES, WEIGHTS, tokens

    text = " ".join(v for k, v in sorted(query.items()) if k != "character")
    scores = view.scores.get(text, {})
    high, low = TYPES[kind]
    best = None
    for item in items:
        if item.get("layer"):
            continue
        ident = item["id"]
        labels = item["labels"]
        if kind == "sprite" and (
            not query.get("character")
            or query["character"].casefold() != labels.get("character", "").casefold()
        ):
            continue
        if any(
            k in labels and k in query and labels[k].casefold() != query[k].casefold()
            for k in ("location", "outfit")
        ):
            continue
        total = sum(WEIGHTS[k] for k in query)
        matched = sum(
            WEIGHTS[k]
            for k, v in query.items()
            if (
                labels[k].casefold() == v.casefold()
                if k in labels
                else bool(tokens(v)) and tokens(v) <= set(item["tags"])
            )
        )
        score = matched / total if total else float(ident in view.current)
        if ident in scores and score < 1:
            # Raw SigLIP cosines are not probabilities. Limit their influence.
            semantic = max(0, min(1, (scores[ident] - 0.05) / 0.25))
            score = max(score, 0.78 * score + 0.22 * semantic)
            if kind == "background" and not labels.get("location"):
                score = max(score, 0.8 * semantic)
        key = (
            score,
            not item.get("composed", False),
            ident == view.previous.get(query.get("character")),
            ident in view.current,
            ident,
        )
        if best is None or key > best[0]:
            best = (key, item)
    score = best[0][0] if best else 0
    return dict(
        score=round(score, 4),
        decision="reuse"
        if score >= high
        else "fallback"
        if score >= low
        else "generate",
        item=best[1] if score >= low else None,
    )


def scoped(game, data):
    from .asset_agent import scope

    if "world" in data:
        from .worldlines import World
        from .stage_media import route_view

        view = route_view(
            game, World(game.folder / "worldlines.sqlite3", game.book, data)
        )
    else:
        view = scope(game, data.get("scene"), data.get("line"), data.get("lower", 1))
    if view.status != "ready":
        raise ValueError("请先扫描素材或刷新剧本")
    return view


def run_job(game, mode):
    def update(state):
        with LOCK:
            JOBS[game.folder] = dict(state, running=True, mode=mode)

    try:
        if mode != "basic":
            models.load("siglip" if mode == "embed" else "vl")
        state = build(game, mode, update)
        state["message"] = "索引完成"
    except Exception as exc:
        state = dict(
            message=str(exc)
            if isinstance(exc, ValueError) and str(exc).startswith("请")
            else "分析失败，请检查模型与本地素材：" + type(exc).__name__
        )
    with LOCK:
        JOBS[game.folder] = dict(state, running=False, mode=mode)


def handle(game, data):
    import base64

    if not game:
        raise ValueError("请先选择本地游戏")
    action = data["action"]
    if action == "visual-status":
        with LOCK:
            return JOBS.get(game.folder, dict(running=False))
    if action == "visual-build":
        mode = data.get("mode")
        if (
            mode not in ("basic", "embed", "describe")
            or not (game.folder / "assets.sqlite3").is_file()
        ):
            raise ValueError("请先扫描素材并选择分析方式")
        with LOCK:
            if any(j["running"] for j in JOBS.values()):
                raise ValueError("已有图片分析任务运行中")
            JOBS[game.folder] = dict(running=True, mode=mode)
        threading.Thread(target=run_job, args=(game, mode), daemon=True).start()
        return dict(running=True)
    view = scoped(game, data)
    ident = data.get("id")
    if action == "visual-label":
        labels = data.get("labels")
        if (
            not isinstance(ident, str)
            or ident not in view.vectors
            or not isinstance(labels, dict)
            or set(labels) - (FIELDS | {"character", "group", "layer"})
            or not all(
                isinstance(v, str) and 0 < len(v.strip()) <= 100
                for v in labels.values()
            )
        ):
            raise ValueError("图片或标签无效")
        if labels.get("layer", "complete") not in ("body", "face", "complete"):
            raise ValueError("不支持该图层类型")
        with closing(connect(game)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO bindings VALUES(?,?,?)",
                (ident, view.hashes[ident], json.dumps(labels)),
            )
        return dict(ok=True)
    if action != "visual-search":
        raise ValueError("图片操作无效")
    kind = data.get("kind")
    text = data.get("text", "")
    if text or ident is not None:
        results = search(view, text, ident, kind, data.get("region", "full"))
    else:
        results = [
            dict(id=i)
            for i in view.vectors
            if not kind or view.items[i]["kind"] == kind
        ]
    offset = data.get("offset", 0)
    if type(offset) is not int or offset < 0:
        raise ValueError("分页参数无效")
    rows = []
    if results:
        with closing(readonly(game.folder / "visual.sqlite3")) as db:
            for hit in results[offset : offset + 12]:
                i = hit["id"]
                item = view.items[i]
                thumb = db.execute(
                    "SELECT thumb FROM images WHERE hash=?", (view.hashes[i],)
                ).fetchone()
                if thumb:
                    rows.append(
                        dict(
                            **hit,
                            kind=item["kind"],
                            visualType=item["visual_type"],
                            labels=item["labels"],
                            layer=item.get("layer"),
                            group=item.get("group"),
                            thumb=base64.b64encode(thumb[0]).decode(),
                        )
                    )
    return dict(items=rows, total=len(results), profiles=profiles(view))

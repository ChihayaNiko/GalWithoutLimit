"""Read only route-bound references. No voice data goes into a story or GWL."""

import json
import logging
import os
import sqlite3
import threading
from contextlib import closing
from functools import lru_cache
from pathlib import PurePosixPath

from .media import Library, digest
from .storage import readonly
from .voice_setup import ROOT

LOCK = threading.Lock()
VERSION = "silero6-sense250909-ecapa-qwen06-v1"


@lru_cache(maxsize=1)
def engine():
    if not (ROOT / "sense/model.int8.onnx").is_file():
        raise ValueError("本地配音模型未安装，请运行 python -m src.voice_setup")
    from .voice_models import Models

    return Models(ROOT)


def references(game, w, speaker, text):
    from .stage_media import route_view

    if route_view(game, w).status != "ready":
        raise ValueError("请重新扫描本地素材")
    found = {}
    with closing(readonly(game.folder / "assets.sqlite3")) as db:
        for scene, lo, hi in w.ranges:
            rows = db.execute(
                """SELECT l.line,a.id,a.hash,a.source,a.member
                FROM links l JOIN assets a ON a.id=l.id AND a.kind=l.kind
                WHERE l.scene=? AND l.line BETWEEN ? AND ? AND l.speaker=?
                AND l.kind='voice' ORDER BY l.line,a.id""",
                (scene, lo, hi, speaker),
            )
            for n, ident, h, source, member in rows:
                who, spoken = w.book[scene][n - 1]
                if who != speaker:
                    continue
                original = spoken == text
                if original or (len(found) < 40 and h not in found):
                    found[h] = (original, ident, member or source)
    return found


def render(game, w, turn, data):
    from .stage_media import MIME

    n, lang = data.get("line"), data.get("language")
    if (
        type(n) is not int
        or not 1 <= n <= len(turn["lines"])
        or lang not in ("ja", "zh")
        or any(k in data for k in ("text", "speaker", "asset"))
    ):
        raise ValueError("配音参数无效")
    row = turn["lines"][n - 1]
    who, text = row["speaker"], row["text"]
    if not who or who == "旁白" or not text.strip() or len(text) > 500:
        raise ValueError("此行不支持配音")
    refs = references(game, w, who, text)
    if not refs:
        raise ValueError("已读范围内没有该角色的参考语音")
    lib = Library(game.root, game.folder)
    for h, (original, ident, name) in refs.items():
        mime = MIME.get(PurePosixPath(name).suffix.lower(), "")
        if original and mime.startswith("audio/"):
            return mime, lib.read(ident)
    if not LOCK.acquire(blocking=False):
        raise ValueError("本地配音忙，请稍后重试")
    try:
        with closing(sqlite3.connect(game.folder / "voice-cache.sqlite3")) as db:
            return "audio/wav", generate(
                db,
                lib,
                refs,
                who,
                text,
                lang,
                turn["presentation"]["cues"][n - 1]["expression"],
            )
    except ValueError:
        raise
    except Exception as exc:
        logging.warning("Local voice runtime failed: %s", type(exc).__name__)
        raise ValueError(
            "配音引擎不可用，请运行 python -m src.voice_setup --check"
        ) from exc
    finally:
        LOCK.release()


def generate(db, lib, refs, who, text, lang, expression):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS samples(key TEXT PRIMARY KEY, analysis TEXT);
        CREATE TABLE IF NOT EXISTS clips(key TEXT PRIMARY KEY, wav BLOB, report TEXT);
    """)
    candidates = []
    for h, (_, ident, _) in refs.items():
        raw = lib.read(ident)
        if digest(raw) != h:
            raise ValueError("参考语音已变化，请重新扫描")
        key = VERSION + h
        saved = db.execute(
            "SELECT analysis FROM samples WHERE key=?", (key,)
        ).fetchone()
        if saved:
            analysis = json.loads(saved[0])
        else:
            analysis = engine().analyze(raw)
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO samples VALUES(?,?)",
                    (key, json.dumps(analysis)),
                )
        if analysis:
            candidates.append((h, ident, analysis))
            if len(candidates) == 5:
                break
    if not candidates:
        raise ValueError("没有合格的中日文参考语音")
    mood = {
        "微笑": "HAPPY",
        "开心": "HAPPY",
        "生气": "ANGRY",
        "悲伤": "SAD",
        "难过": "SAD",
    }.get(expression, "NEUTRAL")
    candidates.sort(key=lambda x: (x[2]["emotion"] != mood, x[2]["language"] != lang))
    # Cache hits must obey the current acceptance threshold as well.
    threshold = os.environ.get("GWL_VOICE_SIMILARITY", "0.35")
    for h, ident, analysis in candidates[:2]:
        key = digest(json.dumps([VERSION, h, who, text, lang, threshold]).encode())
        cached = db.execute("SELECT wav FROM clips WHERE key=?", (key,)).fetchone()
        if cached:
            return cached[0]
        model = engine()
        audio = model.synthesize(lib.read(ident), analysis, text, lang, h)
        report = model.verify(audio, analysis, text, lang)
        if report:
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO clips VALUES(?,?,?)",
                    (key, audio, json.dumps(report)),
                )
            return audio
    raise ValueError("配音未通过台词或声纹校验，本句静音")

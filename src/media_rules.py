"""Static script cues, file metadata and deterministic local ranking."""

import io
import math
import re
import wave
from pathlib import PurePosixPath

from .game_sources import parse

IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
AUDIO = {".wav", ".ogg", ".flac", ".mp3", ".m4a"}
TYPES = {
    "background": (0.85, 0.65),
    "sprite": (0.92, 0.75),
    "cg": (0.97, 0.97),
    "bgm": (0.8, 0.6),
    "se": (0.85, 0.65),
    "voice": (1, 1),
}
COMMANDS = {
    "bg": "background",
    "image": "sprite",
    "chara_show": "sprite",
    "playbgm": "bgm",
    "bgm": "bgm",
    "playse": "se",
    "se": "se",
    "voice": "voice",
    "playvoice": "voice",
    "cg": "cg",
}


def invalid_media():
    import struct

    import mutagen
    from PIL import Image

    return (
        mutagen.MutagenError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
        SyntaxError,
        EOFError,
        wave.Error,
        struct.error,
        OverflowError,
        ZeroDivisionError,
    )


def inspect(raw, ext):
    stream = io.BytesIO(raw)
    if ext in IMAGES:
        from PIL import Image

        with Image.open(stream, formats=["PNG", "JPEG", "BMP", "WEBP"]) as img:
            if img.width * img.height > 40_000_000:
                raise ValueError("图片过大")
            meta = {
                "width": img.width,
                "height": img.height,
                "alpha": "A" in img.getbands() or "transparency" in img.info,
                "format": img.format,
            }
            img.verify()
        return meta
    if ext == ".wav":
        with wave.open(stream) as f:
            rate = f.getframerate()
            frames = f.getnframes()
            data = f.readframes(min(frames, rate * 5, 1000000))
            if (
                not rate
                or not frames
                or frames * f.getnchannels() * f.getsampwidth() > len(raw)
            ):
                raise ValueError("无效音频")
            meta = {
                "format": "WAV",
                "duration_ms": round(1000 * frames / rate),
                "rate": rate,
                "channels": f.getnchannels(),
                "bits": f.getsampwidth() * 8,
            }
            if meta["bits"] == 16 and data:
                import sys
                from array import array

                samples = array("h", data)
                if sys.byteorder != "little":
                    samples.byteswap()
                meta["rms"] = round(
                    math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768, 5
                )
            return meta
    import mutagen

    audio = mutagen.File(stream, easy=True)
    if audio is None or not getattr(audio.info, "length", 0):
        raise ValueError("无效音频")
    info = audio.info
    return {
        "format": type(audio).__name__,
        "duration_ms": round(info.length * 1000),
        "rate": info.sample_rate,
        "channels": info.channels,
        "bitrate": getattr(info, "bitrate", None),
    }


def tokens(s):
    return set(re.findall(r"[^\W_]+", s.casefold()))


def classify(path):
    name = PurePosixPath(path)
    words = tokens(str(name.with_suffix("")))
    words.update(re.sub(r"\d+$", "", word) for word in list(words))
    if name.suffix.lower() in IMAGES:
        for kind, keys in [
            ("cg", {"cg", "event", "ev"}),
            ("sprite", {"sprite", "sprites", "ch", "fg", "chara", "立绘"}),
            ("background", {"bg", "background", "backgrounds", "背景"}),
        ]:
            if words & keys:
                return kind
        return "image"
    for kind, keys in [
        ("voice", {"voice", "voices", "vo", "语音"}),
        ("bgm", {"bgm", "music", "音乐"}),
        ("se", {"se", "sfx", "sound", "音效"}),
    ]:
        if words & keys:
            return kind
    return "audio"


def cues(text, ext, *, lines=None):
    """Attach commands to the next parsed dialogue, without executing script code."""
    aliases = {}
    if ext == ".rpy":
        for key, val in re.findall(
            r"""(?m)^\s*image\s+([^=\n]+?)\s*=\s*["']([^"']+)["']""", text
        ):
            aliases[key] = val
    if lines is None:
        lines = [row for row in parse(text, ext) if len(row[1]) <= 2000]
    n = 0
    pending = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        if ext == ".ks":
            for cmd, attrs in re.findall(r"(?:\[|^@)(\w+)\s+([^\]]*)", line):
                opts = {
                    m[1]: m[2] or m[3]
                    for m in re.finditer(
                        r"""(\w+)\s*=\s*(?:["']([^"']+)["']|([^\s\]]+))""", attrs
                    )
                }
                kind = COMMANDS.get(cmd.lower())
                if cmd == "image" and opts.get("layer") in ("base", "bg"):
                    kind = "background"
                if kind and "storage" in opts:
                    pending.append((kind, opts["storage"]))
        else:
            m = re.match(r"""(scene|show|voice|play music|play sound)\s+(.+)""", line)
            if m:
                kind = {
                    "scene": "background",
                    "show": "sprite",
                    "voice": "voice",
                    "play music": "bgm",
                    "play sound": "se",
                }[m[1]]
                val = re.split(r"\s+(?:with|at|onlayer|as|fadein|loop|volume)\b", m[2])[
                    0
                ].strip(" :\"'")
                pending.append((kind, aliases.get(val, val)))
        if any(len(r[1]) <= 2000 for r in parse(raw, ext)):
            if n >= len(lines):
                break
            n += 1
            for kind, ref in pending:
                yield n, lines[n - 1][0], kind, ref
            pending = []


WEIGHTS = {
    "location": 35,
    "time": 20,
    "weather": 10,
    "mood": 10,
    "season": 10,
    "lighting": 10,
    "pose": 10,
    "outfit": 15,
    "expression": 20,
    "character": 80,
    "effect": 40,
    "tags": 20,
}


def rank(items, kind, query, exact, thresholds=None):
    high, low = TYPES[kind]
    if thresholds is not None:
        high, low = thresholds
        if not 0 <= low <= high <= 1:
            raise ValueError("无效匹配阈值")
    if set(query) - WEIGHTS.keys():
        raise ValueError("不支持的匹配字段")
    candidates = []
    for item in items:
        if item["kind"] != kind:
            continue
        tags = set(item["tags"])
        if kind == "sprite" and (
            not query.get("character")
            or query["character"].casefold()
            != item["labels"].get("character", "").casefold()
        ):
            continue
        if kind in ("voice", "cg"):
            if item["id"] not in exact:
                continue
            score = 1
        else:
            if any(
                k in item["labels"]
                and k in query
                and item["labels"][k].casefold() != query[k].casefold()
                for k in ("outfit", "location")
            ):
                continue
            total = sum(WEIGHTS[k] for k in query)
            score = (
                sum(
                    WEIGHTS[k]
                    for k, v in query.items()
                    if (
                        item["labels"][k].casefold() == v.casefold()
                        if k in item["labels"]
                        else bool(tokens(v)) and tokens(v) <= tags
                    )
                )
                / total
                if total
                else 0
            )
            if item["id"] in exact and not total:
                score = 1
        candidates.append((score, item["id"] in exact, item["id"], item))
    if candidates:
        score, _, _, item = max(candidates)
        if score > 0 and (
            score >= high or (kind not in ("voice", "cg") and score >= low)
        ):
            return {
                "decision": "reuse" if score >= high else "fallback",
                "score": round(score, 4),
                "item": item,
            }
    return {
        "decision": "generate",
        "score": round(max(candidates)[0], 4) if candidates else 0,
        "item": None,
    }

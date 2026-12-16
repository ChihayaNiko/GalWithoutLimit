"""Parse readable scripts without executing them or following filesystem links."""

import json
import os
import re
from pathlib import Path
from .gal_import import decode_text, ARCHIVES, SKIP

FORMATS = {".ks", ".rpy", ".txt", ".md", ".json"}
SPEAKER = re.compile(r"^(?:[【〖]([^】〗]{1,24})[】〗]|([^：:\s]{1,20})[：:])\s*(.+)$")


def parse(text, suffix):
    if suffix == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("lines", data.get("timeline", []))
        for row in data if isinstance(data, list) else []:
            if isinstance(row, dict) and row.get("kind", "dialogue") in (
                "dialogue",
                "narration",
            ):
                row = [row.get("speaker") or "旁白", row.get("text")]
            if (
                isinstance(row, list)
                and len(row) == 2
                and all(isinstance(x, str) for x in row)
                and row[1].strip()
            ):
                yield [row[0].strip() or "旁白", row[1].strip()]
        return
    aliases = {}
    speaker = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";", "//")):
            continue
        if suffix == ".rpy":
            definition = re.match(
                r"""define\s+(\w+)\s*=\s*Character\(\s*["']([^"']+)""", line
            )
            if definition:
                aliases[definition[1]] = definition[2]
                continue
            match = re.fullmatch(
                r"""(?:(\w+)(?:\s+\w+)*\s+)?(["'])(.+)\2\s*(?:#.*)?""", line
            )
            if not match or match[1] in (
                "image",
                "voice",
                "play",
                "scene",
                "show",
                "hide",
                "old",
                "new",
                "text",
            ):
                continue
            body = re.sub(r"\{[^}]*\}", "", match[3]).strip()
            if body:
                yield [aliases.get(match[1], match[1]) or "旁白", body]
            continue
        if suffix == ".ks":
            if line.startswith(("@", "*")):
                continue
            name = re.search(
                r"""\[(?:name|nm)\s+(?:name|t|text)=["']?([^"'\]\s]+)""", line
            )
            if name:
                speaker = name[1]
            line = re.sub(r"\[[^\]]+\]", "", line).strip()
            if not line:
                continue
            if re.fullmatch(r"【[^】]+】", line):
                speaker = line[1:-1]
                continue
        m = SPEAKER.match(line)
        yield [m[1] or m[2], m[3]] if m else [speaker or "旁白", line]
        speaker = ""


def scan(root):
    if not root.is_dir():
        raise ValueError("目录暂不可用")
    book = {}
    skipped = packed = total = 0

    def fail(exc):
        raise exc

    for folder, dirs, files in os.walk(root, onerror=fail):

        def safe(p):
            return not (
                p.is_symlink() or getattr(p.stat(), "st_file_attributes", 0) & 1024
            )

        dirs[:] = sorted(
            d
            for d in dirs
            if d not in SKIP and not d.startswith(".") and safe(Path(folder) / d)
        )
        for name in sorted(files):
            path = Path(folder) / name
            ext = path.suffix.lower()
            if ext in ARCHIVES:
                packed += 1
            if (
                ext not in FORMATS
                or name.startswith(".")
                or path.stem.lower()
                in (
                    "license",
                    "readme",
                    "log",
                    "traceback",
                    "changelog",
                    "errors",
                    "config",
                    "settings",
                    "package",
                    "package-lock",
                )
            ):
                continue
            try:
                if not safe(path) or path.stat().st_size > 16_000_000:
                    skipped += 1
                    continue
                raw = path.read_bytes()
                total += len(raw)
                if total > 128_000_000:
                    raise RuntimeError("文本过多，请选择更小的剧本目录")
                lines = [
                    r for r in parse(decode_text(raw, None), ext) if len(r[1]) <= 2000
                ]
                if lines:
                    book[path.relative_to(root).as_posix()] = lines
                else:
                    skipped += 1
            except (UnicodeError, json.JSONDecodeError, RecursionError):
                skipped += 1
    return book, dict(skipped=skipped, packed=packed)

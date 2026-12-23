"""Parse readable scripts without executing them or following filesystem links."""

import json
import zlib
from . import xp3, senren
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


IGNORED = {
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
}


def readable(path):
    return (
        path.suffix.lower() in FORMATS
        and path.stem.lower() not in IGNORED
        and not any(part.startswith(".") or part in SKIP for part in path.parts)
    )


def scan(root, routes=None):
    if not root.is_dir():
        raise ValueError("目录暂不可用")
    book = {}
    report = dict(skipped=0, packed=0, xp3_scenes=0, xp3_failed=0, xp3_protected=0)
    total = 0

    def reserve(n):
        nonlocal total
        total += n
        if total > 128_000_000:
            raise RuntimeError("文本过多，请选择更小的剧本目录")

    def add(key, raw, ext):
        text = decode_text(raw, None)
        lines = [r for r in parse(text, ext) if len(r[1]) <= 2000]
        if not lines or key in book:
            report["skipped"] += 1
            return False
        if routes is not None and ext in (".rpy", ".ks"):
            from .route_parser import sections

            routes[key] = sections(text, ext, len(lines))
        book[key] = lines
        return True

    def archive(path, key):
        protected = False
        try:
            with path.open("rb") as f:
                for entry in xp3.entries(f):
                    try:
                        member, flags, size, packed, fields = xp3.metadata(entry)
                        if flags:
                            protected = True
                            continue
                        if not readable(member):
                            continue
                        xp3.require(0 < size <= xp3.MAX_FILE)
                        reserve(size)
                        raw = xp3.contents(f, size, packed, fields)
                        if add(key + "!/" + str(member), raw, member.suffix.lower()):
                            report["xp3_scenes"] += 1
                    except (ValueError, RecursionError, zlib.error):
                        report["skipped"] += 1
        except (OSError, ValueError, zlib.error):
            report["xp3_failed"] += 1
        if protected:
            report["xp3_protected"] += 1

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
        chapters = {}
        order = {name: i for i, name in enumerate(senren.BUILDS, 1)}
        for name in sorted(files, key=lambda n: (order.get(n.lower(), 0), n)):
            path = Path(folder) / name
            ext = path.suffix.lower()
            if ext in ARCHIVES:
                report["packed"] += 1
            key = path.relative_to(root)
            if ext == ".xp3" and not name.startswith(".") and safe(path):
                if name.lower() in senren.BUILDS:
                    try:
                        found = senren.scenarios(path)
                    except OSError:
                        report["xp3_failed"] += 1
                        continue
                    if found is not None:
                        chapters.update(found)
                        continue
                archive(path, key.as_posix())
                continue
            if not readable(key):
                continue
            try:
                if not safe(path) or path.stat().st_size > xp3.MAX_FILE:
                    report["skipped"] += 1
                    continue
                raw = path.read_bytes()
                reserve(len(raw))
                add(key.as_posix(), raw, ext)
            except (UnicodeError, json.JSONDecodeError, RecursionError):
                report["skipped"] += 1
        for chapter, scenes in chapters.items():
            for number, lines in scenes.items():
                reserve(sum(len(t.encode("utf8")) for _, t in lines))
                prefix = (Path(folder) / "scn.xp3").relative_to(root).as_posix()
                book[f"{prefix}!/{chapter}/{number}"] = lines
                report["xp3_scenes"] += 1
    return book, report

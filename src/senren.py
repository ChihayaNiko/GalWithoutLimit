"""Version-specific PSB scenario adapter. Only parse known, hash-pinned archives."""

import hashlib
import struct
import itertools
from . import xp3

# Archive identity, scenario entry range and patch order for the tested build.
BUILDS = {
    "scn.xp3": (
        149277264,
        "682bb5b4a4c6fc08bfc336341bb90d20e6c516635734a770a1d53be232189535",
        86,
    ),
    "patch.xp3": (
        291227767,
        "3b510db8b31066c158e349d80a4e562f41ad7d8c710f9aa2da1badd00e6f7016",
        86,
    ),
    "patch_extra.xp3": (
        53781663,
        "a7e8cf11db9752c1792d5dbb2b39d579dafe1f4ee57261fa4787d9d92c5b4e4a",
        25,
    ),
}


def scenarios(path):
    name = path.name.lower()
    length, expected, last = BUILDS[name]
    with path.open("rb") as f:
        if f.seek(0, 2) != length:
            return None
        f.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
        if digest.hexdigest() != expected:
            return None
        chapters = {}
        for i, entry in enumerate(xp3.entries(f)):
            if i > last:
                break
            fields = dict(xp3.chunks(entry))
            _, _, size, packed = xp3.SEGMENT.unpack(fields[b"segm"])
            data = xp3.contents(f, size, packed, {b"segm": fields[b"segm"]})
            data = data.translate(bytes(x ^ data[3] for x in range(256)))
            if data[1:4] != b"SB\0":
                continue
            shift = 380 if name == "patch_extra.xp3" and i == 9 else 0
            chapter = parse(fix(data, shift))
            scenes = {}
            for j, scene in enumerate(chapter["scenes"], 1):
                lines = []
                for item in scene.get("texts", []):
                    speaker, body, *_ = item[2][2]
                    if isinstance(body, str) and body.strip():
                        lines.append([speaker or "旁白", body])
                if lines:
                    scenes[str(j)] = lines
            chapters[chapter["name"][:4].rstrip("・")] = scenes
        return chapters


def arr(d, p):
    w = d[p] - 12
    assert 1 <= w <= 4, (p, w)
    n = int.from_bytes(d[p + 1 : p + 1 + w], "little")
    p += 1 + w
    w = d[p] - 12
    p += 1
    assert 1 <= w <= 4 and n * w <= len(d) - p
    return [
        int.from_bytes(d[i : i + w], "little") for i in range(p, p + n * w, w)
    ], p + n * w


def names(d):
    a, p = arr(d, 44)
    b, p = arr(d, p)
    c, p = arr(d, p)
    out = []
    for j in c:
        if j >= len(b):
            out.append("?")
            continue
        i = b[j]
        s = []
        while 0 < i < len(b) and b[i] < len(a) and len(s) < 64:
            s.append(i - a[b[i]])
            i = b[i]
        out.append("".join(chr(x) if 0 < x < 128 else "?" for x in s[::-1]))
    return out


def parse(d):
    keys = names(d)
    table, start = struct.unpack_from("<II", d, 16)
    offsets, _ = arr(d, table)

    def read(p):
        t = d[p]
        if t == 33:
            ids, p = arr(d, p + 1)
            off, p = arr(d, p)
            return {
                keys[i]: read(p + o)
                for i, o in zip(ids, off)
                if keys[i]
                in (
                    "scenes",
                    "texts",
                    "title",
                    "label",
                    "name",
                    "selects",
                    "nexts",
                    "target",
                    "storage",
                    "text",
                    "language",
                )
            }
        if t == 32:
            off, p = arr(d, p + 1)
            return [read(p + o) for o in off]
        if 21 <= t <= 24:
            j = start + offsets[int.from_bytes(d[p + 1 : p + t - 19], "little")]
            return d[j : d.index(b"\0", j)].decode()
        if 4 <= t <= 12:
            return int.from_bytes(d[p + 1 : p + t - 3], "little")

    return read(struct.unpack_from("<I", d, 36)[0])


def fix(d, shift=0):
    k = d[-1] ^ 13
    d = b"P" + d[1:]
    if not k:
        return d
    table = bytes(x ^ k for x in range(256))
    score = [
        (
            9
            if x == 13
            else 4
            if x in (0, 1, 2, 3, 4, 14, 21, 22, 32, 33)
            else 1
            if x < 80
            else 0
        )
        for x in range(256)
    ]

    scores = list(itertools.accumulate((score[x] - score[x ^ k] for x in d[:20000])))
    i = scores.index(max(scores)) + 1 + shift
    return d[:i] + d[i:].translate(table)

"""Read XP3 indices and selected members in memory. Never extract paths to disk."""

import struct
import zlib
from pathlib import PurePosixPath

MAGIC = b"XP3\r\n \n\x1a\x8bg\x01"
MAX_INDEX = 32_000_000
MAX_FILE = 16_000_000
SEGMENT = struct.Struct("<IQQQ")


def require(ok):
    if not ok:
        raise ValueError("XP3 格式或大小异常")


def read(f, n):
    data = f.read(n)
    require(len(data) == n)
    return data


def block(f, packed, size, compressed):
    require(packed <= size + 65536)
    data = read(f, packed)
    if compressed:
        decoder = zlib.decompressobj()
        data = decoder.decompress(data, size + 1)
        require(decoder.eof and not decoder.unused_data)
    require(len(data) == size)
    return data


def chunks(data):
    i = 0
    while i < len(data):
        require(i + 12 <= len(data))
        tag, n = struct.unpack_from("<4sQ", data, i)
        i += 12
        require(n <= len(data) - i)
        yield tag, data[i : i + n]
        i += n


def entries(f):
    end = f.seek(0, 2)
    f.seek(0)
    require(read(f, len(MAGIC)) == MAGIC)
    available = MAX_INDEX
    for _ in range(64):
        pos = int.from_bytes(read(f, 8), "little")
        require(19 <= pos < end)
        f.seek(pos)
        flags = read(f, 1)[0]
        require(flags in (0, 1, 128, 129))
        packed = int.from_bytes(read(f, 8), "little")
        size = int.from_bytes(read(f, 8), "little") if flags & 1 else packed
        require(size <= available)
        available -= size
        data = block(f, packed, size, flags & 1)
        cursor = f.tell()
        for tag, body in chunks(data):
            if tag == b"File":
                yield body
        if not flags & 128:
            return
        f.seek(cursor)
    raise ValueError("XP3 索引链过长")


def metadata(body):
    fields = {k: v for k, v in chunks(body) if k in (b"info", b"segm", b"adlr")}
    info = fields.get(b"info", b"")
    require(len(info) >= 22)
    flags, size, packed, n = struct.unpack_from("<IQQH", info)
    require(0 < n <= 1024 and len(info) >= 22 + 2 * n)
    path = PurePosixPath(info[22 : 22 + 2 * n].decode("utf-16le").replace("\\", "/"))
    require(
        not path.is_absolute()
        and ".." not in path.parts
        and ":" not in str(path)
        and not any(ord(c) < 32 for c in str(path))
    )
    return path, flags, size, packed, fields


def contents(f, size, packed, fields):
    raw = fields.get(b"segm", b"")
    require(0 < len(raw) <= 4096 * SEGMENT.size and len(raw) % SEGMENT.size == 0)
    segments = list(SEGMENT.iter_unpack(raw))
    require(sum(s for _, _, s, _ in segments) == size <= MAX_FILE)
    require(sum(p for _, _, _, p in segments) == packed <= MAX_FILE + 65536)
    end = f.seek(0, 2)
    result = bytearray()
    for flag, pos, s, p in segments:
        require(flag in (0, 1) and pos + p <= end)
        f.seek(pos)
        result.extend(block(f, p, s, flag))
    if b"adlr" in fields:
        require(fields[b"adlr"] == struct.pack("<I", zlib.adler32(result)))
    return bytes(result)

import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from src.game_sources import scan
from src.live_reader import Matcher
from src.knowledge import Knowledge
from src.xp3 import MAGIC


def chunk(tag, data):
    return struct.pack("<4sQ", tag, len(data)) + data


def archive(rows, compressed=True, chain=False):
    header = MAGIC + struct.pack("<Q", 19)
    if chain:
        header += struct.pack("<BQ", 128, 0)
    content = bytearray()
    index = bytearray()
    for name, body, flag in rows:
        start = len(header) + 8 + len(content) if chain else len(header) + len(content)
        cut = len(body) // 2
        raw = body[:cut]
        packed = zlib.compress(body[cut:])
        content += raw + packed
        size = len(raw) + len(packed)
        info = struct.pack("<IQQH", flag, len(body), size, len(name)) + name.encode(
            "utf-16le"
        )
        segments = struct.pack("<IQQQ", 0, start, cut, cut) + struct.pack(
            "<IQQQ", 1, start + cut, len(body) - cut, len(packed)
        )
        index += chunk(
            b"File",
            chunk(b"info", info)
            + chunk(b"segm", segments)
            + chunk(b"adlr", struct.pack("<I", zlib.adler32(body))),
        )
    pos = len(header) + (8 if chain else 0) + len(content)
    header = (
        header[:-8] + struct.pack("<Q", pos)
        if not chain
        else header + struct.pack("<Q", pos)
    )
    if compressed:
        blob = zlib.compress(index)
        return header + content + struct.pack("<BQQ", 1, len(blob), len(index)) + blob
    return header + content + struct.pack("<BQ", 0, len(index)) + index


class XP3Test(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_chained_index_multisegment_and_knowledge(self):
        script = "【小林】\n今天去山上看星星。[p]".encode("utf-16")
        (self.root / "data.XP3").write_bytes(
            archive(
                [("剧情/第一幕.ks", script, 0), ("image.png", b"123", 0)], chain=True
            )
        )
        book, report = scan(self.root)
        key = "data.XP3!/剧情/第一幕.ks"
        self.assertEqual(book, {key: [["小林", "今天去山上看星星。"]]})
        self.assertEqual(report["xp3_scenes"], 1)
        self.assertEqual(Matcher(book).match("今天去山上看星星"), (key, 1))
        knowledge = Knowledge(self.root / "notes.sqlite3")
        knowledge.sync(book)
        self.assertEqual(knowledge.status()["total"], 1)
        self.assertFalse((self.root / "剧情").exists())

    def test_plain_index_partial_import(self):
        (self.root / "patch.xp3").write_bytes(
            archive(
                [
                    ("../bad.ks", b"no", 0),
                    ("bad.json", b"{", 0),
                    ("locked.ks", b"no", 0x80000000),
                    ("script.txt", "乙：出发".encode(), 0),
                ],
                False,
            )
        )
        book, report = scan(self.root)
        self.assertEqual(book, {"patch.xp3!/script.txt": [["乙", "出发"]]})
        self.assertEqual(report["xp3_protected"], 1)
        self.assertEqual(report["skipped"], 2)

    def test_broken_oversized_and_invalid_checksum(self):
        (self.root / "ok.txt").write_bytes(b"hello")
        (self.root / "broken.xp3").write_bytes(MAGIC)
        (self.root / "huge.xp3").write_bytes(
            MAGIC + struct.pack("<QBQQ", 19, 1, 5, 2**60)
        )
        blob = archive([("bad.ks", b"abcdef", 0)], False)
        (self.root / "corrupt.xp3").write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
        book, report = scan(self.root)
        self.assertEqual(list(book), ["ok.txt"])
        self.assertEqual(report["xp3_failed"], 2)
        self.assertEqual(report["skipped"], 1)

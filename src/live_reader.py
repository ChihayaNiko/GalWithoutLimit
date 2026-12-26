"""Match OCR locally. Persist a cursor, never the raw window capture."""

import os
import json
import logging
import subprocess
import threading
from collections import defaultdict
from .observer.memory import classify
from . import witch
from .observer.reader import clean
from .reading import RUN, library, normalize


class Matcher:
    def __init__(self, book):
        self.book = book
        self.hits = defaultdict(list)
        self.anchors = defaultdict(list)
        self.lines = {}
        for key, rows in book.items():
            self.lines[key] = [self.clean(t) for _, t in rows]
            for n, text in enumerate(self.lines[key], 1):
                if len(text) >= 4:
                    self.hits[text].append((key, n))
                if len(text) >= 7:
                    for token in {text[:3], text[-3:]}:
                        if len(self.anchors[token]) < 256:
                            self.anchors[token].append((key, n))
        self.reset()

    @staticmethod
    def clean(text):
        import unicodedata

        return normalize(unicodedata.normalize("NFKC", text)).casefold()

    def reset(self):
        self.tail = []
        self.candidates = []
        self.previous = None
        self.reason = ""

    def match(self, text, speaker=None):
        from difflib import SequenceMatcher

        if speaker == "未知":
            speaker = None
        text = self.clean(text)
        if self.previous == (speaker, text):
            return
        self.previous = (speaker, text)
        self.candidates = []
        self.reason = ""
        if len(text) < 4:
            return
        self.tail = (self.tail + [text])[-5:]
        hits = self.hits.get(text, [])
        if hits:
            for width in range(len(self.tail), 1, -1):
                if len(hits) == 1:
                    break
                matches = [
                    (k, n)
                    for k, n in hits
                    if n >= width and self.lines[k][n - width : n] == self.tail[-width:]
                ]
                if matches:
                    hits = matches
                    self.reason = "连续对白"
                    break
            if speaker and len(hits) > 1:
                matches = [(k, n) for k, n in hits if self.book[k][n - 1][0] == speaker]
                if matches:
                    hits = matches
                    self.reason = "说话人匹配"
            if len(hits) == 1:
                self.reason = self.reason or "精确匹配"
                return hits[0]
            self.candidates = [dict(key=k, n=n, score=100) for k, n in hits[:8]]
        elif 7 <= len(text) <= 200:
            ranked = []
            for k, n in set(
                self.anchors.get(text[:3], []) + self.anchors.get(text[-3:], [])
            ):
                line = self.lines[k][n - 1]
                if abs(len(line) - len(text)) > 3 or (
                    speaker and self.book[k][n - 1][0] != speaker
                ):
                    continue
                score = SequenceMatcher(None, text, line, autojunk=False).ratio()
                if score >= 0.84:
                    ranked.append((-score, k, n))
            self.candidates = [
                dict(key=k, n=n, score=round(-s * 100))
                for s, k, n in sorted(ranked)[:5]
            ]


class Watcher:
    def __init__(self):
        self.path = RUN / "last-position.json"
        self.latest = None
        self.phase = "等待游戏启动"
        self.process = None
        self.stopped = False
        self.pause_file = RUN / "watch.paused"
        self.enabled = not self.pause_file.exists()

    def toggle(self, enabled):
        if enabled:
            self.pause_file.unlink(missing_ok=True)
        else:
            self.pause_file.touch()
        self.enabled = enabled

    def status(self):
        return dict(phase=self.phase, latest=self.latest, enabled=self.enabled)

    def record(self, text, stamp, session, speaker=None):
        hit = self.matcher.match(text, speaker)
        if hit:
            key, n = hit
            cursor = dict(key=key, n=n, time=stamp, session=session)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cursor), encoding="utf8")
            tmp.replace(self.path)
            self.latest = cursor

    def initialize(self):
        self.matcher = Matcher(library())
        if self.path.exists():
            cursor = json.loads(self.path.read_text(encoding="utf8"))
            if cursor["n"] <= len(self.matcher.lines.get(cursor["key"], [])):
                self.latest = cursor
            return
        for folder in sorted(RUN.glob("observe-*")):
            try:
                with (folder / "frames.jsonl").open(encoding="utf-8-sig") as f:
                    if "千恋" not in json.loads(f.readline()).get("title", ""):
                        continue
                self.matcher.reset()
                for row in json.loads(
                    (folder / "timeline.json").read_text(encoding="utf8")
                ):
                    if row["kind"] in ("dialogue", "narration"):
                        self.record(row["text"], row["time_ms"], folder.name)
            except (ValueError, KeyError, OSError):
                continue

    def run(self):
        try:
            self.initialize()
            if os.name != "nt" or self.stopped:
                return
            # Read UTF-8 scripts explicitly under Windows PowerShell 5.1.
            script = RUN.parent / "src/observer/watch.ps1"
            self.process = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "& ([scriptblock]::Create([IO.File]::ReadAllText($env:GAL_WATCH))) "
                    + str(os.getpid()),
                ],
                env=dict(
                    os.environ,
                    GAL_EXE=getattr(self, "exe", ""),
                    GAL_WATCH=str(script),
                    GAL_PAUSE=str(self.pause_file),
                    GAL_OCR=str(getattr(self, "ocr_path", "")),
                ),
                stdout=subprocess.PIPE,
                encoding="utf8",
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if self.stopped:
                self.process.terminate()
                return
            session = None
            for line in self.process.stdout:
                line = line.strip()
                if line == "START":
                    self.matcher.reset()
                    session = None
                    self.phase = "正在读取" + getattr(self, "title", "千恋万花")
                elif line == "LANGUAGE":
                    self.phase = "缺少所选 Windows OCR 语言包，请安装或改为自动"
                elif line == "ERROR":
                    self.phase = "窗口识别失败，稍后重试"
                elif line == "END":
                    if self.phase.startswith("正在"):
                        self.phase = "等待游戏启动"
                elif line.startswith("{") and self.enabled:
                    frame = json.loads(line)
                    for field in ("lines", "dialogue"):
                        frame[field] = [clean(t) for t in frame[field]]
                    reader = witch.dialogue if getattr(self, 'witch', False) else classify
                    kind, speaker, text = reader(frame)
                    session = session or str(frame["time_ms"])
                    if kind in ("dialogue", "narration"):
                        self.record(text, frame["time_ms"], session, speaker)
            if not self.stopped:
                self.phase = "观察进程已退出"
        except Exception:
            logging.exception("Live reader")
            self.phase = "观察器异常"

    def start(self):
        threading.Thread(target=self.run, daemon=True, name="game-watch").start()

    def stop(self):
        self.stopped = True
        if self.process and self.process.poll() is None:
            self.process.terminate()


watcher = Watcher()

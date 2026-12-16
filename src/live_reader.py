"""Match OCR locally. Persist a cursor, never the raw window capture."""

import os
import json
import logging
import subprocess
import threading
from collections import defaultdict
from .observer.memory import classify
from .observer.reader import clean
from .reading import RUN, library, normalize


class Matcher:
    def __init__(self, book):
        self.hits = defaultdict(list)
        self.lines = {}
        for key, rows in book.items():
            self.lines[key] = [normalize(t) for _, t in rows]
            for n, text in enumerate(self.lines[key], 1):
                if len(text) >= 4:
                    self.hits[text].append((key, n))
        self.tail = []

    def match(self, text):
        text = normalize(text)
        if len(text) < 4 or self.tail[-1:] == [text]:
            return
        self.tail = (self.tail + [text])[-3:]
        hits = self.hits.get(text, [])
        for width in range(len(self.tail), 1, -1):
            if len(hits) <= 1:
                break
            matches = [
                (key, n)
                for key, n in hits
                if n >= width and self.lines[key][n - width : n] == self.tail[-width:]
            ]
            if matches:
                hits = matches
                break
        if len(hits) == 1:
            return hits[0]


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
        hit = self.matcher.match(text)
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
                self.matcher.tail = []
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
                    self.matcher.tail = []
                    session = None
                    self.phase = "正在读取" + getattr(self, "title", "千恋万花")
                elif line == "ERROR":
                    self.phase = "窗口识别失败，稍后重试"
                elif line == "END":
                    if self.phase.startswith("正在"):
                        self.phase = "等待游戏启动"
                elif line.startswith("{") and self.enabled:
                    frame = json.loads(line)
                    for field in ("lines", "dialogue"):
                        frame[field] = [clean(t) for t in frame[field]]
                    kind, speaker, text = classify(frame)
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

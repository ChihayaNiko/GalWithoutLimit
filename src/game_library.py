"""Registered local games. One book, cursor and SQLite vector file per source."""

import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
from .game_sources import scan
from .knowledge import Knowledge
from .story_index import RUN, StoryIndex
from .live_reader import Watcher, Matcher

ROOT = RUN / "games"
BUILD = threading.Lock()


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


class Game(Watcher):
    def __init__(self, source, base):
        super().__init__()
        self.source = source
        self.exe = (
            str(source)
            if source.is_file()
            or source.suffix.lower() == ".exe"
            and not source.exists()
            else ""
        )
        self.root = source.parent if self.exe else source
        self.id = hashlib.sha256(os.path.normcase(str(self.root)).encode()).hexdigest()[
            :24
        ]
        self.folder = base / self.id
        self.folder.mkdir(parents=True, exist_ok=True)
        self.title = self.root.name
        self.path = self.folder / "cursor.json"
        self.pause_file = self.folder / "paused"
        self.enabled = not self.pause_file.exists()
        self.index = StoryIndex(self.folder / "vectors.sqlite3")
        self.knowledge = Knowledge(self.folder / "knowledge.sqlite3")
        self.book = {}
        self.report = {}
        self.matcher = Matcher({})
        self.last_seen = None
        self.guard = threading.RLock()
        self.pending = threading.Event()
        self.scanning = False
        self.phase = "等待游戏启动" if self.exe else "目录模式"
        self.error = ""
        self.log = self.folder / "observations.jsonl"
        self.observed = {}
        if self.log.exists():
            with self.log.open(encoding="utf8") as stream:
                for line in stream:
                    try:
                        key, w, t = json.loads(line)
                        self.observed.setdefault(key, []).append([w, t])
                    except ValueError:
                        continue
        self.book = dict(self.observed)

    def initialize(self):
        pass

    def update(self):
        with self.guard:
            if self.scanning:
                return
            self.scanning = True

        def job():
            try:
                scripts, report = scan(self.root)
                matcher = Matcher(scripts)
                with self.guard:
                    self.book = {**scripts, **self.observed}
                    self.report = report
                    self.matcher = matcher
                    self.error = ""
                    if self.path.exists():
                        last = json.loads(self.path.read_text(encoding="utf8"))
                        self.latest = (
                            last
                            if last["n"] <= len(self.book.get(last["key"], []))
                            else None
                        )
                    self.index.ready = False
                    self.pending.set()
            except Exception:
                logging.exception("Game scan")
                self.error = "扫描失败，请检查目录位置和权限"
            finally:
                self.scanning = False

        threading.Thread(target=job, daemon=True).start()

    def worker(self):
        while not self.stopped:
            self.pending.wait()
            if self.stopped:
                return
            with BUILD:
                with self.guard:
                    self.pending.clear()
                    snapshot = {k: list(rows) for k, rows in self.book.items()}
                try:
                    self.knowledge.sync(
                        snapshot, self.latest["key"] if self.latest else None
                    )
                except Exception:
                    logging.exception("Knowledge sync")
                    self.knowledge.state = "资料同步失败"
                try:
                    self.index.build(snapshot, self.index.encoder)
                    self.error = ""
                except Exception:
                    logging.exception("Game index")
                    self.error = "建库失败，请运行 setup-reading.ps1 后重试"
            threading.Event().wait(1)

    def start(self):
        self.update()
        threading.Thread(target=self.worker, daemon=True).start()
        if self.exe:
            super().start()

    def stop(self):
        self.knowledge.stop()
        super().stop()
        self.pending.set()

    def record(self, text, stamp, session, speaker="旁白"):
        with self.guard:
            if self.last_seen == (session, speaker, text):
                return
            self.last_seen = (session, speaker, text)
            hit = self.matcher.match(text)
            if hit:
                key, n = hit
            else:
                key = "OCR · " + session
                rows = self.observed.setdefault(key, [])
                row = [speaker or "旁白", text]
                if rows and rows[-1] == row:
                    return
                with self.log.open("a", encoding="utf8") as f:
                    f.write(json.dumps([key, *row], ensure_ascii=False) + "\n")
                rows.append(row)
                self.book[key] = rows
                n = len(rows)
                self.pending.set()
            self.latest = dict(key=key, n=n, time=stamp, session=session)
            save(self.path, self.latest)

    def status(self):
        with self.guard:
            state = {**super().status(), **self.index.state, **self.report}
            if self.scanning:
                state["stage"] = "扫描中"
            elif self.error:
                state["stage"] = self.error
            elif not self.book:
                state["stage"] = (
                    "暂无可读文本，等待窗口对白"
                    if self.exe
                    else "未发现可读剧本，请改选游戏 EXE"
                )
            return dict(
                **state,
                scenes={k: len(v) for k, v in self.book.items()},
                live=bool(self.exe)
            )


class Catalog:
    def __init__(self, base=ROOT):
        self.base = base
        self.games = {}
        self.running = False
        self.lock = threading.Lock()

    def register(self, source, start=True):
        source = Path(source).resolve()
        if not source.is_dir() and not (
            source.is_file() and source.suffix.lower() == ".exe"
        ):
            raise ValueError("请选择游戏目录或 EXE")
        if source.parent == source:
            raise ValueError("请选择具体的游戏目录")
        with self.lock:
            game = Game(source, self.base)
            old = self.games.get(game.id)
            if old and (old.source == source or not game.exe):
                old.update()
                return old
            if old:
                old.stop()
            save(game.folder / "source.json", str(source))
            self.games[game.id] = game
            if start:
                if self.running:
                    game.knowledge.start()
                game.start()
            return game

    def start(self):
        self.running = True
        for path in self.base.glob("*/source.json"):
            try:
                game = Game(
                    Path(json.loads(path.read_text(encoding="utf8"))), self.base
                )
                self.games[game.id] = game
                game.knowledge.start()
                game.start()
            except Exception:
                logging.exception("Game registration")

    def choose(self, mode):
        if mode not in ("exe", "folder"):
            raise ValueError("无效导入方式")
        result = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                str(Path(__file__).with_name("pick_game.py")),
                mode,
            ],
            capture_output=True,
            encoding="utf8",
        )
        if result.returncode:
            raise RuntimeError("无法打开本机选择器，请使用命令行登记游戏。")
        path = result.stdout.strip()
        return self.register(path).id if path else None

    def stop(self):
        for game in list(self.games.values()):
            game.stop()


catalog = Catalog()

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="登记游戏目录或游戏 EXE，后台建库")
    parser.add_argument("source")
    game = catalog.register(parser.parse_args().source, start=False)
    print(game.title, game.id, "已登记，重启服务将自动建库")

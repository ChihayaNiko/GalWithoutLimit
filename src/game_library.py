"""Registered local games. One book, cursor and SQLite vector file per source."""

import hashlib
import uuid
from contextlib import closing
from .storage import LOCK, readonly
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
from .game_sources import scan
from . import witch
from .incremental import OcrBuffer
from .story_chunks import scene_boundary
from .knowledge import Knowledge
from .story_index import RUN, StoryIndex
from .live_reader import Watcher, Matcher

ROOT = RUN / "games"
BUILD = threading.Lock()


def save(path, obj):
    tmp = path.with_suffix(".tmp")
    with LOCK:
        tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf8")
        tmp.replace(path)


def game_id(base, root):
    # source.json is authoritative, including pre-UUID folders.
    for file in base.glob("*/source.json"):
        try:
            source = Path(json.loads(file.read_text("utf8")))
            previous = source.parent if source.suffix.lower() == ".exe" else source
            if previous == root:
                return file.parent.name
        except (OSError, ValueError, TypeError):
            continue
    legacy = hashlib.sha256(os.path.normcase(str(root)).encode()).hexdigest()[:24]
    if (base / legacy).is_dir() and not (base / legacy / "source.json").exists():
        return legacy
    return uuid.uuid4().hex


def fingerprint(scripts):
    h = hashlib.sha256()
    for k in sorted(scripts):
        h.update(
            json.dumps(
                [k, scripts[k]], ensure_ascii=False, separators=(",", ":")
            ).encode()
        )
    return h.hexdigest()


class Game(Watcher):
    def __init__(self, source, base, ident=None):
        super().__init__()
        source = source.resolve()
        self.source = source
        self.exe = (
            str(source)
            if source.is_file()
            or source.suffix.lower() == ".exe"
            and not source.exists()
            else ""
        )
        self.root = source.parent if self.exe else source
        self.id = ident or game_id(base, self.root)
        self.sync_allowed = False
        self.folder = base / self.id
        self.folder.mkdir(parents=True, exist_ok=True)
        self.witch = witch.matches(self.exe)
        self.title = witch.TITLE if self.witch else self.root.name
        self.path = self.folder / "cursor.json"
        self.pause_file = self.folder / "paused"
        self.enabled = not self.pause_file.exists()
        self.index = StoryIndex(
            self.folder / "vectors.sqlite3", self.folder / "worldlines.sqlite3"
        )
        self.knowledge = Knowledge(self.folder / "knowledge.sqlite3")
        self.book = {}
        self.report = {}
        self.matcher = Matcher({})
        self.routes = {}
        self.frame_id = 0
        self.ocr_path = self.folder / "ocr.json"
        self.ocr = dict(language="auto", top=65)
        if self.ocr_path.is_file():
            try:
                saved = json.loads(self.ocr_path.read_text("utf8"))
                if isinstance(saved, dict):
                    self.ocr = self.ocr_options(saved)
            except (ValueError, OSError):
                pass
        self.last_seen = None
        self.guard = threading.RLock()
        self.pending = threading.Event()
        self.buffer = OcrBuffer()
        self.rebuild_requested = False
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

    def remember(self, scripts, report):
        if not scripts:
            # OCR-only games must keep syncing across restarts.
            if (
                self.folder / "identity.json"
            ).exists() or not self.knowledge.path.exists():
                return False
            with closing(readonly(self.knowledge.path)) as db:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='source_lines'"
                ).fetchone():
                    return not db.execute(
                        "SELECT 1 FROM source_lines WHERE scene NOT LIKE 'OCR · %' LIMIT 1"
                    ).fetchone()
            return False
        manifest = self.folder / "identity.json"
        old = json.loads(manifest.read_text("utf8")) if manifest.exists() else {}
        seen = set(old.get("scenes", []))
        if not old and self.knowledge.path.exists():
            with closing(readonly(self.knowledge.path)) as db:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE name='source_lines'"
                ).fetchone():
                    seen = {
                        row[0]
                        for row in db.execute("SELECT DISTINCT scene FROM source_lines")
                        if not row[0].startswith("OCR · ")
                    }
        if (
            seen
            and (report.get("xp3_failed") or report.get("skipped"))
            and old.get("current") != fingerprint(scripts)
        ):
            return False
        if seen - scripts.keys():
            return False
        current = fingerprint(scripts)
        versions = list(dict.fromkeys([*old.get("versions", []), current]))
        save(
            manifest,
            dict(
                id=self.id, scenes=sorted(scripts), versions=versions, current=current
            ),
        )
        return True

    def initialize(self):
        pass

    def update(self):
        with self.guard:
            if self.scanning:
                return
            self.scanning = True

        def job():
            try:
                routes = {}
                scripts, report = scan(self.root, routes)
                if self.witch:
                    witch.attach(self.folder, scripts)
                matcher = Matcher(scripts)
                with self.guard:
                    if self.stopped:
                        return
                    self.sync_allowed = self.remember(scripts, report)
                    if (
                        not scripts
                        and not (self.folder / "identity.json").exists()
                        and not self.knowledge.path.exists()
                    ):
                        self.sync_allowed = True
                    self.book = {**scripts, **self.observed}
                    self.report = report
                    self.matcher = matcher
                    self.routes = routes
                    self.last_seen = None
                    self.frame_id += 1
                    self.error = (
                        ""
                        if self.sync_allowed
                        else "扫描缺少历史场景，保留旧资料，暂停更新。请核对目录后重新扫描。"
                    )
                    if self.path.exists():
                        last = json.loads(self.path.read_text(encoding="utf8"))
                        self.latest = (
                            last
                            if 1 <= last["n"] <= len(self.book.get(last["key"], []))
                            and (
                                "signature" not in last
                                or last["signature"]
                                == self.signature(last["key"], last["n"])
                            )
                            else None
                        )
                    self.buffer = OcrBuffer()
                    self.pending.set()
            except Exception:
                logging.exception("Game scan")
                self.error = "扫描失败，请检查目录位置和权限"
            finally:
                self.scanning = False

        threading.Thread(target=job, daemon=True).start()

    def import_witch(self, data):
        if not self.witch:
            raise ValueError("请选择魔女的夜宴游戏程序。")
        incoming = witch.parse(data.get("text"), data.get("name"))
        with self.guard:
            if self.stopped or self.scanning or not self.sync_allowed:
                raise ValueError("请先完成扫描并核对安装位置。")
            extra = {}
            witch.attach(self.folder, extra)
            if any(k in self.book and extra.get(k) != rows for k, rows in incoming.items()):
                raise ValueError("存在同名但内容不同的场景，未覆盖原有资料。")
            added = {k: v for k, v in incoming.items() if k not in extra}
            if added:
                extra.update(added)
                if len(extra) > 2000 or sum(map(len, extra.values())) > 100000:
                    raise ValueError("补充剧本总量超过限制。")
                scripts = {k: v for k, v in self.book.items() if k not in self.observed}
                scripts.update(added)
                matcher = Matcher(scripts)
                with LOCK:
                    save(self.folder / witch.FILE, extra)
                    self.remember(scripts, {})
                self.book = {**scripts, **self.observed}
                self.matcher = matcher
                self.frame_id += 1
                self.last_seen = None
                self.pending.set()
            return dict(added=len(added), lines=sum(map(len, added.values())))

    def rebuild_index(self):
        with self.guard:
            if self.scanning or self.stopped or not self.sync_allowed or not self.book:
                raise ValueError("请先完成游戏扫描并核对剧本目录。")
            if self.rebuild_requested:
                return
            self.rebuild_requested = True
            self.error = ""
            self.index.state.update(stage="等待重建剧情索引")
            self.pending.set()

    def worker(self):
        failures = 0
        synced = None
        while not self.stopped:
            self.pending.wait()
            if self.stopped:
                return
            with self.guard:
                delay = 0 if self.rebuild_requested else self.buffer.delay()
                if delay:
                    self.pending.clear()
            if delay:
                self.pending.wait(delay)
                self.pending.set()
                continue
            with BUILD:
                with self.guard:
                    self.pending.clear()
                    if not self.sync_allowed or self.stopped:
                        continue
                    force, self.rebuild_requested = self.rebuild_requested, False
                    priority = self.buffer.scene or (
                        self.latest["key"] if self.latest else None
                    )
                    current = self.book
                    dirty = (
                        self.buffer.scenes
                        if synced is current and self.buffer.count and not force
                        else None
                    )
                    synced = None
                    self.buffer = OcrBuffer()
                    snapshot = {
                        k: list(rows) if k in self.observed else rows
                        for k, rows in current.items()
                    }
                knowledge_ok = False
                try:
                    self.knowledge.sync(snapshot, priority, changed=dirty)
                    knowledge_ok = True
                except Exception:
                    logging.exception("Knowledge sync")
                    self.knowledge.state = "资料同步失败"
                try:
                    self.index.build(
                        snapshot,
                        self.index.encoder,
                        force=force,
                        priority=priority,
                        dirty=dirty,
                    )
                    if knowledge_ok:
                        synced = current
                    failures = 0
                    self.error = ""
                except Exception:
                    logging.exception("Game index")
                    self.error = "建库失败，请检查完整配置并重建剧情索引"
                    failures += 1
                    self.index.state.update(
                        stage="等待重试" if failures <= 3 else "索引更新暂停"
                    )
            if 0 < failures <= 3:
                self.pending.wait(2**failures)
                self.pending.set()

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
            if not self.last_seen or self.last_seen[0] != session:
                self.matcher.reset()
            if self.matcher.previous == (
                None if speaker == "未知" else speaker,
                self.matcher.clean(text),
            ):
                return
            self.last_seen = (session, speaker, text)
            self.frame_id += 1
            hit = self.matcher.match(text, speaker)
            if self.matcher.candidates:
                return
            if hit:
                key, n = hit
                self.buffer.deadline = 0
            else:
                key = "OCR · " + session
                rows = self.observed.setdefault(key, [])
                row = [speaker or "旁白", text]
                if rows and rows[-1] == row:
                    return
                with LOCK, self.log.open("a", encoding="utf8") as f:
                    f.write(json.dumps([key, *row], ensure_ascii=False) + "\n")
                rows.append(row)
                self.book[key] = rows
                n = len(rows)
                self.buffer.add(key, scene_boundary(*row))
                self.pending.set()
            self.latest = dict(
                signature=self.signature(key, n),
                key=key,
                n=n,
                time=stamp,
                session=session,
                reason=self.matcher.reason or "仅 OCR 记录",
            )
            save(self.path, self.latest)

    def signature(self, key, n):
        return hashlib.sha256(json.dumps(self.book[key][n - 1]).encode()).hexdigest()

    @staticmethod
    def ocr_options(data):
        language, top = data.get("language"), data.get("top")
        if (
            language not in ("auto", "zh-Hans", "ja")
            or type(top) is not int
            or not 0 <= top <= 90
        ):
            raise ValueError("请选择自动、中文或日语，起始高度为 0 到 90")
        return dict(language=language, top=top)

    def configure_ocr(self, data):
        opts = self.ocr_options(data)
        with self.guard:
            save(self.ocr_path, opts)
            self.ocr = opts
            self.frame_id += 1
            self.matcher.reset()
            self.last_seen = None
            return opts

    def confirm_position(self, data):
        import time

        with self.guard:
            hit = (data.get("key"), data.get("n"))
            if (
                data.get("frame") != self.frame_id
                or type(hit[1]) is not int
                or not any((c["key"], c["n"]) == hit for c in self.matcher.candidates)
            ):
                raise ValueError("识别位置已变化，请重新选择")
            cursor = dict(
                signature=self.signature(*hit),
                key=hit[0],
                n=hit[1],
                time=int(time.time() * 1000),
                session=self.last_seen[0],
                reason="手动确认",
            )
            save(self.path, cursor)
            self.latest = cursor
            self.matcher.reset()
            self.matcher.tail = [self.matcher.lines[hit[0]][hit[1] - 1]]
            return cursor

    def status(self):
        with self.guard:
            state = {
                **super().status(),
                **self.index.state,
                **self.report,
                "buffered": self.buffer.count,
            }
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
                live=bool(self.exe),
                witch=self.witch,
                ocr=self.ocr,
                frame=self.frame_id,
                candidates=self.matcher.candidates,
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
                    Path(json.loads(path.read_text(encoding="utf8"))),
                    self.base,
                    path.parent.name,
                )
                self.games[game.id] = game
                game.knowledge.start()
                game.start()
            except Exception:
                logging.exception("Game registration")

    def relink(self, ident, source, start=True):
        source = Path(source).resolve()
        with self.lock:
            old = self.games.get(ident)
            if not old or old.scanning:
                raise ValueError("请等原游戏扫描结束后再关联。")
            if bool(old.exe) != source.is_file() or (
                old.exe and source.suffix.lower() != ".exe"
            ):
                raise ValueError("请选择相同类型的游戏目录或 EXE。")
            root = source.parent if old.exe else source
            if any(g.id != ident and g.root == root for g in self.games.values()):
                raise ValueError("此位置已登记为另一游戏，未合并。")
            scripts, _ = scan(root)
            if old.witch:
                if not witch.matches(source):
                    raise ValueError("请选择 SabbatOfTheWitch.exe。")
                if scripts:
                    witch.attach(old.folder, scripts)
            path = old.folder / "identity.json"
            if path.exists():
                expected = json.loads(path.read_text("utf8"))["current"]
            elif old.knowledge.path.exists():
                with closing(readonly(old.knowledge.path)) as db:
                    rows = {}
                    for scene, speaker, body in db.execute(
                        "SELECT scene,speaker,body FROM source_lines ORDER BY scene,num"
                    ):
                        if not scene.startswith("OCR · "):
                            rows.setdefault(scene, []).append([speaker, body])
                    expected = fingerprint(rows)
            else:
                raise ValueError("缺少可验证的旧剧本，无法安全关联。")
            if not scripts or fingerprint(scripts) != expected:
                raise ValueError("新目录剧本不匹配，原登记未改变。")
            game = Game(source, self.base, ident)
            save(game.folder / "source.json", str(source))
            old.stop()
            self.games[ident] = game
            if start:
                if self.running:
                    game.knowledge.start()
                game.start()
            return game

    def choose(self, mode, relink=None):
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
        if not path:
            return None
        return (self.relink(relink, path) if relink else self.register(path)).id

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

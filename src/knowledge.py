"""Local, resumable extraction. Raw lines and model observations never overwrite one another."""

import hashlib
import json
import logging
import sqlite3
import threading
from contextlib import closing
from .local_qwen import MODEL, WEIGHTS, RUN, ask

VERSION = MODEL + "/notes-v1"
KINDS = ("关系", "变化", "事件")


def windows(lines):
    # Each block gets earlier context, never later context.
    start = 1
    while start <= len(lines):
        end = min(start + (7 if start == 1 else 23), len(lines))
        first = max(1, start - 8)
        raw = json.dumps(lines[first - 1 : end], ensure_ascii=False)
        digest = hashlib.sha256((VERSION + raw).encode()).hexdigest()
        yield start, first, end, digest
        start = end + 1


def extract(lines, first, start, end):
    material = "\n".join(
        f"{i} {w[:30]}：{t[:130]}" for i, (w, t) in enumerate(lines, first)
    )
    prompt = f"""整理游戏剧情资料，只分析给定行。第{start}至{end}行为新增内容，前面的行仅供比较。
仅输出 JSON 对象，格式 {{"notes":[{{"kind":"关系","people":["甲","乙"],"summary":"两人约定共同守夜","refs":[1,2]}}]}}。
kind只允许关系、变化、事件。关系需要两位具名说话人和具体互动。变化指同一人物前后表现出的态度或性格变化，需要前后两行证据，身份、职责或地点的改变本身不算性格变化，写清从什么变为什么，区分短时情绪与长期性格。事件只记录影响后续的行动、决定和转折。people只能使用材料中出现的说话人原名，不含旁白，事件可为空。refs必须为真实行号，至少一个新增行。每类至多两条，摘要不超过60字。无依据用空数组，不编造。
材料：
{material}"""
    for attempt in range(3):
        if attempt == 2:
            prompt = f"""从第{start}至{end}行只选一个最重要的事件，引用真实行号。只返回 JSON：{{"notes":[{{"kind":"事件","people":[],"summary":"一句话概括","refs":[行号]}}]}}。没有关键事件则返回 {{"notes":[]}}。
{material}"""
        raw = ask(prompt, 900 if attempt < 2 else 260)
        try:
            items = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])["notes"]
            if not isinstance(items, list):
                raise ValueError
            notes = []
            names = {w for w, _ in lines} - {"旁白", "未知", ""}
            for item in items:
                if not isinstance(item, dict):
                    continue
                kind, people, summary, refs = (
                    item.get(k) for k in ("kind", "people", "summary", "refs")
                )
                if (
                    kind not in KINDS
                    or not isinstance(summary, str)
                    or not 1 <= len(summary.strip()) <= 160
                ):
                    continue
                if not isinstance(people, list) or not all(
                    isinstance(p, str) and p in names for p in people
                ):
                    continue
                if (
                    not isinstance(refs, list)
                    or not refs
                    or not all(type(i) == int and first <= i <= end for i in refs)
                ):
                    continue
                refs = sorted(set(refs))
                people = list(dict.fromkeys(people))
                if (
                    refs[-1] < start
                    or len(people) < {"关系": 2, "变化": 1, "事件": 0}[kind]
                ):
                    continue
                if kind == "变化" and len(refs) < 2:
                    continue
                if sum(n["kind"] == kind for n in notes) < 2 and not any(
                    n["summary"] == summary for n in notes
                ):
                    notes.append(
                        dict(kind=kind, people=people, summary=summary, refs=refs)
                    )
            if not items or notes:
                return notes
        except (ValueError, KeyError, TypeError):
            pass
        prompt += '\n请检查 JSON、行号和人物姓名，无法确认时输出 {"notes":[]}。'
    raise ValueError("无有效结构化输出")


class Knowledge:
    def __init__(self, path):
        self.path = path
        self.flag = path.with_suffix(".paused")
        self.wake = threading.Event()
        self.stop_event = threading.Event()
        self.thread = None
        self.priority = None
        self.state = "等待资料"
        self.guard = threading.Lock()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def sync(self, book, priority=None):
        self.priority = priority or self.priority
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS source_lines(scene TEXT,num INTEGER,speaker TEXT,body TEXT,PRIMARY KEY(scene,num));
            CREATE TABLE IF NOT EXISTS blocks(scene TEXT,start INTEGER,first INTEGER,last INTEGER,digest TEXT,state TEXT,PRIMARY KEY(scene,start));
            CREATE TABLE IF NOT EXISTS notes(scene TEXT,start INTEGER,kind TEXT,people TEXT,summary TEXT,refs TEXT,model TEXT,
              FOREIGN KEY(scene,start) REFERENCES blocks(scene,start) ON DELETE CASCADE);
            CREATE INDEX IF NOT EXISTS note_lookup ON notes(scene,start);
            CREATE INDEX IF NOT EXISTS queue ON blocks(state,scene,start);
            """)
            saved = {
                (s, a): h
                for s, a, h in db.execute("SELECT scene,start,digest FROM blocks")
            }
            with db:
                for key, lines in book.items():
                    for start, first, end, digest in windows(lines):
                        if saved.pop((key, start), None) == digest:
                            continue
                        db.execute(
                            "INSERT OR REPLACE INTO blocks VALUES(?,?,?,?,?,'pending')",
                            (key, start, first, end, digest),
                        )
                        db.executemany(
                            "INSERT OR REPLACE INTO source_lines VALUES(?,?,?,?)",
                            [(key, i, *lines[i - 1]) for i in range(start, end + 1)],
                        )
                    db.execute(
                        "DELETE FROM source_lines WHERE scene=? AND num>?",
                        (key, len(lines)),
                    )
                for key, start in saved:
                    db.execute(
                        "DELETE FROM blocks WHERE scene=? AND start=?", (key, start)
                    )
                    if key not in book:
                        db.execute("DELETE FROM source_lines WHERE scene=?", (key,))
        self.wake.set()

    def step(self, reader=extract):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT scene,start,first,last,digest FROM blocks WHERE state='pending' ORDER BY scene=? DESC,rowid LIMIT 1",
                (self.priority,),
            ).fetchone()
            if not row:
                return False
            key, start, first, end, digest = row
            lines = db.execute(
                "SELECT speaker,body FROM source_lines WHERE scene=? AND num BETWEEN ? AND ? ORDER BY num",
                (key, first, end),
            ).fetchall()
            try:
                notes = reader(lines, first, start, end)
                state = "done"
            except ValueError:
                notes = []
                state = "failed"
            with db:
                changed = db.execute(
                    "UPDATE blocks SET state=? WHERE scene=? AND start=? AND digest=? AND state='pending'",
                    (state, key, start, digest),
                ).rowcount
                if changed:
                    db.executemany(
                        "INSERT INTO notes VALUES(?,?,?,?,?,?,?)",
                        [
                            (
                                key,
                                start,
                                n["kind"],
                                json.dumps(n["people"], ensure_ascii=False),
                                n["summary"],
                                json.dumps(n["refs"]),
                                VERSION,
                            )
                            for n in notes
                        ],
                    )
            return True

    def read(self, key, n, limit=60):
        if not self.path.exists():
            return []
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT kind,people,summary,refs FROM notes JOIN blocks USING(scene,start)
            WHERE scene=? AND last<=? ORDER BY start DESC,notes.rowid DESC LIMIT ?""",
                (key, n, limit),
            )
            result = []
            for kind, people, summary, refs in rows:
                refs = json.loads(refs)
                evidence = [
                    db.execute(
                        "SELECT speaker,body FROM source_lines WHERE scene=? AND num=?",
                        (key, i),
                    ).fetchone()
                    for i in refs
                ]
                if all(evidence):
                    result.append(
                        dict(
                            kind=kind,
                            people=json.loads(people),
                            summary=summary,
                            refs=refs,
                            evidence=evidence,
                        )
                    )
            return result

    def status(self):
        counts = {}
        if self.path.exists():
            with closing(self.connect()) as db:
                counts = dict(
                    db.execute("SELECT state,count(*) FROM blocks GROUP BY state")
                )
        return dict(
            stage="已暂停" if self.flag.exists() else self.state,
            done=counts.get("done", 0),
            total=sum(counts.values()),
            failed=counts.get("failed", 0),
            paused=self.flag.exists(),
        )

    def toggle(self, on):
        if on:
            self.flag.unlink(missing_ok=True)
            if self.path.exists():
                with closing(self.connect()) as db, db:
                    db.execute("UPDATE blocks SET state='pending' WHERE state='failed'")
            self.wake.set()
        else:
            self.flag.touch()

    def run(self):
        while not self.stop_event.is_set():
            self.wake.wait()
            self.wake.clear()
            if self.stop_event.is_set():
                break
            if not WEIGHTS.exists():
                self.state = "未安装本地千问"
                continue
            try:
                while not self.flag.exists() and not self.stop_event.is_set():
                    self.state = "千问分析中"
                    if not self.step():
                        self.state = "队列已处理"
                        break
                    self.stop_event.wait(0.6)
            except Exception:
                logging.exception("Knowledge extraction")
                self.state = "分析中断，请检查本地模型后重试"

    def start(self):
        with self.guard:
            if self.thread:
                return
            self.thread = threading.Thread(
                target=self.run, daemon=True, name="knowledge"
            )
            self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake.set()


legacy = Knowledge(RUN / "knowledge.sqlite3")

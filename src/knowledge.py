"""Local, resumable extraction. Raw lines and model observations never overwrite one another."""

import hashlib
import json
import logging
import sqlite3
import threading
from contextlib import closing
from . import profiles, knowledge_agent, profile_agent, profile_jobs, knowledge_versions
from .local_qwen import MODEL, WEIGHTS, RUN, ask

VERSION = MODEL + "/notes-v1"
PORTRAIT_VERSION = 2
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
    """Standalone legacy extraction for offline labels. Web jobs use knowledge_agent.run."""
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

    def sync(self, book, priority=None, *, changed=None):
        self.priority = priority or self.priority
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='knowledge_schema'").fetchone():
                if db.execute("SELECT version FROM knowledge_schema").fetchone()[0] != knowledge_versions.SCHEMA:
                    raise ValueError("知识库版本不兼容，请升级程序。")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
            CREATE TABLE IF NOT EXISTS source_lines(scene TEXT,num INTEGER,speaker TEXT,body TEXT,PRIMARY KEY(scene,num));
            CREATE TABLE IF NOT EXISTS blocks(scene TEXT,start INTEGER,first INTEGER,last INTEGER,digest TEXT,state TEXT,PRIMARY KEY(scene,start));
            CREATE TABLE IF NOT EXISTS notes(scene TEXT,start INTEGER,kind TEXT,people TEXT,summary TEXT,refs TEXT,model TEXT,
              FOREIGN KEY(scene,start) REFERENCES blocks(scene,start) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS portraits(scene TEXT,start INTEGER,state TEXT,facts TEXT,
              PRIMARY KEY(scene,start), FOREIGN KEY(scene,start) REFERENCES blocks(scene,start) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS agent1_facts(
              id INTEGER PRIMARY KEY AUTOINCREMENT,scene TEXT,start INTEGER,body TEXT,confirmed INTEGER,
              FOREIGN KEY(scene,start) REFERENCES blocks(scene,start) ON DELETE CASCADE);
            CREATE INDEX IF NOT EXISTS agent1_lookup ON agent1_facts(scene,start);
            CREATE TABLE IF NOT EXISTS agent1_runs(
              scene TEXT,start INTEGER,trace TEXT,PRIMARY KEY(scene,start),
              FOREIGN KEY(scene,start) REFERENCES blocks(scene,start) ON DELETE CASCADE);
            CREATE INDEX IF NOT EXISTS note_lookup ON notes(scene,start);
            CREATE INDEX IF NOT EXISTS queue ON blocks(state,scene,start);
            """)
            if "revision" not in {
                row[1] for row in db.execute("PRAGMA table_info(portraits)")
            }:
                db.execute(
                    "ALTER TABLE portraits ADD COLUMN revision INTEGER DEFAULT 1"
                )
            db.executescript(profile_jobs.DDL)
            db.execute("BEGIN IMMEDIATE")
            saved = {
                (s, a): h
                for s, a, h in db.execute("SELECT scene,start,digest FROM blocks")
                if changed is None or s in changed
            }
            with db:
                knowledge_versions.install(db)
                for key, lines in book.items():
                    if changed is not None and key not in changed:
                        continue
                    # Later investigations can depend on any earlier scene line.
                    dirty = False
                    for start, first, end, digest in windows(lines):
                        if saved.pop((key, start), None) == digest and not dirty:
                            continue
                        dirty = True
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

    def step(self, reader=None):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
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
            trace = {"model": MODEL}
            facts = []
            # Keep a single read snapshot for MCP. Rescans can still write in WAL mode.
            dependency = "SELECT start,digest FROM blocks WHERE scene=? AND start<=? ORDER BY start"
            snapshot = db.execute(dependency, (key, start)).fetchall()
            try:
                if reader is None:
                    facts = knowledge_agent.run(
                        db, key, lines, first, start, end, ask, trace
                    )
                    notes = [
                        f for f in facts if f["certainty"] in ("explicit", "observed")
                    ]
                else:
                    notes = reader(lines, first, start, end)
                state = "done"
            except ValueError:
                notes = []
                state = "failed"
            db.commit()
            with db:
                db.execute("BEGIN IMMEDIATE")
                if snapshot != db.execute(dependency, (key, start)).fetchall():
                    return True
                changed = db.execute(
                    "UPDATE blocks SET state=? WHERE scene=? AND start=? AND digest=? AND state='pending'",
                    (state, key, start, digest),
                ).rowcount
                if changed:
                    version = VERSION
                    if reader is None:
                        version = MODEL + "/" + trace["revision"]
                        if state == "done":
                            signature = knowledge_versions.revisions()[0]
                            trace["pipeline"] = signature
                            db.execute("UPDATE knowledge_versions SET extraction=? WHERE scene=? AND start=?",
                                       (signature, key, start))
                        db.execute(
                            "INSERT OR REPLACE INTO agent1_runs VALUES(?,?,?)",
                            (key, start, json.dumps(trace, ensure_ascii=False)),
                        )
                        db.executemany(
                            "INSERT INTO agent1_facts(scene,start,body,confirmed) VALUES(?,?,?,?)",
                            [
                                (
                                    key,
                                    start,
                                    json.dumps(f, ensure_ascii=False),
                                    int(f in notes),
                                )
                                for f in facts
                            ],
                        )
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
                                version,
                            )
                            for n in notes
                        ],
                    )
            return True

    def consolidate_step(self):
        with closing(self.connect()) as db:
            return profile_jobs.consolidate(db, self.priority)

    def profile_step(self, analyzer=None):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            row = db.execute(
                """
                SELECT scene,start,first,last,digest FROM blocks b
                WHERE b.state='done' AND NOT EXISTS (
                    SELECT 1 FROM portraits p WHERE p.scene=b.scene AND p.start=b.start AND p.revision>=?)
                ORDER BY scene=? DESC,b.rowid LIMIT 1
            """,
                (PORTRAIT_VERSION, self.priority),
            ).fetchone()
            if not row:
                return False
            key, start, first, end, digest = row
            if (
                key != self.priority
                and db.execute(
                    "SELECT 1 FROM blocks WHERE scene=? AND state='pending' LIMIT 1",
                    (self.priority,),
                ).fetchone()
            ):
                return False
            lines = db.execute(
                "SELECT speaker,body FROM source_lines WHERE scene=? AND num BETWEEN ? AND ? ORDER BY num",
                (key, first, end),
            ).fetchall()
            notes = [
                dict(kind=k, summary=t, refs=json.loads(r))
                for k, t, r in db.execute(
                    "SELECT kind,summary,refs FROM notes WHERE scene=? AND start=?",
                    (key, start),
                )
            ]
            prior = db.execute(
                "SELECT facts FROM portraits WHERE scene=? AND start=?", (key, start)
            ).fetchone()
            before = profile_jobs.snapshot(db, key, start)
            trace = {"model": MODEL}
            observations = []
            self.state = "千问建立人物档案中"
            try:
                if analyzer is None:
                    observations = profile_agent.run(
                        db, key, first, start, end, notes, trace
                    )
                    facts = profile_agent.visible(observations)
                else:
                    facts = analyzer(lines, first, start, end, notes)
                state = "done"
            except ValueError:
                facts, state = [], "failed"
            previous = json.loads(prior[0]) if prior else []
            if previous:
                facts = previous + [
                    f for f in facts
                    if profiles.FIELDS[f["field"]] == "心理动机" and f not in previous
                ]
            db.commit()
            with db:
                db.execute("BEGIN IMMEDIATE")
                if before != profile_jobs.snapshot(db, key, start):
                    return True
                if db.execute(
                    "SELECT 1 FROM portraits WHERE scene=? AND start=? AND revision>=?",
                    (key, start, PORTRAIT_VERSION),
                ).fetchone():
                    return True
                if analyzer is None:
                    if state == "done" and not previous:
                        signature = knowledge_versions.revisions()[1]
                        trace["pipeline"] = signature
                        db.execute("UPDATE knowledge_versions SET profile=? WHERE scene=? AND start=?",
                                   (signature, key, start))
                    db.execute(
                        "INSERT OR REPLACE INTO agent2_runs VALUES(?,?,'',?,?,?)",
                        (
                            key,
                            start,
                            state,
                            json.dumps(observations, ensure_ascii=False),
                            json.dumps(trace, ensure_ascii=False),
                        ),
                    )
                    if state == "done":
                        profile_jobs.enqueue(db, key, start, end, observations)
                db.execute(
                    """INSERT OR REPLACE INTO portraits(scene,start,state,facts,revision)
                    SELECT scene,start,?,?,? FROM blocks
                    WHERE scene=? AND start=? AND digest=? AND state='done'""",
                    (
                        state,
                        json.dumps(facts, ensure_ascii=False),
                        PORTRAIT_VERSION,
                        key,
                        start,
                        digest,
                    ),
                )
            return True

    @staticmethod
    def _history_guard(db):
        # A partial route may exclude the scene prefix used by a tool or its
        # transitive dependencies. Old databases have no investigations.
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='agent1_runs'"
        ).fetchone():
            return ""
        return """ AND (?2=1 OR NOT EXISTS (
            SELECT 1 FROM agent1_runs a WHERE a.scene=blocks.scene AND a.start=blocks.start
            AND json_extract(a.trace,'$.history')=1)) """

    def profile(self, key, n, who, perspective=None, book=None):
        if not self.path.exists() or who in profiles.EXCLUDED:
            return {}
        path = perspective.ranges if perspective else [(key, 1, n)]
        resolve = perspective.canonical if perspective else str
        who = resolve(who)
        result = profiles.assemble([], {})
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='portraits'"
            ).fetchone():
                return {}
            for scene, lower, end in path:
                source = {
                    i: (w, t)
                    for i, w, t in db.execute(
                        "SELECT num,speaker,body FROM source_lines WHERE scene=? AND num BETWEEN ? AND ? ORDER BY num",
                        (scene, lower, end),
                    )
                }
                # A rescan can publish a new book before the SQLite worker catches up.
                if book is not None and any(
                    (w, t) != tuple(book[scene][i - 1]) for i, (w, t) in source.items()
                ):
                    continue
                first = next(
                    (i for i, (w, _) in source.items() if resolve(w) == who), None
                )
                if first is None:
                    continue
                rows = [dict(field="姓名", text=who, target="", refs=[first])]
                guard = self._history_guard(db)
                if lower > 1 and profile_jobs.exists(db):
                    guard += """ AND NOT EXISTS (SELECT 1 FROM agent2_runs a WHERE a.scene=blocks.scene
                    AND a.start=blocks.start AND person='' AND json_extract(a.trace,'$.history')=1) """
                for (raw,) in db.execute(
                    """SELECT facts FROM portraits p JOIN blocks USING(scene,start)
                        WHERE scene=? AND first>=? AND last<=? """
                    + guard
                    + " ORDER BY start",
                    (scene, lower, end),
                ):
                    # The same rule also repairs earlier cached one-sided agreements.
                    scoped = [f for f in json.loads(raw) if f.get("refs")
                              and all(i in source for i in f["refs"] + f.get("counter_refs", []))]
                    for fact in profiles.confirmed_promises(scoped, source, 0):
                        if resolve(fact["name"]) != who:
                            continue
                        target = resolve(fact["target"])
                        if target == who:
                            continue
                        rows.append(dict(fact, target=target))
                if lower == 1 and profile_jobs.exists(db):
                    for fact in profile_jobs.revisions(db, scene, end, resolve, who):
                        target = resolve(fact["target"])
                        if (
                            target != who
                            and all(i in source for i in fact["refs"])
                            and not any(
                                (r["field"], r["target"], r["text"], r["refs"])
                                == (fact["field"], target, fact["text"], fact["refs"])
                                for r in rows
                            )
                        ):
                            rows.append(dict(fact, target=target))
                rows.sort(key=lambda f: f["refs"][-1])
                partial = profiles.assemble(rows, source)
                for section, fields in partial.items():
                    for field, entries in fields.items():
                        for entry in entries:
                            if perspective:
                                entry["scene"] = scene
                            result[section][field].append(entry)
        return result if result["基础信息"]["姓名"] else {}

    def read(self, key, n, limit=60, lower=1, book=None):
        if not self.path.exists():
            return []
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            if book is not None:
                rows = db.execute(
                    "SELECT speaker,body FROM source_lines WHERE scene=? AND num BETWEEN ? AND ? ORDER BY num",
                    (key, lower, n),
                )
                if list(rows) != list(map(tuple, book[key][lower - 1 : n])):
                    return []
            rows = db.execute(
                """SELECT kind,people,summary,refs FROM notes JOIN blocks USING(scene,start)
            WHERE scene=? AND first>=? AND last<=? """
                + self._history_guard(db)
                + " ORDER BY start DESC,notes.rowid DESC LIMIT ?",
                (key, lower, n, limit),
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
                if refs and all(type(i) is int and lower <= i <= n for i in refs) and all(evidence):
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
        portraits = {}
        tasks = {}
        provenance = None
        if self.path.exists():
            with closing(self.connect()) as db:
                if profile_jobs.exists(db):
                    tasks = dict(
                        db.execute(
                            "SELECT state,count(*) FROM agent2_tasks GROUP BY state"
                        )
                    )
                provenance = knowledge_versions.summary(db)
                counts = dict(
                    db.execute("SELECT state,count(*) FROM blocks GROUP BY state")
                )
                if "revision" in {
                    r[1] for r in db.execute("PRAGMA table_info(portraits)")
                }:
                    portraits = dict(
                        db.execute(
                            "SELECT state,count(*) FROM portraits WHERE revision>=? GROUP BY state",
                            (PORTRAIT_VERSION,),
                        )
                    )
        return dict(
            provenance=provenance,
            consolidation=tasks,
            profiled=portraits.get("done", 0),
            profile_failed=portraits.get("failed", 0),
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
                    if profile_jobs.exists(db):
                        db.execute(
                            "UPDATE agent2_tasks SET state='pending' WHERE state='failed'"
                        )
                    db.execute("UPDATE blocks SET state='pending' WHERE state='failed'")
                    if "revision" in {
                        r[1] for r in db.execute("PRAGMA table_info(portraits)")
                    }:
                        db.execute(
                            "UPDATE portraits SET revision=0 WHERE state='failed'"
                        )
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
                slot = 0
                while not self.flag.exists() and not self.stop_event.is_set():
                    self.state = "千问分析中"
                    # Reserve an extraction slot during large profile upgrades.
                    slot = (slot + 1) % 3
                    if slot == 0 and self.step():
                        self.state = "千问提取剧情事件"
                    elif self.consolidate_step():
                        self.state = "千问归纳人物档案"
                    elif not self.profile_step() and not self.step():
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

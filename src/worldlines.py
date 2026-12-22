"""Confirmed source visits and reviewed continuations, local to one game."""

import hashlib
import json
import logging
import sqlite3
import uuid
from contextlib import closing

from .continuation import DEMO
from .evolution import clean, recall, replay
from .identity import Perspective
from .profiles import compact
from .ranking import EARLY, rank
from .story_index import VERSION, cosine, load_vec, query_vector


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def digest(book, node):
    rows = book.get(node["scene"], [])[node["first"] - 1 : node["last"]]
    return hashlib.sha256(dump(rows).encode()).hexdigest()


def names(value):
    return isinstance(value, list) and all(clean(x) for x in value)


def validate(graph, book):
    nodes = graph.get("nodes") if isinstance(graph, dict) else None
    if (
        not isinstance(nodes, dict)
        or not clean(graph.get("start"))
        or graph["start"] not in nodes
    ):
        raise ValueError("请指定剧情图的 nodes 和有效起点 start。")
    edges = set()
    requires = set()
    scenes = set()
    for key, node in nodes.items():
        if not clean(key) or not isinstance(node, dict):
            raise ValueError("节点标识或内容无效。")
        scene = node.get("scene")
        first, last = node.setdefault("first", 1), node.get("last")
        if (
            not isinstance(scene, str)
            or scene not in book
            or type(first) != int
            or type(last) != int
            or not 1 <= first <= last <= len(book[scene])
        ):
            raise ValueError(f"节点 {key} 的场景或行号无效。")
        scenes.add(scene)
        node["digest"] = digest(book, node)
        if not isinstance(node.setdefault("next", []), list) or not isinstance(
            node.setdefault("facts", []), list
        ):
            raise ValueError("next 和 facts 须为数组。")
        for edge in node["next"]:
            if (
                not isinstance(edge, dict)
                or not clean(edge.get("id"))
                or edge["id"] in edges
                or not clean(edge.get("label"), 160)
                or not clean(edge.get("to"))
                or edge["to"] not in nodes
                or not names(edge.setdefault("requires", []))
            ):
                raise ValueError(f"节点 {key} 的出边无效或标识重复。")
            edges.add(edge["id"])
            requires.update(edge["requires"])
        for fact in node["facts"]:
            if (
                not isinstance(fact, dict)
                or type(fact.get("line")) != int
                or not first <= fact["line"] <= last
                or not clean(fact.get("text"), 240)
                or not names(fact.get("known"))
                or (
                    "pair" in fact
                    and (
                        not names(fact["pair"])
                        or len(set(fact["pair"])) != 2
                        or len(fact["pair"]) != 2
                    )
                )
            ):
                raise ValueError(f"节点 {key} 的事实、知情人或关系无效。")
        node["facts"].sort(key=lambda f: f["line"])
    if requires - edges or (DEMO in scenes and len(scenes) > 1):
        raise ValueError("前置选择不存在或混入了试玩场景。")
    Perspective(
        book,
        graph["nodes"][graph["start"]]["scene"],
        1,
        {"aliases": graph.get("aliases", {})},
    )


class World:
    def __init__(self, path, book, data):
        self.path = path
        self.book = book
        self.id = data.get("world")
        self.rev = data.get("revision")
        self.action = data.get("action")
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS worlds(
                    id TEXT PRIMARY KEY, name TEXT, parent TEXT, graph TEXT, revision INTEGER);
                CREATE TABLE IF NOT EXISTS log(
                    world TEXT, seq INTEGER, item TEXT, PRIMARY KEY(world,seq),
                    FOREIGN KEY(world) REFERENCES worlds(id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS embeddings(
                    world TEXT, seq INTEGER, paragraph INTEGER, version TEXT, vector BLOB,
                    PRIMARY KEY(world,seq,paragraph),
                    FOREIGN KEY(world,seq) REFERENCES log(world,seq) ON DELETE CASCADE);
            """)
            if self.action in ("world-list", "world-create"):
                return
            if not clean(self.id) or type(self.rev) != int:
                raise ValueError("请指定存档和版本。")
            db.execute("BEGIN")
            row = db.execute(
                "SELECT name,graph,revision FROM worlds WHERE id=?", (self.id,)
            ).fetchone()
            if not row or self.rev != row[2]:
                raise ValueError("存档已变化或不存在，请重新载入世界线。")
            self.name, self.graph = row[0], json.loads(row[1])
            self.log = [
                json.loads(x)
                for (x,) in db.execute(
                    "SELECT item FROM log WHERE world=? ORDER BY seq", (self.id,)
                )
            ]
        if self.action == "world-delete":
            return
        self.project()

    def project(self):
        book = self.book
        self.nodes = self.graph["nodes"]
        self.visits, self.turns = [], []
        for item in self.log:
            if "turn" in item:
                self.turns.append(item["turn"])
            elif item.get("edge") or not self.visits:
                self.visits.append(item.copy())
            else:
                self.visits[-1]["end"] = item["end"]
        self.ranges = []
        self.facts = []
        self.choices = []
        for visit in self.visits:
            node = self.nodes[visit["node"]]
            if digest(book, node) != node["digest"]:
                raise ValueError("已读剧本发生变化，请核对原作版本后重试。")
            self.ranges.append((node["scene"], node["first"], visit["end"]))
            self.facts.extend(
                f
                for f in sorted(node["facts"], key=lambda f: f["line"])
                if f["line"] <= visit["end"]
            )
            if visit.get("edge"):
                self.choices.append(visit["edge"])
        self.node = node
        self.key, self.first, self.end = self.ranges[-1]
        self.available = (
            [e for e in node["next"] if set(e["requires"]).issubset(self.choices)]
            if self.end == node["last"] and not self.turns
            else []
        )
        self.view = Perspective(
            book,
            self.key,
            self.end,
            {"aliases": self.graph.get("aliases", {})},
            ranges=self.ranges,
        )
        self.ledger = [t["events"] for t in self.turns]

    @classmethod
    def preview(cls, book, graph, items):
        """Project a validated portable route without touching a database."""
        w = cls.__new__(cls)
        w.book, w.graph, w.log = book, graph, items
        w.id, w.rev = "preview", len(items)
        w.project()
        return w

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def similarities(self, index, query, vector=None):
        if not self.turns or not index.ready or not query:
            return {}
        try:
            if vector is None:
                vector = query_vector(index, query)
            with closing(self.connect()) as db:
                load_vec(db)
                rows = db.execute(
                    """SELECT seq,paragraph,vec_distance_cosine(vector,?) FROM embeddings
                    WHERE world=? AND version=? AND seq<=? AND length(vector)=?""",
                    (vector, self.id, VERSION, self.rev, len(vector)),
                )
                return {
                    (seq - self.rev + len(self.turns), j): cosine(d)
                    for seq, j, d in rows
                    if d is not None
                }
        except Exception:
            logging.exception("Continuation vector search unavailable")
            return {}

    def append(self, item, index=None):
        vectors = []
        if "turn" in item and index and index.ready:
            try:
                vectors = index.encoder(item["turn"]["paragraphs"])
            except Exception:
                logging.exception("Continuation embedding unavailable")

        with closing(self.connect()) as db, db:
            if not db.execute(
                "UPDATE worlds SET revision=revision+1 WHERE id=? AND revision=?",
                (self.id, self.rev),
            ).rowcount:
                raise ValueError("存档已更新，请重新载入。")
            db.execute(
                "INSERT INTO log VALUES(?,?,?)", (self.id, self.rev + 1, dump(item))
            )
            db.executemany(
                "INSERT INTO embeddings VALUES(?,?,?,?,?)",
                [
                    (self.id, self.rev + 1, i, VERSION, v)
                    for i, v in enumerate(vectors, 1)
                ],
            )
        return dict(world=self.id, revision=self.rev + 1)

    def manage(self, data, *, ending=None, imported_turns=()):
        action = self.action
        if action == "world-list":
            with closing(self.connect()) as db:
                return dict(
                    worlds=[
                        dict(id=i, name=n, revision=r, parent=p)
                        for i, n, r, p in db.execute(
                            "SELECT id,name,revision,parent FROM worlds ORDER BY rowid DESC"
                        )
                    ]
                )
        if action == "world-delete":
            with closing(self.connect()) as db, db:
                if not db.execute(
                    "DELETE FROM worlds WHERE id=? AND revision=?", (self.id, self.rev)
                ).rowcount:
                    raise ValueError("版本过期。")
            return {}
        if action in ("world-create", "world-fork"):
            name = data.get("name")
            if not clean(name, 60):
                raise ValueError("请填写 1–60 字存档名。")
            new = uuid.uuid4().hex
            if action == "world-create":
                graph = data.get("graph")
                validate(graph, self.book)
                key = graph["start"]
                items = [dict(node=key, end=graph["nodes"][key]["first"])]
                graph.pop("epilogue", None)
                if ending is not None:
                    graph["epilogue"] = ending
                    items[0]["end"] = graph["nodes"][key]["last"]
                    # Only the ending importer supplies this ordered, linear path.
                    for _ in range(len(graph["nodes"]) - 1):
                        (edge,) = graph["nodes"][key]["next"]
                        key = edge["to"]
                        items.append(
                            dict(
                                node=key,
                                end=graph["nodes"][key]["last"],
                                edge=edge["id"],
                                label=edge["label"],
                            )
                        )
                    if len(items) > 1:
                        graph["epilogue"]["from_revision"] = len(items)
                    items.extend(dict(turn=t) for t in imported_turns)
                parent = None
            else:
                at = data.get("at")
                if type(at) != int or not 1 <= at <= self.rev:
                    raise ValueError("请选择有效的回退位置。")
                graph, items, parent = dict(self.graph), self.log[:at], self.id
                if at < graph.get("epilogue", {}).get("from_revision", 1):
                    graph.pop("epilogue", None)
            with closing(self.connect()) as db, db:
                db.execute(
                    "INSERT INTO worlds VALUES(?,?,?,?,?)",
                    (new, name, parent, dump(graph), len(items)),
                )
                db.executemany(
                    "INSERT INTO log VALUES(?,?,?)",
                    [(new, i, dump(item)) for i, item in enumerate(items, 1)],
                )
                if parent:
                    if not db.execute(
                        "SELECT 1 FROM worlds WHERE id=? AND revision=?",
                        (parent, self.rev),
                    ).fetchone():
                        raise ValueError("存档已更新，请重新载入。")
                    db.execute(
                        "INSERT INTO embeddings SELECT ?,seq,paragraph,version,vector FROM embeddings WHERE world=? AND seq<=?",
                        (new, parent, len(items)),
                    )
            return dict(world=new, revision=len(items))
        if action == "world-step":
            if self.turns:
                raise ValueError("请先从续写前分支，再继续原作。")
            end = data.get("end")
            if self.end < self.node["last"]:
                if (
                    data.get("edge")
                    or type(end) != int
                    or not self.end < end <= self.node["last"]
                ):
                    raise ValueError("请先确认当前节点内的新进度。")
                return self.append(dict(node=self.visits[-1]["node"], end=end))
            edge = next(
                (e for e in self.available if e["id"] == data.get("edge")), None
            )
            if not edge:
                raise ValueError("当前没有这项可达选择。")
            target = self.nodes[edge["to"]]
            if digest(self.book, target) != target["digest"]:
                raise ValueError("目标剧本已改变，请核对原作。")
            return self.append(
                dict(
                    node=edge["to"],
                    edge=edge["id"],
                    label=edge["label"],
                    end=target["first"],
                )
            )
        if action == "world-open":
            return dict(
                key=self.key,
                n=self.end,
                last=self.node["last"],
                turns=self.turns,
                choices=[
                    dict(step=i, edge=x["edge"], label=x["label"], node=x["node"])
                    for i, x in enumerate(self.log, 1)
                    if "edge" in x
                ],
                ranges=self.ranges,
                steps=[
                    (
                        ("续写 · " + x["turn"]["wish"][:35])
                        if "turn" in x
                        else f"{x.get('label', '')} → {x['node']} · 第 {x['end']} 行"
                    )
                    for x in self.log
                ],
                options=[dict(id=e["id"], label=e["label"]) for e in self.available],
                afterStory=bool(self.graph.get("epilogue")),
                ending=not self.node["next"] and self.end == self.node["last"],
                facts=self.facts,
            )
        raise ValueError("未知的世界线操作。")

    def restrict(self, who, gate):
        # Apply graph denials to the other channels too, including user directions.
        hidden = set()
        known = set()
        for f in self.facts:
            target = known if who in map(self.view.canonical, f["known"]) else hidden
            target.add(compact(f["text"]))
        gate.phrases.update(hidden - known - {""})

    def personal(self, who, query, gate):

        resolve = self.view.canonical
        relations = {}
        earliest = {}
        facts = []
        for f in self.facts:
            if who not in map(resolve, f["known"]):
                continue
            if "pair" in f:
                pair = tuple(sorted(map(resolve, f["pair"])))
                relations.pop(pair, None)
                relations[pair] = "与".join(pair) + "：" + f["text"]
                earliest.setdefault(pair, relations[pair])
            else:
                facts.append(f["text"])
        names = {name for pair in relations for name in pair}

        def prioritize(values):
            visible = [v for v in values if gate.safe(v)]
            rows = [(dict(text=v), None) for v in visible]
            best = [r["text"] for r in rank(query, rows, 12, names)]
            fallback = visible if EARLY.search(query) else reversed(visible)
            return list(dict.fromkeys([*best, *fallback]))

        current = prioritize(relations.values())
        if EARLY.search(query):
            past = prioritize(
                ["最早记录：" + v for k, v in earliest.items() if v != relations[k]]
            )
            current = ["当前记录：" + v for v in current]
            return fit(
                [*current[:1], *past, *current[1:], *prioritize(facts)], 600, gate
            )
        return fit([*current, *prioritize(facts)], 600, gate)

    def payload(self, who, query, gate, index):

        state = replay(self.ledger, query)["states"].get(who)
        personal = self.personal(who, query, gate)
        changes = fit(recall(state, query).splitlines(), 700, gate)
        decisions = [v["label"] for v in self.visits if v.get("edge")]
        decisions.extend(t["selected"] for t in self.turns if t.get("selected"))
        recent = []
        past = []
        scores = self.similarities(index, query)
        left = 3600
        for i, t in reversed(list(enumerate(self.turns, 1))):
            for j, p in reversed(list(enumerate(t["paragraphs"], 1))):
                if len(p) <= left:
                    recent.append(p)
                    left -= len(p) + 1
                else:
                    left = 0
                    past.append((dict(text=p, turn=i), scores.get((i, j))))
        past = rank(query, past[::-1], 32, [who], threshold=0.5)
        return dict(
            history="\n".join(reversed(recent)),
            memory={
                "视角": who,
                **(
                    {
                        "原作结局（作者参考）": self.graph["epilogue"]["title"]
                        + "\n"
                        + "\n".join(self.graph["epilogue"]["points"])
                        + "\n终幕原文：\n"
                        + self.graph["epilogue"]["tail"]
                    }
                    if "epilogue" in self.graph
                    else {}
                ),
                "原作已知事实与关系": personal,
                "续写人物变化": changes,
                "玩家已选路径（作者参考）": "\n".join(
                    reversed(fit(reversed(decisions), 400).splitlines())
                ),
                "相关早期续写（作者参考）": fit(
                    (f"第{r['turn']}轮 · {r['text']}" for r in past), 1200
                ),
            },
        )


def fit(rows, budget, gate=None):
    result = []
    for row in rows:
        if row and len(row) <= budget and (not gate or gate.safe(row)):
            result.append(row)
            budget -= len(row) + 1
    return "\n".join(result)

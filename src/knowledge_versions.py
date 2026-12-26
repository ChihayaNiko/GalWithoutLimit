"""Versioned, non-destructive migration of source windows and extraction provenance."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path

SCHEMA = 1


@lru_cache(maxsize=1)
def revisions():
    from . import knowledge_agent, profile_agent, local_qwen

    def signature(root, files, upstream=""):
        h = hashlib.sha256()
        h.update(json.dumps([local_qwen.MODEL, knowledge_agent.load_agent(root)[-1],
                             upstream, SCHEMA]).encode())
        for name in files:
            h.update(Path(__file__).with_name(name + ".py").read_text("utf8").encode())
        return h.hexdigest()
    extraction = signature(knowledge_agent.ROOT,
                           ("knowledge_agent", "knowledge_mcp", "local_qwen", "knowledge"))
    return extraction, signature(profile_agent.ROOT,
                                  ("profile_agent", "profile_mcp", "profile_jobs", "profiles"),
                                  extraction)


def install(db):
    """Never infer today's validator revision from old notes or prompt hashes."""
    db.execute("""CREATE TABLE IF NOT EXISTS knowledge_schema(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO knowledge_schema VALUES(1,?)", (SCHEMA,))
    if db.execute("SELECT version FROM knowledge_schema").fetchone()[0] != SCHEMA:
        raise ValueError("知识库版本不兼容，请升级程序。")
    db.execute("""CREATE TABLE IF NOT EXISTS knowledge_versions(
        scene TEXT, start INTEGER, source TEXT NOT NULL, extraction TEXT, profile TEXT,
        PRIMARY KEY(scene,start), FOREIGN KEY(scene,start)
        REFERENCES blocks(scene,start) ON DELETE CASCADE)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS track_window AFTER INSERT ON blocks
        BEGIN INSERT OR REPLACE INTO knowledge_versions(scene,start,source)
        VALUES(NEW.scene,NEW.start,NEW.digest); END""")
    db.execute("""INSERT OR IGNORE INTO knowledge_versions(scene,start,source)
                  SELECT scene,start,digest FROM blocks""")


def summary(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='knowledge_versions'").fetchone():
        return None
    a, b = revisions()
    n, current, legacy, stale, profiles = db.execute("""
        SELECT count(*),count(CASE WHEN extraction=? THEN 1 END),
               count(CASE WHEN extraction IS NULL THEN 1 END),
               count(CASE WHEN extraction<>? THEN 1 END),
               count(CASE WHEN extraction=? AND profile=? THEN 1 END)
        FROM blocks JOIN knowledge_versions USING(scene,start)
        WHERE state='done' AND digest=source""", (a,a,a,b)).fetchone()
    return dict(schema=SCHEMA, done=n, current=current, legacy=legacy,
                stale=stale, current_profiles=profiles)


def requeue(db, scenes):
    """Only for a shadow copy. Clear full scenes so dependent MCP results cannot survive."""
    for scene in scenes:
        rows = db.execute("SELECT * FROM blocks WHERE scene=? ORDER BY start", (scene,)).fetchall()
        if not rows:
            raise ValueError("未找到待迁移的场景")
        db.execute("DELETE FROM blocks WHERE scene=?", (scene,))
        db.executemany("INSERT INTO blocks(scene,start,first,last,digest,state) VALUES(?,?,?,?,?,'pending')",
                       [r[:5] for r in rows])

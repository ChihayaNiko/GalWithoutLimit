"""Offline knowledge migration and audit. No implicit overwrite or automatic promotion."""
from collections import Counter
from contextlib import closing
import argparse
import hashlib
import shutil
import json
from pathlib import Path
from . import knowledge_versions as versions, storage, profiles
from .knowledge import Knowledge, windows


def source(db):
    book = {}
    for scene, n, who, text in db.execute(
            "SELECT scene,num,speaker,body FROM source_lines ORDER BY scene,num"):
        rows = book.setdefault(scene, [])
        if n != len(rows)+1:
            raise ValueError("原文行号不连续")
        rows.append([who, text])
    return book


def audit(db):
    storage.check_database(db, "knowledge.sqlite3")
    book = source(db)
    expected = {(s,start):(a,b,h) for s,lines in book.items()
                for start,a,b,h in windows(lines)}
    blocks = {(s,n):(a,b,h) for s,n,a,b,h in db.execute(
        "SELECT scene,start,first,last,digest FROM blocks")}
    if blocks != expected:
        raise ValueError("片段与原文摘要不符，请先核对原作")
    counts = Counter()
    issues = Counter()
    fields = Counter()
    flags = []
    fingerprint = hashlib.sha256()
    for table in ("blocks","source_lines","notes","portraits","agent1_runs",
                  "agent1_facts","agent2_runs","agent2_tasks"):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            continue
        fingerprint.update(table.encode())
        for record in db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
            fingerprint.update(json.dumps(record,ensure_ascii=False).encode("utf8"))
    for scene, start, raw in db.execute("SELECT scene,start,facts FROM portraits"):
        a,b,_ = blocks[scene,start]
        for f in json.loads(raw):
            counts["portrait_facts"] += 1
            fields[f["field"]] += 1
            refs = f.get("refs") or []
            if not refs or not all(type(i) is int and a <= i <= b for i in refs):
                issues["profile_refs"] += 1
                continue
            speakers = {book[scene][i-1][0] for i in refs}
            if f["field"] == "已知信息" and f["name"] not in speakers:
                issues["no_first_person"] += 1
            if profiles.FIELDS.get(f["field"]) == "人物关系":
                counts["relations"] += 1
                if not f.get("target") or f["target"] == f["name"]:
                    issues["direction"] += 1
                elif not {f["name"], f["target"]} <= speakers:
                    issues["review_mentions"] += 1
                    flags.append(dict(scene=scene, start=start, refs=refs, field=f["field"],
                                      reason="不是双方都在引用行发言，需要核对关系方向"))
    for scene,start,raw in db.execute("SELECT scene,start,refs FROM notes"):
        counts["notes"] += 1
        a,b,_ = blocks[scene,start]
        refs = json.loads(raw)
        if not refs or not all(type(i) is int and a <= i <= b for i in refs):
            issues["note_refs"] += 1
    return dict(data_sha256=fingerprint.hexdigest(), flags=flags, scenes=len(book), blocks=len(blocks), counts=dict(counts),
                fields=dict(fields), review=dict(issues), provenance=versions.summary(db))


def migrate(path, out, apply=False, sample=0):
    if path.name != "knowledge.sqlite3" or not path.is_file():
        raise ValueError("请选择现有知识库")
    out.mkdir(parents=True, exist_ok=False)
    backup = out / "original.sqlite3"
    storage.snapshot_database(path, backup)
    shadow = out / "knowledge.sqlite3"
    shutil.copyfile(backup, shadow)
    k = Knowledge(shadow)
    with closing(k.connect()) as db:
        before = audit(db)
        with db:
            db.execute("BEGIN IMMEDIATE")
            versions.install(db)
        after = audit(db)
        if after["data_sha256"] != before["data_sha256"]:
            raise ValueError("迁移前后资料不一致")
        report = dict(before=before, after=after, applied=False)
        if sample:
            scenes = sorted(source(db))
            if not 1 <= sample <= len(scenes) or apply:
                raise ValueError("抽样仅允许在副本中进行")
            selected = [scenes[i*len(scenes)//sample] for i in range(sample)]
            with db:
                versions.requeue(db, selected)
            results = []
            with closing(storage.readonly(backup)) as old:
                for scene in selected:
                    k.priority = scene
                    if not k.step():
                        raise ValueError("无待提取片段")
                    def counts(conn):
                        return conn.execute(
                            "SELECT count(*) FROM notes WHERE scene=? AND start=1", (scene,)
                        ).fetchone()[0]
                    state = db.execute("SELECT state FROM blocks WHERE scene=? AND start=1",
                                       (scene,)).fetchone()[0]
                    results.append(dict(state=state, old=counts(old), new=counts(db)))
                    print(len(results), state, flush=True)
            report["pilot"] = results
            report["pilot_audit"] = audit(db)
    if apply:
        with closing(Knowledge(path).connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if audit(db) != before:
                raise ValueError("库已变化，请暂停分析后重试")
            versions.install(db)
            if audit(db) != after:
                raise ValueError("正式库与演练结果不一致")
        report["applied"] = True
    (out/"report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),"utf8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--sample", type=int, default=0)
    args = parser.parse_args()
    print(migrate(args.path, args.out, args.apply, args.sample)["after"])

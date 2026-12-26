import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src import evolution, play, profile_agent, profiles, knowledge_versions as versions
from src.knowledge import Knowledge
from src.knowledge_migration import migrate
from src.worldlines import World


class Migration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.k = Knowledge(self.root/"knowledge.sqlite3")
        self.book = {"s": [["甲", "我到了"], ["乙", "等我"]]}
        self.k.sync(self.book)

    def test_legacy_is_preserved_and_not_relabelled(self):
        self.k.step(lambda *_: [dict(kind="事件", people=["甲"], summary="抵达", refs=[1])])
        with closing(self.k.connect()) as db, db:
            db.execute("DROP TRIGGER track_window")
            db.execute("DROP TABLE knowledge_versions")
            db.execute("DROP TABLE knowledge_schema")
        dry = migrate(self.k.path, self.root/"dry")
        self.assertIsNone(self.k.status()["provenance"])
        report = migrate(self.k.path, self.root/"apply", apply=True)
        self.assertEqual(dry["after"], report["after"])
        self.assertEqual(self.k.status()["provenance"]["legacy"], 1)
        self.assertEqual(self.k.read("s",2)[0]["summary"], "抵达")
        self.k.sync(self.book)
        self.assertEqual(self.k.status()["provenance"]["current"], 0)

    def test_revision_and_source_change(self):
        with patch("src.knowledge.ask",return_value='{"action":"finish","notes":[]}'):
            self.k.step()
        self.assertEqual(self.k.status()["provenance"]["current"], 1)
        with patch.object(versions,"revisions",return_value=("new","new")):
            self.assertEqual(self.k.status()["provenance"]["stale"],1)
        self.k.sync({"s":[["甲","改写"]]})
        self.assertEqual(self.k.status()["provenance"]["done"],0)
        with closing(self.k.connect()) as db:
            self.assertEqual(db.execute("SELECT extraction FROM knowledge_versions").fetchone(),(None,))

    def test_future_schema_rejected(self):
        with closing(self.k.connect()) as db, db:
            db.execute("UPDATE knowledge_schema SET version=999")
        with self.assertRaises(ValueError):
            self.k.sync({})
        self.assertEqual(self.k.status()["total"],1)

    def test_cross_boundary_reference_ignored(self):
        self.k.sync({"s": self.book["s"]*6})
        self.k.step(lambda *_: [dict(kind="事件", people=["甲"], summary="未来", refs=[10])])
        self.assertEqual(self.k.read("s",8),[])

    def test_shadow_rebuild_does_not_remove_live_rows(self):
        self.k.step(lambda *_: [])
        with patch("src.knowledge.ask",return_value='{"action":"finish","notes":[]}'):
            result = migrate(self.k.path,self.root/"pilot",sample=1)
        self.assertEqual(result["pilot_audit"]["provenance"]["current"],1)
        self.assertEqual(self.k.status()["provenance"]["legacy"],1)


class Scope(unittest.TestCase):
    def test_character_and_source_isolation(self):
        f=dict(line=1,text="暗号Ａ７",known=["小乙"])
        w=SimpleNamespace(view=SimpleNamespace(canonical=lambda s: {"小乙":"乙"}.get(s,s)),
                          facts=[f], visits=[dict(node="a",end=1)],
                          nodes={"a":dict(scene="s",facts=[f])})
        a,b=profiles.Visibility({}),profiles.Visibility({})
        World.restrict(w,"甲",a)
        World.restrict(w,"乙",b)
        self.assertFalse(a.safe("暗号 a-7"))
        self.assertTrue(b.safe("暗号 a-7"))
        self.assertFalse(a.permits(dict(scene="s",refs=[1],text="换个说法",target="")))
        self.assertFalse(b.blocked)
        with self.assertRaises(ValueError):
            play.validate_draft(dict(lines=[dict(speaker="甲",text=t) for t in ["暗号","A7"]],
                                     end=True,choices=[]),{"甲":a})

    def test_profile_supplement_cannot_invent_lines_or_use_denials(self):
        rows=[["甲","我是司机。"],["乙","我不是司机。"],["丙","我喜欢绘画。"],["丁","我是学生吗？"]]
        facts=[]
        with patch("src.profiles.ask",return_value='{"身份":[1,2,4,99,true],"兴趣爱好":[3]}'):
            profile_agent.self_reports(rows,1,1,facts,{})
        self.assertEqual([(f["name"], f["text"]) for f in facts],
                         [("甲","我是司机。"),("丙","我喜欢绘画。")])

    def test_directed_evidence(self):
        def extract(text,name="甲",target="乙"):
            client=Mock()
            client.complete.return_value=dict(events=[dict(name=name,target=target,
                kind="信任",delta=3,text=text,quote=text)])
            return evolution.extract_events(["甲："+text],["甲","乙","丙"],{},client)
        good=extract("我信任乙")
        self.assertEqual(evolution.replay([good])["states"]["甲"]["relations"],{"乙":{"信任":3}})
        for text,name,target in [("我信任乙","乙","甲"),("乙信任我","甲","乙"),
                                 ("我信任乙","甲","丙"),("我信任乙","甲","甲")]:
            with self.subTest(text=text,name=name,target=target),self.assertRaises(ValueError):
                extract(text,name,target)

    def test_conflicting_deltas_are_not_summed(self):
        e=dict(name="甲",target="乙",kind="信任",text="信任乙",quote="我信任乙",delta=2)
        with self.assertRaises(ValueError):
            evolution.replay([[e,dict(e,delta=-2)]])

    def test_denied_actor_cannot_recover_through_voice_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder)/"worldlines.sqlite3"
            k = Knowledge(Path(folder)/"knowledge.sqlite3")
            book = {"s":[["甲","林间的代称是翠色"],["乙","我记住了"]]}
            node = dict(scene="s",last=2,facts=[dict(line=1,text="密语苍山",known=["乙"])])
            create = dict(action="world-create",name="边界",graph=dict(start="n", nodes={"n":node}))
            ref = World(db,book,create).manage(create)
            move = dict(action="world-step",end=2,**ref)
            ref = World(db,book,move).manage(move)
            w = World(db,book,ref)
            a,_ = play.personal(w,k,"甲",["甲","乙"],"翠色",{})
            b,_ = play.personal(w,k,"乙",["甲","乙"],"翠色",{})
            self.assertNotIn("翠色",str(a))
            self.assertNotIn("密语苍山",str(a))
            self.assertIn("密语苍山",str(b))

    def test_reversed_narration(self):
        base=dict(name="甲",target="乙",ref=1)
        for text, valid in [("甲更信任乙",True),("乙开始相信甲",False),("甲得到乙的信任",False)]:
            self.assertEqual(evolution.relation_supported(dict(base,quote=text),["旁白："+text]),valid)

    def test_local_probe_needs_contrasting_answers(self):
        from eval.local_quality import test_memory
        from eval.retention import cases
        c=cases()[0]
        def guessed(*args,**kwargs):
            return c["marker"]
        r=test_memory(c, guessed)
        self.assertTrue(r["answer"])
        self.assertFalse(r["negative"])
        self.assertFalse(r["counterfactual"])
        self.assertFalse(r["passed"])

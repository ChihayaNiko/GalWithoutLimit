"""Production play worker and browser protocol with no external requests."""
import io
import json
import threading
import time
import unittest
from unittest.mock import patch

from src import play, turn_jobs, deepseek
from test import test_play


class Jobs(unittest.TestCase):
    def setUp(self):
        self.f = test_play.Play()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.link = dict(**self.f.start(), requestId="req")
        self.data = dict(actors=["甲","乙"], wish="等车", brief="", send=True)

    def submit(self):
        return self.f.call("turn-start", **self.link, **self.data)

    def wait(self):
        for i in range(500):
            r = self.f.call("turn-status", **self.link)
            if r["state"] in ("cancelled","failed","done"):
                return r
            time.sleep(.01)
        self.fail("job timeout")

    def test_lost_response_and_side_receipt(self):
        self.submit()
        row = self.wait()
        self.assertEqual(row["state"], "done", row)
        count = len(self.f.calls)
        self.assertEqual(self.submit(), row)
        self.assertEqual(self.f.call("play-turn", **self.link, **self.data),row["result"])
        self.assertEqual(len(self.f.calls), count)
        self.data["wish"]="不同请求"
        with self.assertRaises(ValueError):
            self.submit()
        other = dict(self.link,session="other")
        self.assertEqual(self.f.call("turn-info",**other)["state"],"missing")
        ref = row["result"]["ref"]
        self.assertEqual(len(self.f.call("play-resume", **ref)["turns"]),1)
        self.f.call("play-close", **ref)
        self.assertEqual(self.f.call("turn-status", **self.link)["state"], "missing")

    def test_cancel_during_request_and_retry(self):
        started, release = threading.Event(), threading.Event()
        def slow(*a):
            started.set()
            release.wait(3)
            return self.f.complete(*a)
        with patch("src.deepseek.DeepSeek.complete", side_effect=slow):
            self.submit()
            self.assertTrue(started.wait(2))
            r=self.f.call("turn-cancel", **self.link)
            self.assertEqual(r["state"],"cancelling")
            release.set()
            self.assertEqual(self.wait()["state"],"cancelled")
        self.assertEqual(len(self.f.calls),1)
        self.assertEqual(self.f.call("play-resume",**self.link)["turns"],[])
        self.link["requestId"]="again"
        self.submit()
        self.assertEqual(self.wait()["result"]["ref"]["revision"],1)

    def test_parallel_stages(self):
        first, last = threading.Barrier(3),threading.Barrier(2)
        def barrier(role,*a):
            if role in ("character-simulator","narrative-director"):
                first.wait(3)
            if role in ("续写事件提取","presentation-director"):
                last.wait(3)
            return self.f.complete(role,*a)
        with patch("src.deepseek.DeepSeek.complete",side_effect=barrier):
            self.submit()
            self.assertEqual(self.wait()["state"],"done")

    def test_failure_preserves_after_story(self):
        start=dict(key="雨天",n=2)
        card=self.f.call("ending-info",**start)
        ref=self.f.call("ending-start",**start,title="雨",version=card["version"])
        self.link=dict(**ref,requestId="bad")
        self.f.results["presentation-director"]["cues"][0]["line"]=2
        self.submit()
        self.assertEqual(self.wait()["state"],"failed")
        self.assertEqual(self.f.call("world-open",**ref)["turns"],[])
        self.link["requestId"]="retry"
        self.f.results["presentation-director"]["cues"][0]["line"]=1
        self.submit()
        row=self.wait()
        self.assertEqual(row["state"],"done")
        self.assertEqual(len(self.f.call("world-open",**row["result"]["ref"])["turns"]),1)

    def test_session_does_not_mix_voice(self):
        self.f.book["雨天"]=[["甲","走吗？"],["乙","走！"]]*4+[["甲","不该看到！"]]
        self.link=dict(**self.f.call("play-start",key="雨天",n=8),requestId="voice")
        self.submit()
        self.assertEqual(self.wait()["state"],"done")
        cards=next(c["context"]["characters"] for role,c in self.f.calls if role=="scene-writer")
        self.assertIn("提问",cards["甲"]["style"])
        self.assertIn("感叹",cards["乙"]["style"])
        self.assertNotIn("不该看到",str(cards))


class Meter(unittest.TestCase):
    def test_http_retries_and_cache(self):
        job=turn_jobs.Job("a")
        job.client=deepseek.DeepSeek("dummy",transport=job.transport)
        def response(text):
            return io.BytesIO(json.dumps(dict(choices=[dict(message=dict(content=text))],
                 usage=dict(prompt_tokens=16,prompt_cache_hit_tokens=8,completion_tokens=4))).encode())
        with patch("src.turn_jobs.urlopen", side_effect=[response(""),response("{}")]):
            job.complete("actor","test",{},100)
        row=job.snapshot()
        self.assertEqual(row["requests"],2)
        self.assertEqual(row["usage"],dict(complete=True,prompt_tokens=32,
                         prompt_cache_hit_tokens=16,completion_tokens=8))
        job.commit()
        self.assertEqual(job.snapshot(True)["state"],"committing")

    def test_limits(self):
        job=turn_jobs.Job("a")
        job.requests=turn_jobs.MAX_REQUESTS
        with self.assertRaises(RuntimeError):
            job.transport(None,timeout=1)
        self.assertFalse(job.snapshot()["usage"]["complete"])
        job.started-=turn_jobs.DEADLINE+1
        with self.assertRaises(RuntimeError):
            job.commit()

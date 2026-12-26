"""Short-lived, scope-bound play jobs. Only the play worker can commit a turn."""
import hashlib
import json
import logging
import threading
from time import monotonic
from urllib.request import urlopen

from .deepseek import DeepSeek, usage_sink

_lock = threading.RLock()
_jobs = {}
MAX_REQUESTS = 32
DEADLINE = 240
TTL = 7200


class Stopped(RuntimeError):
    pass


class Job:
    def __init__(self, digest):
        self.digest = digest
        self.lock = threading.RLock()
        self.started = monotonic()
        self.finished = None
        self.state = "running"
        self.phase = "检索已读剧情"
        self.step = 1
        self.message = ""
        self.result = None
        self.requests = 0
        self.usage = []
        self.client = None

    def check(self):
        if self.state == "cancelling":
            raise Stopped("已取消，本轮未写入。已发出的请求仍可能计费。")
        if monotonic() - self.started >= DEADLINE:
            raise RuntimeError("本轮超过时间上限，未写入。请重试。")

    def progress(self, step, phase):
        with self.lock:
            self.check()
            self.step, self.phase = step, phase

    def transport(self, request, *, timeout):
        with self.lock:
            self.check()
            if self.requests >= MAX_REQUESTS:
                raise RuntimeError("本轮已达到请求上限，未写入。")
            self.requests += 1
            remaining = DEADLINE - (monotonic() - self.started)
        return urlopen(request, timeout=max(0.1, min(timeout, remaining)))

    def record(self, usage):
        with self.lock:
            self.usage.append(dict(usage))

    def complete(self, *args):
        with self.lock:
            self.check()
        token = usage_sink.set(self.record)
        try:
            result = self.client.complete(*args)
        finally:
            usage_sink.reset(token)
        with self.lock:
            self.check()
        return result

    def commit(self):
        # A cancel and the transition into commit must be mutually exclusive.
        with self.lock:
            self.check()
            self.state, self.phase, self.step = "committing", "保存本轮", 7

    def snapshot(self, cancel=False):
        with self.lock:
            if cancel and self.state == "running":
                self.state = "cancelling"
                self.phase = "正在取消，等待已发出的请求返回"
            totals = {}
            for field in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens"):
                values = [u.get(field) for u in self.usage]
                totals[field] = (sum(values) if values and all(
                    type(v) is int and v >= 0 for v in values) else None)
            totals["complete"] = bool(self.requests) and self.requests == len(self.usage)
            return dict(state=self.state, phase=self.phase, step=self.step,
                        seconds=round((self.finished or monotonic())-self.started, 1),
                        requests=self.requests, limit=MAX_REQUESTS, usage=totals,
                        message=self.message, result=self.result)

    def run(self, fn, key):
        state, message, result = "failed", "", None
        try:
            self.client = DeepSeek(key, transport=self.transport)
            result = fn(self)
            state = "done"
        except (ValueError, RuntimeError) as exc:
            message = str(exc)[:300]
        except Exception:
            logging.exception("Play worker failed")
            message = "生成中断，请检查服务日志并重新确认存档。"
        finally:
            with self.lock:
                if self.state == "cancelling":
                    state, message = "cancelled", "已取消，本轮未写入。已发出的请求仍可能计费。"
                self.client = None
                self.state, self.message, self.result = state, message, result
                self.finished = monotonic()


def forget(scope, session):
    with _lock:
        for key in list(_jobs):
            if key[:3] == (scope, "session", session):
                del _jobs[key]


def handle(data, scope, api_key, fn):
    request = data.get("requestId")
    kind = "session" if "session" in data else "world"
    owner = data.get(kind)
    revision = data.get("revision")
    if (not isinstance(request, str) or not 1 <= len(request) <= 100 or
            not isinstance(owner, str) or not 1 <= len(owner) <= 128 or
            type(revision) is not int or ("session" in data and "world" in data)):
        raise ValueError("回合引用无效")
    action = data["action"]
    key = (scope, kind, owner, revision, request)
    with _lock:
        now = monotonic()
        for k, j in list(_jobs.items()):
            if j.finished is not None and now - j.finished > TTL:
                del _jobs[k]
        job = _jobs.get(key)
        if action != "turn-start":
            if not job:
                return dict(state="missing", message="服务已重启或回合已过期。请核对存档后重试。")
            row = job.snapshot(action == "turn-cancel")
            if action == "turn-info":
                row["input"] = job.inputs
            return row
        if not api_key or data.get("send") is not True:
            raise ValueError("请配置 DeepSeek 并确认发送本轮资料。")
        actors = data.get("actors")
        if (not isinstance(actors, list) or not 1 <= len(actors) <= 3
                or any(not isinstance(a, str) or not 1 <= len(a) <= 100 for a in actors)
                or not isinstance(data.get("wish"), str) or not 1 <= len(data["wish"]) <= 500
                or not isinstance(data.get("brief", ""), str) or len(data.get("brief", "")) > 1600):
            raise ValueError("请核对角色、行动和前情长度。")
        digest = hashlib.sha256(json.dumps(
            [data.get(k) for k in ("wish", "actors", "brief")], sort_keys=True
        ).encode()).hexdigest()
        if job:
            if job.digest != digest:
                raise ValueError("请求编号已用于其他行动。")
            return job.snapshot()
        if sum(j.finished is None for j in _jobs.values()) >= 8:
            raise ValueError("当前生成任务过多，请稍后重试。")
        if len(_jobs) >= 128:
            oldest = min((k for k in _jobs if _jobs[k].finished is not None),
                         key=lambda k: _jobs[k].finished)
            del _jobs[oldest]
        _jobs[key] = job = Job(digest)
        job.inputs = {k: data.get(k) for k in ("wish", "actors", "brief")}
        threading.Thread(target=job.run, args=(fn, api_key), daemon=True,
                         name="play-turn").start()
        return job.snapshot()

"""Record logical calls, including worker threads and failures. No raw prompts."""

import hashlib
import json
from threading import Lock, local
from time import perf_counter
from urllib.request import urlopen
from src.deepseek import DeepSeek, usage_sink


def digest(data):
    return hashlib.sha256(
        json.dumps(data, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


class Budget:
    def __init__(self, limit):
        self.remaining = limit
        self.lock = Lock()

    def reserve(self):
        with self.lock:
            if self.remaining <= 0:
                raise RuntimeError("HTTP request budget exhausted")
            self.remaining -= 1


class Recorder:
    def __init__(self, mode, fixture, budget, tape, key):
        self.mode = mode
        self.fixture = fixture
        self.spans = []
        self.turn_ms = []
        self.records = []
        self.pending = list(tape or [])
        self.lock = Lock()
        self.local = local()
        self.turn = 1
        self.errors = []
        self.start = perf_counter()
        self.budget = budget
        if mode == "live":
            if not key or not budget:
                raise ValueError("live requires key and budget")
            self.provider = DeepSeek(key, transport=self.transport)

    def transport(self, *args, **kwargs):
        self.budget.reserve()
        self.local.span["http"] += 1
        return urlopen(*args, **kwargs)

    def complete(self, role, prompt, context, max_tokens):
        actor = (
            context["context"]["self"]["name"] if role == "character-simulator" else ""
        )
        fingerprint = digest([role, prompt, context, max_tokens])
        start = perf_counter()
        with self.lock:
            span = dict(
                id=len(self.spans) + 1,
                turn=self.turn,
                role=role,
                actor=actor,
                start_ms=round((start - self.start) * 1000, 3),
                http=0,
                usage=[],
                status="error",
            )
            self.spans.append(span)
            occurrence = sum(
                s["turn"] == self.turn and s["role"] == role and s["actor"] == actor
                for s in self.spans
            )
        self.local.span = span
        token = usage_sink.set(span["usage"].append)
        try:
            self.fixture.inspect(self, role, actor, context)
            if self.mode == "mock":
                output = self.fixture.respond(role, occurrence, self.turn)
            elif self.mode == "replay":
                with self.lock:
                    pos = next(
                        (
                            i
                            for i, e in enumerate(self.pending)
                            if e["key"] == fingerprint
                            and e["turn"] == self.turn
                            and e["role"] == role
                        ),
                        None,
                    )
                    if pos is None:
                        raise RuntimeError("replay mismatch")
                    output = self.pending.pop(pos)["response"]
            elif self.mode == "live":
                output = self.provider.complete(role, prompt, context, max_tokens)
            else:
                raise ValueError("invalid mode")
            if role in ("scene-writer", "character-simulator") and self.fixture.leaks(
                output
            ):
                self.errors.append("forbidden-output")
            if (
                actor
                and actor == self.fixture.c["actors"][0]
                and "secret" in self.fixture.c
                and self.fixture.c["secret"] in str(output)
            ):
                self.errors.append("private-output")
            span["status"] = "ok"
            with self.lock:
                self.records.append(
                    dict(role=role, key=fingerprint, turn=self.turn, response=output)
                )
            return output
        finally:
            usage_sink.reset(token)
            span["ms"] = round((perf_counter() - start) * 1000, 3)

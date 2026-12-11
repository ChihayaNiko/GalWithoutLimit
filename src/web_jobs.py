"""Persist local web run inputs and recover writing or script conversion."""
import json
import re
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import mkdtemp
from time import monotonic
from threading import Lock

from .deepseek import usage_sink
from .novel import NovelFailure, find_chapters, preview_brief
from .studio import snapshot_brief


class Usage:
    def __init__(self):
        self.started = monotonic()
        self.input = 0
        self.output = 0
        self.reported = False

    def add(self, usage):
        for name, key in (("input", "prompt_tokens"), ("output", "completion_tokens")):
            count = usage.get(key)
            if type(count) is int and count >= 0:
                setattr(self, name, getattr(self, name) + count)
                self.reported = True

    def result(self, output=None):
        details = {"seconds": round(monotonic() - self.started, 1)}
        if self.reported:
            details["model"] = {"input": self.input, "output": self.output}
        if output is not None:
            try:
                upstream = json.loads((output / "meta/usage.json").read_text(encoding="utf-8"))
                totals = upstream["overall"]
                details["writing"] = {key: totals[key] for key in ("input", "output")}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return details


class WebJobs:
    def __init__(self, root, fixture):
        self.root = root
        self.fixture = fixture
        self.active = Lock()

    def run(self, harness, request, send, *, job=None):
        if not self.active.acquire(blocking=False):
            raise RuntimeError("已有续写或转换任务正在运行，请等待结束后再试。")
        usage = Usage()
        token = usage_sink.set(usage.add)
        output = None
        try:
            if job is None:
                self.root.mkdir(exist_ok=True)
                workspace = Path(mkdtemp(prefix="play-", dir=self.root))
                (workspace / "web-job.json").write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
            else:
                if not isinstance(job, str) or not re.fullmatch(r"play-[a-z0-9_]{8}", job):
                    raise ValueError("任务编号无效。")
                workspace = self.root / job
                if workspace.resolve().parent != self.root.resolve():
                    raise ValueError("任务路径无效。")
                try:
                    request = json.loads((workspace / "web-job.json").read_text(encoding="utf-8"))
                except FileNotFoundError:
                    raise ValueError("没有找到可恢复的网页任务。") from None

            send({"type": "job", "job": workspace.name})
            assets = self.fixture["assets"] if request["sampleAssets"] else ()
            brief = workspace / "brief.md"
            if not brief.is_file():
                send({"type": "stage", "stage": "intent", "attempt": 1})
                snapshot = request["snapshot"]
                content = (
                    snapshot_brief(snapshot, request["instruction"], assets) if snapshot is not None
                    else preview_brief(self.fixture, request["instruction"])
                )
                brief.write_text(content, encoding="utf-8")
            output = workspace / "output/novel"
            if not find_chapters(output):
                send({"type": "stage", "stage": "story", "attempt": 1})
                with (workspace / "ainovel.log").open("ab") as log:
                    try:
                        output = harness.run_novel(workspace, None if output.exists() else brief, timeout=900, log=log)
                    except TimeoutExpired:
                        raise RuntimeError("续写超时，任务进度已保留。") from None
                    except NovelFailure as error:
                        raise RuntimeError(f"{error} runs/{workspace.name}/ainovel.log") from None

            chapters = find_chapters(output)
            send({"type": "stage", "stage": "cot", "attempt": 1})
            _, script = harness.export_gal(chapters[:1], assets, branches=request["branches"])[0]
            reviews = []
            for path in sorted((chapters[0].parent.parent / "reviews").glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    reviews.append({"file": path.name, "verdict": data.get("verdict"), "summary": data.get("summary")})
                except (ValueError, OSError, AttributeError):
                    continue
            return {"engine": "ainovel-cli", "reviews": reviews, "workspace": f"runs/{workspace.name}",
                    "chapterCount": len(chapters), "scene": script, "snapshot": request["snapshot"],
                    "sampleAssets": request["sampleAssets"], "metrics": usage.result(output)}
        except (ValueError, RuntimeError):
            send({"type": "metrics", "metrics": usage.result(output)})
            raise
        finally:
            usage_sink.reset(token)
            self.active.release()

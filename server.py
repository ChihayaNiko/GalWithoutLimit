import json
import logging
import os
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import mkdtemp
from urllib.parse import urlsplit

from src.demo import DemoAgents, EXAMPLES
from src.pipeline import generate_scene
from src.harness import Harness
from src.novel import NovelFailure, find_chapters, preview_brief


ROOT = Path(__file__).resolve().parent
FIXTURE = json.loads((ROOT / "fixtures/last-train.json").read_text(encoding="utf-8"))
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    **{asset["path"]: (asset["path"].lstrip("/"), "image/jpeg") for asset in FIXTURE["assets"]},
}


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


class GameHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, agents, harness, **kwargs):
        self.agents = agents
        self.harness = harness
        super().__init__(*args, **kwargs)

    def reply(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, status, data):
        self.reply(status, "application/json; charset=utf-8", json_bytes(data))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/fixture":
            fixture = {key: FIXTURE[key] for key in ("title", "summary", "sourceScene", "assets", "characters")}
            return self.reply_json(200, {**fixture, "demo": not self.harness.api_key, "examples": EXAMPLES})
        if path not in FILES:
            return self.reply_json(404, {"error": "没有找到页面。"})
        filename, mime = FILES[path]
        try:
            data = (ROOT / "public" / filename).read_bytes()
        except FileNotFoundError:
            return self.reply_json(404, {"error": "没有找到素材。"})
        return self.reply(200, mime, data)

    def read_instruction(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("请求长度无效。") from None
        if not 0 < size <= 8192:
            raise ValueError("请求内容为空或太长。")
        try:
            data = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError):
            raise ValueError("请提交有效的 JSON。") from None
        instruction = data.get("instruction") if isinstance(data, dict) else None
        if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 1200:
            raise ValueError("请输入 1–1200 字的剧情指令。")
        branches = data.get("branches", False)
        if type(branches) is not bool:
            raise ValueError("短分支开关必须为布尔值。")
        return instruction.strip(), branches

    def do_POST(self):
        if urlsplit(self.path).path != "/api/generate":
            return self.reply_json(404, {"error": "没有找到页面。"})
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            return self.reply_json(403, {"error": "请从本地游戏页面发起生成。"})
        if self.headers.get_content_type() != "application/json":
            return self.reply_json(415, {"error": "需要 application/json 请求。"})
        try:
            instruction, branches = self.read_instruction()
        except ValueError as error:
            return self.reply_json(400, {"error": str(error)})

        # HTTP/1.0 closes the connection after the last streamed record.
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

        def send(event):
            self.wfile.write(json_bytes(event) + b"\n")
            self.wfile.flush()

        def on_stage(stage, attempt):
            send({"type": "stage", "stage": stage, "attempt": attempt})

        try:
            result = (
                self.generate_novel(instruction, on_stage, branches=branches) if self.harness.api_key
                else generate_scene(self.agents, FIXTURE, instruction, on_stage)
            )
            send({"type": "result", "result": result})
        except (BrokenPipeError, ConnectionResetError):
            return
        except (ValueError, RuntimeError) as error:
            self.send_error_event(send, str(error))
        except Exception:
            logging.exception("Generation failed")
            self.send_error_event(send, "续写失败，请查看本地服务日志。")

    def generate_novel(self, instruction, on_stage, *, branches=False):
        on_stage("intent", 1)
        runs = ROOT / "runs"
        runs.mkdir(exist_ok=True)
        workspace = Path(mkdtemp(prefix="play-", dir=runs))
        brief = workspace / "brief.md"
        brief.write_text(preview_brief(FIXTURE, instruction), encoding="utf-8")
        on_stage("story", 1)

        with (workspace / "ainovel.log").open("wb") as log:
            try:
                output = self.harness.run_novel(workspace, brief, timeout=900, log=log)
            except TimeoutExpired:
                raise RuntimeError(f"续写超时。可从 runs/{workspace.name} 恢复运行。") from None
            except NovelFailure as error:
                raise RuntimeError(f"{error} runs/{workspace.name}/ainovel.log") from None

        chapters = find_chapters(output)
        on_stage("cot", 1)
        try:
            _, script = self.harness.export_gal(chapters[:1], FIXTURE["assets"], branches=branches)[0]
        except (ValueError, RuntimeError) as error:
            options = "--fixture-assets --branches" if branches else "--fixture-assets"
            raise RuntimeError(
                f"{error} 章节已保存，可用 gal.py script runs/{workspace.name} {options} 重试转换。"
            ) from None
        book = chapters[0].parent.parent
        reviews = []
        for path in sorted((book / "reviews").glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            reviews.append({"file": path.name, "verdict": data.get("verdict"), "summary": data.get("summary")})
        return {
            "status": "completed", "engine": "ainovel-cli", "reviews": reviews,
            "workspace": f"runs/{workspace.name}", "chapterCount": len(chapters),
            "scene": script,
        }

    def send_error_event(self, send, message):
        try:
            send({"type": "error", "message": message})
        except (BrokenPipeError, ConnectionResetError):
            pass


def load_local_config():
    path = ROOT / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        name = name.strip()
        if separator and name in ("DEEPSEEK_API_KEY", "GAL_PORT"):
            os.environ.setdefault(name, value.strip().strip("'\x22"))


def main():
    load_local_config()
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    port = int(os.getenv("GAL_PORT", "4173"))
    with ThreadingHTTPServer(("127.0.0.1", port), partial(GameHandler, agents=DemoAgents(), harness=Harness(api_key))) as server:
        mode = "ainovel-cli · DeepSeek V4.1 Flash" if api_key else "离线演示"
        print(f"GalWithoutLimit · http://127.0.0.1:{server.server_port} · {mode}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
FILES = {
    "/visual.js": ("visual.js", "text/javascript; charset=utf-8"),
    "/model-center.js": ("model-center.js", "text/javascript; charset=utf-8"),
    "/library.js": ("library.js", "text/javascript; charset=utf-8"),
    "/library.css": ("library.css", "text/css; charset=utf-8"),
    "/coast.svg": ("coast.svg", "image/svg+xml"),
    "/storage.js": ("storage.js", "text/javascript; charset=utf-8"),
    "/stage-art.js": ("stage-art.js", "text/javascript; charset=utf-8"),
    "/stage-media.js": ("stage-media.js", "text/javascript; charset=utf-8"),
    "/turn-ui.js": ("turn-ui.js", "text/javascript; charset=utf-8"),
    "/play.js": ("play.js", "text/javascript; charset=utf-8"),
    "/play.css": ("play.css", "text/css; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/worldlines.js": ("worldlines.js", "text/javascript; charset=utf-8"),
    "/evolution.js": ("evolution.js", "text/javascript; charset=utf-8"),
    "/reading": ("index.html", "text/html; charset=utf-8"),
}


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


class GameHandler(BaseHTTPRequestHandler):
    def reply(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, status, data):
        self.reply(status, "application/json; charset=utf-8", json_bytes(data))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path not in FILES:
            return self.reply_json(404, {"error": "没有找到页面。"})
        filename, mime = FILES[path]
        try:
            data = (ROOT / "public" / filename).read_bytes()
        except FileNotFoundError:
            return self.reply_json(404, {"error": "没有找到素材。"})
        return self.reply(200, mime, data)

    def read_json(self, limit=12 * 1024 * 1024):
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("请求长度无效。") from None
        if not 0 < size <= limit:
            raise ValueError("请求内容为空或太长。")
        try:
            data = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError):
            raise ValueError("请提交有效的 JSON。") from None
        if not isinstance(data, dict):
            raise ValueError("请求需要是 JSON 对象。")
        return data

    def do_POST(self):
        path = urlsplit(self.path).path
        if path != "/api/reading":
            return self.reply_json(404, {"error": "没有找到页面。"})
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            return self.reply_json(403, {"error": "请从本地游戏页面发起生成。"})
        if self.headers.get_content_type() != "application/json":
            return self.reply_json(415, {"error": "需要 application/json 请求。"})
        try:
            data = self.read_json()
            from src.reading import handle
            if data.get("action") in ("session-key", "model-setup"):
                host = self.headers.get("Host","").split(":")[0].lower()
                if not origin or host not in ("127.0.0.1","localhost"):
                    return self.reply_json(403, {"error":"请使用本机设置页面。"})
            if data.get("action") == "session-key":
                key = data.get("key")
                if not isinstance(key,str) or not 10 <= len(key) <= 256 or not key.isascii() or not key.isprintable() or " " in key:
                    raise ValueError("请检查密钥是否完整，且不含空格。")
                self.server.reading_key = key
                return self.reply_json(200, {"ok":True})
            result = handle(data, self.server.reading_key)
            if data.get("action") in ("play-asset", "play-voice"):
                return self.reply(200, *result)
            return self.reply_json(200, result)
        except ValueError as error:
            return self.reply_json(400, {"error": str(error)})
        except RuntimeError as error:
            return self.reply_json(502, {"error": str(error)})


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
    from src.full_setup import activate
    activate()
    load_local_config()
    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    port = int(os.getenv("GAL_PORT", "4173"))
    with ThreadingHTTPServer(("127.0.0.1", port), GameHandler) as server:
        server.reading_key = api_key
        mode = "本地游戏续写 · DeepSeek" if api_key else "本地游戏读取"
        print(f"GalWithoutLimit · http://127.0.0.1:{server.server_port} · {mode}", flush=True)
        from src.live_reader import watcher
        from src.story_index import index
        from src.reading import library
        (ROOT/'runs').mkdir(exist_ok=True)
        from src.game_library import catalog
        from src.knowledge import legacy
        catalog.start()
        if (ROOT/'runs/senren.json').exists():
            index.start(library)
            watcher.start()
            try:
                legacy.sync(library())
                legacy.start()
            except Exception:
                logging.exception("Knowledge sync")
                legacy.state="资料同步失败"
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            legacy.stop()
            watcher.stop()
            catalog.stop()


if __name__ == "__main__":
    main()

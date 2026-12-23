import json
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

from server import GameHandler


class ReadingServerTest(unittest.TestCase):
    def test_reading_and_retired_routes(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), GameHandler) as server:
            server.reading_key = "initial"
            thread = Thread(target=server.serve_forever, args=(0.01,))
            thread.start()
            try:
                def post(path, **data):
                    conn = HTTPConnection(*server.server_address, timeout=3)
                    try:
                        conn.request("POST", "/api/" + path, json.dumps(data), {
                            "Content-Type": "application/json",
                            "Origin": f"http://127.0.0.1:{server.server_port}",
                        })
                        response = conn.getresponse()
                        return response.status, response.read()
                    finally:
                        conn.close()

                for name in ("generate", "retry", "export", "audit", "rewrite"):
                    self.assertEqual(post(name)[0], 404)
                with patch("src.reading.handle", return_value={"ok": True}) as handle:
                    self.assertEqual(post("reading", action="catalog")[0], 200)
                    handle.assert_called_with({"action": "catalog"}, "initial")
                    self.assertEqual(post("reading", action="session-key", key="test-key-123")[0], 200)
                    handle.return_value = ("image/png", b"asset")
                    self.assertEqual(post("reading", action="play-asset"), (200, b"asset"))
                    handle.assert_called_with({"action": "play-asset"}, "test-key-123")
            finally:
                server.shutdown()
                thread.join()

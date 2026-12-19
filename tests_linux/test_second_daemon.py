"""A second Doji must not start next to a running one: it would run every automation twice."""

from __future__ import annotations

import http.server
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from doji_linux.config import SettingsStore
from doji_linux.server import AlreadyRunning, DojiRuntime
from tests_linux.test_action_log import QuietDesktop


class SecondDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def port_answering(self, body: bytes) -> int:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: object) -> None:
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def runtime(self, port: int) -> DojiRuntime:
        return DojiRuntime(
            port=port,
            settings_store=SettingsStore(path=self.folder / "settings.json"),
            desktop_service=QuietDesktop(),
            manifest_path=self.folder / "manifest.json",
        )

    def test_gives_way_to_a_running_doji(self) -> None:
        port = self.port_answering(json.dumps({"ok": True, "contractVersion": "x"}).encode())
        with self.assertRaises(AlreadyRunning):
            self.runtime(port).start()
        self.assertFalse((self.folder / "manifest.json").exists(), "the address of the running one must stay")

    def test_takes_another_port_when_some_other_program_has_it(self) -> None:
        runtime = self.runtime(self.port_answering(b"<html></html>"))
        address = runtime.start()
        self.addCleanup(runtime.stop)
        self.assertNotEqual(address, f"http://127.0.0.1:{runtime.requested_port}")


if __name__ == "__main__":
    unittest.main()

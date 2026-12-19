"""Integration tests for the loopback Doji Linux HTTP server, settings, and manifest."""

from __future__ import annotations

import http.client
import json
import os
import stat
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from doji_linux import guard_hook, mcp_server
from doji_linux.branding import CONTRACT_VERSION
from doji_linux.config import SettingsStore
from doji_linux.desktop_service import DesktopService
from doji_linux.linux.hyprland import HyprlandBackend
from doji_linux.server import DojiRuntime
from tests_linux.test_linux_bridge import MockHyprRunner


class TestDojiHTTPServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        self.settings = SettingsStore(path=tmp_path / "settings.json")
        self.desktop = DesktopService(hyprland=HyprlandBackend(runner=MockHyprRunner()))
        self.runtime = DojiRuntime(
            host="127.0.0.1",
            port=0,
            settings_store=self.settings,
            desktop_service=self.desktop,
            manifest_path=tmp_path / "runtime-manifest.json",
        )
        self.base_url = self.runtime.start(write_manifest=True)

    def tearDown(self) -> None:
        self.runtime.stop()
        self.tmp.cleanup()

    def _get(self, path: str, *, auth: bool = True) -> dict:
        req = urllib.request.Request(f"{self.base_url}{path}", headers=self.runtime.auth_headers if auth else {})
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post(self, path: str, body: dict, *, auth: bool = True) -> dict:
        headers = {"Content-Type": "application/json", **(self.runtime.auth_headers if auth else {})}
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_agent_ask_stream_sends_start_delta_done_then_closes(self) -> None:
        """Regression: the SSE stream had no length and stayed open (HTTP/1.1 keep-alive),
        so curl in the shell never exited and the panel stayed "working" forever."""

        def fake_run(body, on_delta=None):
            on_delta("Hel")
            on_delta("Hello")
            return {"ok": True, "status": "completed", "summary": "Hello", "tier": "answer"}

        host, port = self.base_url.replace("http://", "").split(":")
        with patch.object(self.runtime.agent, "run", side_effect=fake_run):
            conn = http.client.HTTPConnection(host, int(port), timeout=5.0)
            conn.request("POST", "/v1/agent/ask", body=json.dumps({"prompt": "who invented Linux?"}),
                         headers={"Content-Type": "application/json", **self.runtime.auth_headers})
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8")  # times out if the server never closes
            conn.close()

        frames = [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:")]
        self.assertEqual([f["type"] for f in frames], ["start", "delta", "delta", "done"])
        self.assertEqual(frames[0]["tier"], "answer")
        self.assertEqual(frames[-1]["result"]["summary"], "Hello")

    def test_health_bootstrap_routes_and_manifest(self) -> None:
        health = self._get("/health", auth=False)
        self.assertTrue(health["ok"])
        self.assertEqual(health["contractVersion"], CONTRACT_VERSION)

        boot = self._get("/v1/bootstrap")
        self.assertEqual(boot["baseURL"], self.base_url)
        self.assertIn("permissions", boot)
        self.assertGreater(len(boot["routes"]), 15)

        routes = self._get("/v1/routes")
        self.assertIn("guide", routes)
        self.assertGreater(len(routes["routes"]), 15)

        manifest = json.loads(self.runtime.manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["baseURL"], self.base_url)
        self.assertEqual(manifest["token"], self.runtime.api_token)
        for name in ("runtime-manifest.json", "curl-auth", "api-token"):
            path = self.runtime.manifest_path.with_name(name)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, name)
        self.assertIn(f"Authorization: Bearer {self.runtime.api_token}", self.runtime.manifest_path.with_name("curl-auth").read_text())
        self.assertEqual(self.runtime.manifest_path.with_name("api-token").read_text().strip(), self.runtime.api_token)

    def test_the_control_panel_in_a_browser(self) -> None:
        with urllib.request.urlopen(f"{self.base_url}/control", timeout=5.0) as resp:
            self.assertIn("<title>Doji</title>", resp.read().decode("utf-8"))
            self.assertIn("frame-ancestors 'none'", resp.headers["Content-Security-Policy"])
            self.assertEqual(resp.headers["X-Frame-Options"], "DENY")
        with urllib.request.urlopen(f"{self.base_url}/assets/doji_logo.png", timeout=5.0) as resp:
            self.assertEqual(resp.headers.get("Content-Type"), "image/png")
            self.assertGreater(len(resp.read()), 1000)
        with self.assertRaises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(urllib.request.Request(f"{self.base_url}/assets/../server.py", headers=self.runtime.auth_headers), timeout=5.0)
        missing.exception.close()
        self.assertEqual(missing.exception.code, 404)

    def test_settings_and_discovery_routes(self) -> None:
        avail = self._get("/v1/agent/availability")
        self.assertTrue(avail["available"])
        self.assertEqual(avail["defaultMode"], "coding_agent")

        updated = self._post("/v1/agent/settings", {"codingAgent": "agy", "safetyMode": "auto_with_guardrails"})
        self.assertEqual(updated["codingAgent"], "agy")

        apps = self._post("/v1/list_apps", {})
        self.assertEqual(len(apps["runningApps"]), 2)

        wins = self._post("/v1/list_windows", {"app": "foot"})
        self.assertEqual(len(wins["windows"]), 1)

        hi = self._post("/v1/highlight_window", {"window": wins["windows"][0]["windowID"]})
        self.assertTrue(hi["ok"])

    def test_web_pages_cannot_reach_doji(self) -> None:
        """A page in the browser can send requests to this computer too. Only Doji's own page may."""
        host, port = self.base_url.replace("http://", "").split(":")

        def status(method: str, path: str, **headers: str) -> int:
            conn = http.client.HTTPConnection(host, int(port), timeout=5.0)
            self.addCleanup(conn.close)
            conn.request(method, path, body="{}" if method == "POST" else None, headers={"Content-Type": "text/plain", **self.runtime.auth_headers, **headers})
            answer = conn.getresponse()
            answer.read()
            return answer.status

        for headers, expected in (
            ({"Origin": "https://evil.example"}, 403), ({"Origin": "null"}, 403), ({"Host": "evil.example"}, 403),
            ({"Sec-Fetch-Site": "cross-site"}, 403),
            ({"Origin": self.base_url}, 200), ({"Origin": f"http://localhost:{port}", "Host": f"localhost:{port}"}, 200), ({}, 200),
        ):
            self.assertEqual(status("GET", "/v1/agent/state", **headers), expected, headers)
            self.assertEqual(status("POST", "/v1/agent/hold", **headers), expected, headers)

    def test_port_requires_the_local_key_and_supports_cookie_sessions(self) -> None:
        host, port = self.base_url.replace("http://", "").split(":")

        def call(method: str, path: str, body: dict | None = None, **headers: str) -> tuple[int, dict, str]:
            conn = http.client.HTTPConnection(host, int(port), timeout=5.0)
            self.addCleanup(conn.close)
            raw = json.dumps(body) if body is not None else None
            conn.request(method, path, body=raw, headers={"Content-Type": "application/json", **headers})
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            return resp.status, data, resp.getheader("Set-Cookie") or ""

        # Unauthenticated, wrong key, or token in query string are all rejected.
        for path in ("/v1/bootstrap", "/v1/setup", "/v1/agent/settings", f"/v1/agent/state?token={self.runtime.api_token}"):
            code, _, _ = call("GET", path)
            self.assertEqual(code, 401, path)
        for path in ("/v1/list_windows", "/v1/click", "/v1/agent/ask", "/v1/check_command"):
            code, _, _ = call("POST", path, {})
            self.assertEqual(code, 401, path)
        self.assertEqual(call("GET", "/v1/agent/state", Authorization="Bearer wrong-key")[0], 401)

        # Exchanging the key for a session cookie unlocks the browser panel with HttpOnly + SameSite=Strict.
        code, body, cookie = call("POST", "/v1/auth/session", {"token": self.runtime.api_token})
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        pair = cookie.split(";", 1)[0]
        self.assertEqual(call("GET", "/v1/agent/state", Cookie=pair)[0], 200)
        self.assertEqual(call("POST", "/v1/agent/hold", {"on": False}, Cookie=pair)[0], 200)
        # Cross-site requests are still refused even with the cookie.
        self.assertEqual(call("POST", "/v1/agent/hold", {"on": False}, Cookie=pair, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        # Logout clears the cookie.
        code, _, cleared = call("POST", "/v1/auth/logout", {})
        self.assertEqual(code, 200)
        self.assertIn("Max-Age=0", cleared)

        # Repeated bad key attempts hit rate limiting.
        for _ in range(10):
            self.assertEqual(call("POST", "/v1/auth/session", {"token": "nope"})[0], 401)
        self.assertEqual(call("POST", "/v1/auth/session", {"token": self.runtime.api_token})[0], 429)

    def test_mcp_and_guard_hook_authenticate_with_manifest_token(self) -> None:
        with patch.object(mcp_server, "runtime_manifest_path", return_value=self.runtime.manifest_path), \
             patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DOJI_BASE_URL", None)
            os.environ.pop("DOJI_API_TOKEN", None)
            apps = mcp_server.call_doji_tool("list_apps", {})
            self.assertEqual(len(apps["runningApps"]), 2)
        with patch("doji_linux.branding.runtime_manifest_path", return_value=self.runtime.manifest_path):
            self.assertTrue(guard_hook.ask_doji(self.base_url, "ls", None)["allow"])

    def test_a_question_over_http(self) -> None:
        answers: list[dict] = []
        asking = threading.Thread(target=lambda: answers.append(self._post("/v1/ask_user", {"question": "Send this to Ana?", "detail": "Hi"})), daemon=True)
        asking.start()
        until = time.monotonic() + 3
        while (state := self._get("/v1/agent/state"))["state"] != "asking" and time.monotonic() < until:
            time.sleep(0.01)
        question = state["question"]
        self.assertEqual((question["text"], question["detail"], question["yes"]), ("Send this to Ana?", "Hi", "Send"))
        self.assertTrue(self._post("/v1/agent/answer", {"id": question["id"], "yes": True})["ok"])
        asking.join(5)
        self.assertTrue(answers[0]["approved"])
        self.assertFalse(self._post("/v1/agent/answer", {"id": question["id"], "yes": True})["ok"], "it isn't open any more")

    def test_an_agents_own_commands_are_judged(self) -> None:
        self.assertTrue(self._post("/v1/check_command", {"command": "ls"})["allow"])
        refused = self._post("/v1/check_command", {"command": "rm -rf ~", "folder": "/tmp"})
        self.assertFalse(refused["allow"])
        self.assertIn("run it yourself", refused["summary"])

    def test_unknown_route_returns_404_json(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get("/v1/does_not_exist")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()


class TestFixedPortFallback(unittest.TestCase):
    def test_taken_port_falls_back_to_a_free_one(self) -> None:
        import socket

        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        taken = blocker.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp:
            runtime = DojiRuntime(
                host="127.0.0.1",
                port=taken,
                settings_store=SettingsStore(path=Path(tmp) / "settings.json"),
                desktop_service=DesktopService(hyprland=HyprlandBackend(runner=MockHyprRunner())),
                manifest_path=Path(tmp) / "runtime-manifest.json",
            )
            try:
                base_url = runtime.start(write_manifest=False)
                self.assertNotEqual(base_url, f"http://127.0.0.1:{taken}")
                with urllib.request.urlopen(f"{base_url}/health", timeout=5.0) as resp:
                    self.assertEqual(resp.status, 200)
            finally:
                runtime.stop()
                blocker.close()

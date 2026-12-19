"""Tests for skills/_lib/send_file.py -- the three result lines against a fake launcher.

Run:  python -m unittest discover -s tests -v

The fake launcher is a loopback `http.server` on an ephemeral port; nothing here reaches a
real app-launcher-lite.
"""

from __future__ import annotations

import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "_lib"))

import send_file as sf  # noqa: E402

SID = "0123456789abcdef0123456789abcdef"


class FakeLauncher:
    """A loopback launcher whose reply to every POST is set per test."""

    def __init__(self, status: int = 200, payload: Any = None, delay: float = 0.0, raw: Optional[bytes] = None,
                 location: Optional[str] = None):
        self.status, self.payload, self.delay, self.raw, self.location = status, payload, delay, raw, location
        self.requests: List[Tuple[str, Dict[str, Any]]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self) -> None:  # the scheme probe
                self.send_response(200)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                outer.requests.append((self.path, json.loads(self.rfile.read(length) or b"{}")))
                time.sleep(outer.delay)
                body = outer.raw if outer.raw is not None else json.dumps(outer.payload).encode("utf-8")
                try:
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "application/json")
                    if outer.location:
                        self.send_header("Location", outer.location)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:  # the client gave up first (the timeout test)
                    pass

            def log_message(self, *args: Any) -> None:
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self) -> "FakeLauncher":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


def accepted(entry_id: str = "e1") -> Dict[str, Any]:
    return {"ok": True, "session_id": SID, "entry": {"id": entry_id}}


def refusal(reason: str, message: str = "") -> Dict[str, Any]:
    return {"detail": {"reason": reason, "message": message}}


class SendOutcomeTests(unittest.TestCase):
    env = {"APP_LAUNCHER_SESSION_ID": SID}

    def send(self, launcher: FakeLauncher, **kwargs: Any) -> Tuple[int, str]:
        return sf.send("some/file.png", env=self.env, base_url=launcher.url, **kwargs)

    def test_accepted_file_is_sent_with_the_entry_id(self):
        with FakeLauncher(200, accepted("abc123")) as launcher:
            code, line = self.send(launcher, caption="a caption")
        self.assertEqual((code, line), (sf.EXIT_SENT, "SENT=abc123"))
        route, body = launcher.requests[0]
        self.assertEqual(route, f"/api/claude-code/sessions/{SID}/outbox")
        self.assertEqual(body["caption"], "a caption")
        self.assertTrue(Path(body["path"]).is_absolute())

    def test_launcher_refusal_is_relayed_with_its_reason(self):
        with FakeLauncher(403, refusal("out_of_root", "outside the session folder")) as launcher:
            code, line = self.send(launcher)
        self.assertEqual((code, line), (sf.EXIT_REFUSED, "REFUSED=out_of_root: outside the session folder"))

    def test_session_host_down_is_unavailable_not_refused(self):
        with FakeLauncher(503, refusal(sf.SESSION_HOST_UNREACHABLE, "the session-host is not answering")) as launcher:
            code, line = self.send(launcher)
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=session_host_unreachable"))

    def test_a_timeout_is_unavailable_never_sent(self):
        with FakeLauncher(200, accepted(), delay=1.0) as launcher:
            code, line = self.send(launcher, timeout=0.2)
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=no-reply-within-"))
        self.assertNotIn("SENT", line)

    def test_nothing_listening_is_unavailable(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        code, line = sf.send("x.png", env=self.env, base_url=url)
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=launcher-unreachable"))

    def test_a_2xx_without_a_stored_entry_is_unavailable(self):
        with FakeLauncher(200, {"ok": True}) as launcher:
            code, line = self.send(launcher)
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=unexpected-reply"))

    def test_a_non_json_reply_is_unavailable(self):
        with FakeLauncher(200, raw=b"<html>not json</html>") as launcher:
            code, line = self.send(launcher)
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=unexpected-reply"))

    def test_a_launcher_without_the_route_is_unavailable(self):
        with FakeLauncher(404, {"detail": "Not Found"}) as launcher:
            code, line = self.send(launcher)
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=endpoint-missing"))

    def test_no_session_identity_is_unavailable_without_a_request(self):
        with FakeLauncher(200, accepted()) as launcher:
            code, line = sf.send("x.png", env={}, base_url=launcher.url)
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=no-launcher-session"))
        self.assertEqual(launcher.requests, [])

    def test_a_job_run_posts_to_its_own_outbox_route(self):
        env = {"APP_LAUNCHER_JOB_ID": "job 1", "APP_LAUNCHER_JOB_RUN_ID": "run-2"}
        with FakeLauncher(200, accepted("j1")) as launcher:
            code, line = sf.send("x.png", env=env, base_url=launcher.url)
        self.assertEqual((code, line), (sf.EXIT_SENT, "SENT=j1"))
        self.assertEqual(launcher.requests[0][0], "/api/jobs/job%201/runs/run-2/outbox")

    def test_a_session_id_wins_over_a_job_identity(self):
        env = {**self.env, "APP_LAUNCHER_JOB_ID": "j", "APP_LAUNCHER_JOB_RUN_ID": "r"}
        with FakeLauncher(200, accepted()) as launcher:
            sf.send("x.png", env=env, base_url=launcher.url)
        self.assertEqual(launcher.requests[0][0], f"/api/claude-code/sessions/{SID}/outbox")

    def test_a_non_loopback_base_url_is_refused_before_any_request(self):
        code, line = sf.send("x.png", env=self.env, base_url="http://192.0.2.1:8465")
        self.assertEqual(code, sf.EXIT_UNAVAILABLE)
        self.assertTrue(line.startswith("UNAVAILABLE=bad-base-url"))


    def test_a_redirect_is_never_followed(self):
        with FakeLauncher(200, accepted()) as elsewhere, FakeLauncher(302, {}, location=elsewhere.url + "/x") as launcher:
            code, line = self.send(launcher)
        self.assertEqual((code, line), (sf.EXIT_UNAVAILABLE, "UNAVAILABLE=unexpected-http-302"))
        self.assertEqual(elsewhere.requests, [])

    def test_the_post_itself_refuses_a_non_loopback_url(self):
        with mock.patch.object(sf.urllib.request.OpenerDirector, "open") as opened:
            with self.assertRaises(ValueError):
                sf._post("http://192.0.2.1:8465/x", {}, 1.0)
        opened.assert_not_called()


class MainTests(unittest.TestCase):
    def run_main(self, launcher: FakeLauncher, *extra: str) -> Tuple[int, str]:
        out = io.StringIO()
        with mock.patch.dict("os.environ", {"APP_LAUNCHER_SESSION_ID": SID}), redirect_stdout(out):
            code = sf.main(["pic.png", "--base-url", launcher.url, *extra])
        return code, out.getvalue()

    def test_prints_exactly_one_line_and_returns_its_exit_code(self):
        with FakeLauncher(200, accepted("zz")) as launcher:
            code, out = self.run_main(launcher)
        self.assertEqual((code, out), (0, "SENT=zz\n"))
        with FakeLauncher(415, refusal("type_not_allowed", "no")) as launcher:
            code, out = self.run_main(launcher)
        self.assertEqual((code, out), (1, "REFUSED=type_not_allowed: no\n"))


class SchemeProbeTests(unittest.TestCase):
    def test_a_plain_http_port_probes_as_http(self):
        with FakeLauncher() as launcher:
            self.assertEqual(sf.probe_scheme("127.0.0.1", launcher.server.server_port), "http")

    def test_a_listener_that_drops_plaintext_probes_as_https(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        def drop() -> None:
            conn, _ = listener.accept()
            conn.recv(64)
            conn.close()

        threading.Thread(target=drop, daemon=True).start()
        try:
            self.assertEqual(sf.probe_scheme("127.0.0.1", listener.getsockname()[1]), "https")
        finally:
            listener.close()


class BaseUrlTests(unittest.TestCase):
    def test_config_file_named_by_the_env_sets_the_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"webapp": {"port": 9123}}), encoding="utf-8")
            self.assertEqual(sf.launcher_base_url({sf.CONFIG_ENV: str(config)}), "http://127.0.0.1:9123")

    def test_unusable_config_falls_back_to_the_default_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"webapp": {"port": "nope"}}), encoding="utf-8")
            default = sf.launcher_base_url({sf.CONFIG_ENV: str(config)})
            self.assertEqual(default, sf.launcher_base_url({sf.CONFIG_ENV: str(Path(tmp) / "missing.json")}))
            self.assertTrue(default.startswith("http://127.0.0.1:"))


class ResolvedLauncherTests(unittest.TestCase):
    """The launcher config is found through `fleet_paths`, never a hard-coded sibling folder."""

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        self.fleet_home = self.tmp / "fleet-home"
        self.fleet_home.mkdir()
        # FLEET_HOME replaces ~/.fleet, so a run on a configured machine never reads the real answer.
        patcher = mock.patch.dict("os.environ", {"FLEET_HOME": str(self.fleet_home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in (sf.CONFIG_ENV, "FLEET_ROOT", "FLEET_CONFIG_HOME"):
            os.environ.pop(name, None)  # patch.dict puts them back on stop

    def _launcher_config(self, root: Path, port: int) -> None:
        config = root / sf.LAUNCHER_REPO / "config"
        config.mkdir(parents=True)
        (config / "config.json").write_text(json.dumps({"webapp": {"port": port}}), encoding="utf-8")

    def test_fleet_root_env_locates_the_launcher_config(self):
        root = self.tmp / "repos"
        self._launcher_config(root, 9456)
        with mock.patch.dict("os.environ", {"FLEET_ROOT": str(root)}):
            self.assertEqual(sf.launcher_base_url(), "http://127.0.0.1:9456")

    def test_fleet_toml_locates_the_launcher_config(self):
        root = self.tmp / "repos"
        self._launcher_config(root, 9457)
        toml = ['version = 1', f'fleet_root = "{root.as_posix()}"']
        (self.fleet_home / "fleet.toml").write_text("\n".join(toml) + "\n", encoding="utf-8")
        self.assertEqual(sf.launcher_base_url(), "http://127.0.0.1:9457")

    def test_the_config_env_still_wins_over_the_resolved_launcher(self):
        root = self.tmp / "repos"
        self._launcher_config(root, 9456)
        override = self.tmp / "override.json"
        override.write_text(json.dumps({"webapp": {"port": 9500}}), encoding="utf-8")
        with mock.patch.dict("os.environ", {"FLEET_ROOT": str(root)}):
            self.assertEqual(sf.launcher_base_url({sf.CONFIG_ENV: str(override)}), "http://127.0.0.1:9500")

    def test_unusable_fleet_root_falls_back_to_the_default_port(self):
        with mock.patch.dict("os.environ", {"FLEET_ROOT": str(self.tmp / "no-such-folder")}):
            self.assertIsNone(sf._launcher_config())
            self.assertEqual(sf.launcher_base_url(), f"http://127.0.0.1:{sf.DEFAULT_WEBAPP_PORT}")

    def test_a_fleet_root_without_the_launcher_falls_back_to_the_default_port(self):
        root = self.tmp / "repos"
        root.mkdir()
        with mock.patch.dict("os.environ", {"FLEET_ROOT": str(root)}):
            self.assertIsNone(sf._launcher_config())
            self.assertEqual(sf.launcher_base_url(), f"http://127.0.0.1:{sf.DEFAULT_WEBAPP_PORT}")


if __name__ == "__main__":
    unittest.main()

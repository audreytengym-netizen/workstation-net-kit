#!/usr/bin/env python3
"""Behavior tests for bin/wnk-ui.py loopback dashboard and secret redaction."""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


UI = load_mod("wnk_ui", "bin/wnk-ui.py")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class TestWnkUI(unittest.TestCase):
    def _start_server(self, cfg_path: str, state_dir: str) -> tuple[ThreadingHTTPServer, str, threading.Thread]:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), UI.make_handler(cfg_path, state_dir))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, f"http://127.0.0.1:{port}", t

    def test_static_assets_security_headers_and_traversal_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv, base, t = self._start_server(str(Path(td) / "missing.json"), str(Path(td) / "state"))
            try:
                for path, ctype in (("/", "text/html"), ("/style.css", "text/css"), ("/app.js", "application/javascript")):
                    with OPENER.open(base + path, timeout=5) as r:
                        self.assertEqual(r.status, 200)
                        self.assertIn(ctype, r.headers.get("Content-Type", ""))
                        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
                        self.assertEqual(r.headers.get("X-Content-Type-Options"), "nosniff")
                        self.assertIn("default-src 'self'", r.headers.get("Content-Security-Policy", ""))
                        body = r.read().decode("utf-8")
                        self.assertTrue(len(body) > 100)
                        if path == "/":
                            self.assertIn('id="drawer-matrix"', body)
                            self.assertIn('id="drawer-preview"', body)
                        elif path == "/app.js":
                            self.assertIn("visibilitychange", body)
                            self.assertIn("VISIBLE_POLL_MS = 30000", body)
                            self.assertIn("HIDDEN_POLL_MS = 120000", body)

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    OPENER.open(base + "/../bin/wnk-ui.py", timeout=5)
                self.assertEqual(ctx.exception.code, 404)
                ctx.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_api_status_and_preview_redact_secrets_and_fuse_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))
            cfg["proxy"]["controller_secret"] = "SUPER_SECRET_NEVER_EXPOSE_999"
            cfg["proxy"]["config_path"] = str(Path(td) / "nonexistent-mihomo.yaml")
            cfg_p = Path(td) / "machine.json"
            cfg_p.write_text(json.dumps(cfg), encoding="utf-8")

            st_d = Path(td) / "state"
            st_d.mkdir()
            (st_d / "fuse.json").write_text(json.dumps({
                "token": "SECRET_FUSE_TOKEN_777",
                "status": "armed",
                "deadline": time.time() + 45,
                "fuse_secs": 60,
            }), encoding="utf-8")

            srv, base, t = self._start_server(str(cfg_p), str(st_d))
            try:
                with OPENER.open(base + "/api/status?live=0", timeout=15) as r:
                    raw = r.read().decode("utf-8")
                    self.assertNotIn("SUPER_SECRET_NEVER_EXPOSE_999", raw)
                    self.assertNotIn("SECRET_FUSE_TOKEN_777", raw)
                    data = json.loads(raw)
                    self.assertTrue(data["configured"])
                    self.assertEqual(data["machine_config"]["proxy"]["controller_secret"], "***REDACTED***")
                    self.assertEqual(data["fuse"]["status"], "armed")
                    self.assertGreater(data["fuse"]["remaining_sec"], 0)

                for target in ("mihomo", "proxybridge", "antify", "shell-env", "chrome-policy"):
                    with OPENER.open(f"{base}/api/preview?target={target}", timeout=5) as r:
                        raw_p = r.read().decode("utf-8")
                        self.assertNotIn("SUPER_SECRET_NEVER_EXPOSE_999", raw_p)
                        obj = json.loads(raw_p)
                        self.assertTrue(obj["ok"])
                        self.assertTrue(len(obj["content"]) > 20)

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    OPENER.open(base + "/api/preview?target=unknown", timeout=5)
                self.assertEqual(ctx.exception.code, 400)
                ctx.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_api_status_handles_unconfigured_host_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            srv, base, t = self._start_server(str(Path(td) / "nope.json"), str(Path(td) / "state"))
            try:
                with OPENER.open(base + "/api/status", timeout=5) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    self.assertFalse(data["configured"])
                    self.assertEqual(data["fuse"]["status"], "idle")
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

    def test_single_instance_lock_reuses_live_server_without_spawning_duplicate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock_dir = Path(td) / "lock"
            srv, base, t = self._start_server(str(Path(td) / "missing.json"), str(Path(td) / "state"))
            port = srv.server_address[1]
            lock1 = UI.SingleInstanceLock(lock_dir)
            try:
                ok1, existing1 = lock1.acquire()
                self.assertTrue(ok1)
                self.assertIsNone(existing1)
                lock1.write_metadata(port, base + "/")

                # Second lock attempt in the same lock_dir MUST detect active instance
                lock2 = UI.SingleInstanceLock(lock_dir)
                ok2, existing2 = lock2.acquire()
                self.assertFalse(ok2)
                assert existing2 is not None
                self.assertEqual(existing2["url"], base + "/")
                self.assertTrue(existing2["alive"])

                # CLI main() MUST exit 0 cleanly by reusing existing single instance
                rc = UI.main(["--port", "0", "--lock-dir", str(lock_dir), "--config", str(Path(td) / "missing.json")])
                self.assertEqual(rc, 0)
            finally:
                lock1.release()
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)

            # After release, acquiring again succeeds cleanly
            lock3 = UI.SingleInstanceLock(lock_dir)
            try:
                ok3, _ = lock3.acquire()
                self.assertTrue(ok3)
            finally:
                lock3.release()


if __name__ == "__main__":
    unittest.main()

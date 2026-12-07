#!/usr/bin/env python3
"""Unit tests for first-run environment doctor, official installer, and local setup UI endpoints."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wnk_env = _load("test_wnk_env", "bin/wnk-env.py")
wnk_ui = _load("test_wnk_ui", "bin/wnk-ui.py")


class EnvDoctorAndInstallerTest(unittest.TestCase):
    def test_install_plans_all_os_and_reject_unknown(self):
        for os_name in ("darwin", "windows", "linux"):
            for comp in ("init", "tailscale", "mihomo", "antify", "proxybridge"):
                plan = wnk_env.get_install_plan(comp, os_name=os_name)
                self.assertEqual(plan["component"], comp)
                self.assertIn("cmd_display", plan)
                self.assertIsInstance(plan["auto_supported"], bool)
        with self.assertRaises(ValueError):
            wnk_env.get_install_plan("curl-evil-sh", os_name="linux")

    def test_dry_run_install_never_executes(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "machine.json"
            res = wnk_env.run_install("tailscale", dry_run=True, config_path=cfg)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            self.assertFalse(cfg.exists())

    def test_doctor_and_local_vps_writer_0600_no_secret_echo(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "machine.json"
            doc_before = wnk_env.run_doctor(cfg)
            self.assertEqual(doc_before["schema_version"], 1)
            by_id = {it["id"]: it for it in doc_before["items"]}
            self.assertEqual(by_id["machine_config"]["status"], "missing")
            self.assertEqual(by_id["vps_nodes"]["status"], "missing")

            # Initialize machine.json via run_install("init")
            init_res = wnk_env.run_install("init", dry_run=False, config_path=cfg)
            self.assertTrue(init_res["ok"])
            self.assertTrue(cfg.is_file())

            # Save local VPS nodes (primary + optional secondary) and verify 0600 + zero credential leak
            secret_a = "unit-test-secret-alpha-999"
            secret_b = "unit-test-secret-beta-888"
            saved = wnk_env.save_local_vps_nodes(
                {
                    "protocol": "hysteria2",
                    "server": "edge-a.example.test",
                    "port": 443,
                    "credential": secret_a,
                    "sni": "edge-a.example.test",
                    "secondary_server": "edge-b.example.test",
                    "secondary_port": 8443,
                    "secondary_credential": secret_b,
                    "expected_country": "US",
                },
                config_path=cfg,
            )
            self.assertTrue(saved["ok"])
            self.assertEqual(saved["node_count"], 2)
            self.assertNotIn(secret_a, json.dumps(saved))
            self.assertNotIn(secret_b, json.dumps(saved))

            nodes_path = Path(saved["nodes_file"])
            rendered_path = Path(saved["rendered_mihomo"])
            self.assertTrue(nodes_path.is_file())
            self.assertTrue(rendered_path.is_file())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(nodes_path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(cfg.stat().st_mode), 0o600)

            doc_after = wnk_env.run_doctor(cfg)
            doc_json = json.dumps(doc_after)
            self.assertNotIn(secret_a, doc_json)
            self.assertNotIn(secret_b, doc_json)
            self.assertNotIn("edge-a.example.test", doc_json)
            by_id_after = {it["id"]: it for it in doc_after["items"]}
            self.assertEqual(by_id_after["machine_config"]["status"], "ready")
            self.assertEqual(by_id_after["vps_nodes"]["status"], "ready")


class SetupUIEndpointsTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.td.name) / "machine.json"
        self.state_dir = Path(self.td.name) / "state"
        handler = wnk_ui.make_handler(str(self.cfg_path), str(self.state_dir))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.td.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_doctor_csrf_and_setup_endpoints(self):
        st, doc = self._req("/api/doctor")
        self.assertEqual(st, 200)
        self.assertIn("summary", doc)
        self.assertIn("items", doc)

        # POST without CSRF token must be rejected (403)
        st_no_tok, _ = self._req("/api/setup/install", method="POST", body={"component": "tailscale", "dry_run": True})
        self.assertEqual(st_no_tok, 403)

        # Fetch per-process CSRF token
        st_sess, sess = self._req("/api/session")
        self.assertEqual(st_sess, 200)
        tok = sess["csrf_token"]
        self.assertTrue(len(tok) >= 16)

        # POST with hostile Origin must still be rejected (403)
        st_bad_org, _ = self._req(
            "/api/setup/install",
            method="POST",
            body={"component": "tailscale", "dry_run": True},
            headers={"X-WNK-Token": tok, "Origin": "https://evil.example"},
        )
        self.assertEqual(st_bad_org, 403)

        # Valid dry-run install succeeds (200)
        st_ok, res_ok = self._req(
            "/api/setup/install",
            method="POST",
            body={"component": "tailscale", "dry_run": True},
            headers={"X-WNK-Token": tok, "Origin": self.base},
        )
        self.assertEqual(st_ok, 200)
        self.assertTrue(res_ok["ok"])
        self.assertTrue(res_ok["dry_run"])

        # Valid local VPS save writes files and does not echo secret
        secret = "ui-test-vless-uuid-0001"
        st_vps, res_vps = self._req(
            "/api/setup/vps",
            method="POST",
            body={
                "protocol": "vless",
                "server": "node1.example.test",
                "port": 443,
                "credential": secret,
                "sni": "node1.example.test",
                "expected_country": "JP",
            },
            headers={"X-WNK-Token": tok, "Origin": self.base},
        )
        self.assertEqual(st_vps, 200)
        self.assertTrue(res_vps["ok"])
        self.assertNotIn(secret, json.dumps(res_vps))
        self.assertTrue((Path(self.td.name) / "vps-nodes.yaml").is_file())
        self.assertTrue((Path(self.td.name) / "rendered" / "mihomo-config.yaml").is_file())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Behavior tests for bin/wnk-safe-apply.py (60s rollback fuse, bypass gate, Chrome policy, Win/Mac/Linux)."""
from __future__ import annotations

import copy
import importlib.util
import io
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


APPLY = load_mod("wnk_safe_apply", "bin/wnk-safe-apply.py")
VERIFY = load_mod("wnk_verify", "bin/wnk-verify.py")


class FakeMacOS:
    def __init__(self, fail_readback: bool = False, fail_restore: bool = False) -> None:
        self.fail_readback = fail_readback
        self.fail_restore = fail_restore
        self.bypass: list[str] = ["localhost"]
        self.web_on = False
        self.sec_on = False
        self.host = ""
        self.port = "0"
        self.defaults: dict[tuple[str, str], str] = {}

    def __call__(self, argv: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
        if argv[:2] == ["networksetup", "-listallnetworkservices"]:
            return 0, "An asterisk (*) denotes...\nWi-Fi\nEthernet\n", ""
        if argv[:3] == ["route", "-n", "get"]:
            return 0, "   interface: en0\n", ""
        if argv[:2] == ["networksetup", "-listnetworkserviceorder"]:
            return 0, "(1) Ethernet\n(Hardware Port: Ethernet, Device: en0)\n", ""
        if argv[:2] == ["networksetup", "-getwebproxy"]:
            return 0, f"Enabled: {'Yes' if self.web_on else 'No'}\nServer: {self.host}\nPort: {self.port}\n", ""
        if argv[:2] == ["networksetup", "-getsecurewebproxy"]:
            return 0, f"Enabled: {'Yes' if self.sec_on else 'No'}\nServer: {self.host}\nPort: {self.port}\n", ""
        if argv[:2] == ["networksetup", "-getproxybypassdomains"]:
            if self.fail_readback:
                return 0, "localhost\n", ""
            return 0, "\n".join(self.bypass) + "\n", ""
        if argv[:2] == ["networksetup", "-setproxybypassdomains"]:
            if self.fail_restore and argv[3:] == ["localhost"]:
                return 1, "", "simulated restore failure"
            self.bypass = [] if argv[3:] == ["Empty"] else list(argv[3:])
            return 0, "", ""
        if argv[:2] in (["networksetup", "-setwebproxy"], ["networksetup", "-setsecurewebproxy"]):
            self.host, self.port = argv[3], argv[4]
            return 0, "", ""
        if argv[:2] == ["networksetup", "-setwebproxystate"]:
            self.web_on = argv[3] == "on"
            return 0, "", ""
        if argv[:2] == ["networksetup", "-setsecurewebproxystate"]:
            self.sec_on = argv[3] == "on"
            return 0, "", ""
        if argv[:2] == ["defaults", "read"]:
            k = (argv[2], argv[3])
            return (0, self.defaults[k], "") if k in self.defaults else (1, "", "does not exist")
        if argv[:2] == ["defaults", "write"]:
            self.defaults[(argv[2], argv[3])] = argv[5]
            return 0, "", ""
        if argv[:2] == ["defaults", "delete"]:
            self.defaults.pop((argv[2], argv[3]), None)
            return 0, "", ""
        return 0, "", ""


class FakeWindows:
    def __init__(self, fail_readback: bool = False) -> None:
        self.fail_readback = fail_readback
        self.reg: dict[tuple[str, str], tuple[str, str]] = {
            (r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings", "ProxyEnable"): ("REG_DWORD", "0x0"),
        }

    def __call__(self, argv: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
        if argv[:2] == ["reg", "query"]:
            key = argv[2]
            if "/v" in argv:
                val = argv[argv.index("/v") + 1]
                if self.fail_readback and val == "ProxyOverride":
                    return 0, "    ProxyOverride    REG_SZ    <local>", ""
                if (key, val) not in self.reg:
                    return 1, "", "ERROR: not found"
                t, d = self.reg[(key, val)]
                return 0, f"    {val}    {t}    {d}", ""
            lines = [f"    {v}    {t}    {d}" for (k, v), (t, d) in self.reg.items() if k == key]
            return (0, "\n".join(lines), "") if lines else (1, "", "not found")
        if argv[:2] == ["reg", "add"]:
            key = argv[2]
            val = argv[argv.index("/v") + 1]
            t = argv[argv.index("/t") + 1]
            d = argv[argv.index("/d") + 1]
            if t == "REG_DWORD" and not d.startswith("0x"):
                d = hex(int(d))
            self.reg[(key, val)] = (t, d)
            return 0, "", ""
        if argv[:2] == ["reg", "delete"]:
            key = argv[2]
            val = argv[argv.index("/v") + 1]
            self.reg.pop((key, val), None)
            return 0, "", ""
        return 0, "", ""


class TestSafeApply(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))
        self._old_skip = os.environ.get("WNK_SKIP_PORT_CHECK")
        self._old_conn = os.environ.get("WNK_CONN_ID")
        os.environ["WNK_SKIP_PORT_CHECK"] = "1"

    def tearDown(self) -> None:
        if self._old_skip is None:
            os.environ.pop("WNK_SKIP_PORT_CHECK", None)
        else:
            os.environ["WNK_SKIP_PORT_CHECK"] = self._old_skip
        if self._old_conn is None:
            os.environ.pop("WNK_CONN_ID", None)
        else:
            os.environ["WNK_CONN_ID"] = self._old_conn

    def test_missing_remote_desktop_domain_trips_safety_gate_and_accepts_no_leading_dot(self) -> None:
        bad = copy.deepcopy(self.cfg)
        bad["remote_desktop_bypass"]["domains"] = [".oray.com"]
        with self.assertRaises(RuntimeError):
            APPLY.required_remote_domains(bad)

        ok_cfg = copy.deepcopy(self.cfg)
        ok_cfg["remote_desktop_bypass"]["domains"] = ["oray.com", "oray.net", "awesun.com", "sunlogin.net"]
        self.assertEqual(len(APPLY.required_remote_domains(ok_cfg)), 4)

    def test_wininet_cidr_wildcards_do_not_widen_subnets(self) -> None:
        self.assertEqual(APPLY.cidr_to_wininet_wildcards("192.168.50.0/24"), ("192.168.50.*",))
        self.assertEqual(APPLY.cidr_to_wininet_wildcards("172.16.0.0/12"), tuple(f"172.{i}.*" for i in range(16, 32)))
        cgnat = APPLY.cidr_to_wininet_wildcards("100.64.0.0/10")
        self.assertEqual(len(cgnat), 64)
        self.assertEqual(cgnat[0], "100.64.*")
        self.assertEqual(cgnat[-1], "100.127.*")
        self.assertEqual(APPLY.cidr_to_wininet_wildcards("192.168.50.0/30"), (
            "192.168.50.0", "192.168.50.1", "192.168.50.2", "192.168.50.3"
        ))

    def test_chrome_policy_uses_real_keys_and_filters_peers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            peers = Path(td) / "peers.conf"
            peers.write_text(
                "workstation-linux 192.168.50.10 alice ts=100.64.0.10\n"
                "evil-public 203.0.113.10 bob ts=198.51.100.20\n"
                "0x7f000001 192.168.50.11 alice\n",
                encoding="utf-8",
            )
            pol = APPLY.build_chrome_hygiene_policy(self.cfg, peers_file=str(peers))
            self.assertIn("WebRtcIPHandling", pol)
            self.assertNotIn("WebRtcIPHandlingPolicy", pol)
            self.assertEqual(pol["DnsOverHttpsMode"], "off")
            urls = [r["url"] for r in pol["WebRtcIPHandlingUrl"]]
            self.assertIn("http://192.168.50.10:*", urls)
            self.assertIn("http://100.64.0.10:*", urls)
            self.assertNotIn("http://203.0.113.10:*", urls)
            self.assertNotIn("http://198.51.100.20:*", urls)
            self.assertNotIn("http://0x7f000001:*", urls)
            audit = VERIFY.audit_chrome_policy_dict(pol)
            self.assertFalse(audit["invalid_deprecated_key"])
            self.assertTrue(audit["public_webrtc_locked"])
            self.assertTrue(audit["doh_off"])

    def test_refuses_apply_when_real_proxy_port_not_listening(self) -> None:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
        sock.close()

        cfg = copy.deepcopy(self.cfg)
        cfg["proxy"]["mixed_port"] = dead_port
        os.environ.pop("WNK_SKIP_PORT_CHECK", None)
        fake = FakeMacOS()
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "machine.json"
            st_d = Path(td) / "state"
            cfg_p.write_text(json.dumps(cfg), encoding="utf-8")
            os.environ["WNK_CONN_ID"] = "ssh:s1"
            rc = APPLY.main(
                ["apply", "--config", str(cfg_p), "--state-dir", str(st_d), "--fuse", "30"],
                runner=fake, plat="darwin", spawn_watcher=lambda _sd, _t, _dl: os.getpid(),
            )
            self.assertEqual(rc, 1)
            self.assertFalse(fake.web_on)

    def test_windows_apply_confirm_and_rollback_lifecycle(self) -> None:
        fake = FakeWindows()
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "machine.json"
            st_d = Path(td) / "state"
            cfg_p.write_text(json.dumps(self.cfg), encoding="utf-8")
            os.environ["WNK_CONN_ID"] = "ssh:win-1"
            rc = APPLY.main(
                ["apply", "--config", str(cfg_p), "--state-dir", str(st_d), "--fuse", "30"],
                runner=fake, plat="win32", spawn_watcher=lambda _sd, _t, _dl: os.getpid(),
            )
            self.assertEqual(rc, 0)
            inet = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            self.assertEqual(fake.reg[(inet, "ProxyEnable")][1], "0x1")
            self.assertEqual(fake.reg[(inet, "ProxyServer")][1], "127.0.0.1:7897")
            self.assertIn("*.oray.com", fake.reg[(inet, "ProxyOverride")][1])

            rc_rb = APPLY.main(["rollback", "--state-dir", str(st_d)], runner=fake, plat="win32")
            self.assertEqual(rc_rb, 0)
            self.assertEqual(fake.reg[(inet, "ProxyEnable")][1], "0x0")
            self.assertNotIn((inet, "ProxyServer"), fake.reg)

    def test_linux_apply_returns_noop_without_arming_fuse(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "machine.json"
            st_d = Path(td) / "state"
            cfg_p.write_text(json.dumps(self.cfg), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = APPLY.main(["apply", "--config", str(cfg_p), "--state-dir", str(st_d)], plat="linux")
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["status"], "noop")
            self.assertFalse((st_d / "fuse.json").exists())

    def test_apply_rejects_same_session_confirm_and_accepts_fresh_session(self) -> None:
        fake = FakeMacOS()
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "machine.json"
            st_d = Path(td) / "state"
            cfg_p.write_text(json.dumps(self.cfg), encoding="utf-8")

            os.environ["WNK_CONN_ID"] = "ssh:session-1"
            rc = APPLY.main(
                ["apply", "--config", str(cfg_p), "--state-dir", str(st_d), "--fuse", "30"],
                runner=fake, plat="darwin", spawn_watcher=lambda _sd, _t, _dl: os.getpid(),
            )
            self.assertEqual(rc, 0)
            self.assertTrue(fake.web_on)
            self.assertEqual(fake.defaults[("com.google.Chrome", "WebRtcIPHandling")], "disable_non_proxied_udp")

            rc_dup = APPLY.main(
                ["apply", "--config", str(cfg_p), "--state-dir", str(st_d), "--fuse", "30"],
                runner=fake, plat="darwin", spawn_watcher=lambda _sd, _t, _dl: os.getpid(),
            )
            self.assertEqual(rc_dup, 2)

            tok = json.loads((st_d / "fuse.json").read_text(encoding="utf-8"))["token"]
            rc_same = APPLY.main(["confirm", "--token", tok, "--state-dir", str(st_d)], runner=fake, plat="darwin")
            self.assertEqual(rc_same, 2)

            os.environ["WNK_CONN_ID"] = "ssh:session-2"
            rc_bad_tok = APPLY.main(["confirm", "--token", "wrong", "--state-dir", str(st_d)], runner=fake, plat="darwin")
            self.assertEqual(rc_bad_tok, 2)

            rc_ok = APPLY.main(["confirm", "--token", tok, "--state-dir", str(st_d)], runner=fake, plat="darwin")
            self.assertEqual(rc_ok, 0)
            self.assertEqual(json.loads((st_d / "fuse.json").read_text(encoding="utf-8"))["status"], "confirmed")

    def test_bypass_readback_failure_aborts_before_enabling_proxy(self) -> None:
        fake = FakeMacOS(fail_readback=True)
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "machine.json"
            st_d = Path(td) / "state"
            cfg_p.write_text(json.dumps(self.cfg), encoding="utf-8")
            os.environ["WNK_CONN_ID"] = "ssh:s1"
            rc = APPLY.main(
                ["apply", "--config", str(cfg_p), "--state-dir", str(st_d), "--fuse", "30"],
                runner=fake, plat="darwin", spawn_watcher=lambda _sd, _t, _dl: os.getpid(),
            )
            self.assertEqual(rc, 1)
            self.assertFalse(fake.web_on)
            self.assertEqual(json.loads((st_d / "fuse.json").read_text(encoding="utf-8"))["status"], "rolled_back")

    def test_rollback_failed_is_recorded_honestly_and_recovers(self) -> None:
        fake = FakeMacOS(fail_restore=True)
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "machine.json"
            st_d = Path(td) / "state"
            cfg_p.write_text(json.dumps(self.cfg), encoding="utf-8")
            os.environ["WNK_CONN_ID"] = "ssh:s1"
            rc = APPLY.main(
                ["apply", "--config", str(cfg_p), "--state-dir", str(st_d), "--fuse", "30"],
                runner=fake, plat="darwin", spawn_watcher=lambda _sd, _t, _dl: os.getpid(),
            )
            self.assertEqual(rc, 0)
            rc_rb = APPLY.main(["rollback", "--state-dir", str(st_d)], runner=fake, plat="darwin")
            self.assertEqual(rc_rb, 1)
            self.assertEqual(json.loads((st_d / "fuse.json").read_text(encoding="utf-8"))["status"], "rollback_failed")
            self.assertTrue((st_d / "fuse-error.json").is_file())

            fake.fail_restore = False
            rc_rec = APPLY.main(["recover-if-expired", "--state-dir", str(st_d)], runner=fake, plat="darwin")
            self.assertEqual(rc_rec, 0)
            self.assertEqual(json.loads((st_d / "fuse.json").read_text(encoding="utf-8"))["status"], "rolled_back")
            self.assertFalse(fake.web_on)

    def test_real_detached_watcher_rolls_back_on_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st_d = Path(td) / "state"
            st_d.mkdir()
            (st_d / "snapshot.json").write_text(json.dumps({"created_at": time.time(), "items": []}), encoding="utf-8")
            tok = "testtok01"
            deadline = time.time() + 0.35
            (st_d / "fuse.json").write_text(
                json.dumps({"token": tok, "status": "armed", "deadline": deadline}), encoding="utf-8"
            )
            pid = APPLY.spawn_watcher_and_wait_ready(str(st_d), tok, deadline)
            self.assertGreater(pid, 0)
            st = {}
            for _ in range(40):
                st = json.loads((st_d / "fuse.json").read_text(encoding="utf-8"))
                if st.get("status") == "rolled_back":
                    break
                time.sleep(0.05)
            self.assertEqual(st.get("status"), "rolled_back")
            self.assertEqual(st.get("reason"), "fuse_expired")


if __name__ == "__main__":
    unittest.main()

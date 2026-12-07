#!/usr/bin/env python3
"""Behavior tests for bin/wnk-verify.py and bin/wnk-app-guard.py."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


VERIFY = load_mod("wnk_verify", "bin/wnk-verify.py")
GUARD = load_mod("wnk_app_guard", "bin/wnk-app-guard.py")


class TestVerifyAndGuard(unittest.TestCase):
    def test_loopback_controller_rejects_ssrf_userinfo_and_bare_ipv6(self) -> None:
        self.assertTrue(VERIFY.is_loopback_ctrl("127.0.0.1:9090"))
        self.assertTrue(VERIFY.is_loopback_ctrl("localhost:9091"))
        self.assertTrue(VERIFY.is_loopback_ctrl("[::1]:9090"))
        self.assertFalse(VERIFY.is_loopback_ctrl("127.0.0.1:9090@evil.com"))
        self.assertFalse(VERIFY.is_loopback_ctrl("127.0.0.1:9090/extra"))
        self.assertFalse(VERIFY.is_loopback_ctrl("::1:9090"))
        self.assertFalse(VERIFY.is_loopback_ctrl("0.0.0.0:9090"))
        self.assertFalse(VERIFY.is_loopback_ctrl("127.0.0.1:99999"))

    def test_detects_google_stun_shadowing_tun_secret_hash_and_exact_remote_bypass(self) -> None:
        bad_yaml = """\
mixed-port: 7897
ipv6: true
external-controller: 0.0.0.0:9090
secret: "my#hash#secret"
tun:
  enable: true
dns:
  nameserver:
    - 223.5.5.5
rules:
  - DOMAIN-SUFFIX,notoray.com,DIRECT
  - DOMAIN-SUFFIX,google.com,AI-EGRESS
  - DOMAIN-SUFFIX,stun.l.google.com,REJECT
  - GEOIP, CN, DIRECT
  - MATCH,MEDIA
"""
        parsed = VERIFY.parse_mihomo_config(bad_yaml, [".oray.com"], "AI-EGRESS")
        self.assertEqual(parsed["secret"], "my#hash#secret")
        self.assertTrue(parsed["tun_enabled"])
        self.assertFalse(parsed["ipv6_disabled"])
        self.assertTrue(parsed["google_stun_shadowed"])
        self.assertTrue(parsed["dns_local_plain"])
        self.assertFalse(parsed["geoip_cn_no_resolve"])
        self.assertIn("googleapis.com", parsed["missing_google_pinned"])
        # notoray.com must NOT satisfy .oray.com!
        self.assertIn("oray.com", parsed["missing_remote_bypass"])
        self.assertFalse(VERIFY.is_loopback_ctrl(parsed["controller"]))

    def test_direct_fallback_group_detector(self) -> None:
        proxies = {
            "GLOBAL": {"type": "Selector", "all": ["DIRECT", "AI-EGRESS"]},
            "AI-EGRESS": {"type": "Selector", "all": ["VPS-PRIMARY", "DIRECT"]},
            "MEDIA": {"type": "Fallback", "all": ["vps-secondary-hy2", "VPS-PRIMARY"]},
            "SPECIAL-DIRECT": {"type": "Selector", "all": ["DIRECT"]},
        }
        bad = VERIFY.find_direct_fallback_groups(proxies, exempt_groups={"SPECIAL-DIRECT"})
        self.assertEqual(bad, ["AI-EGRESS"])

    def test_audit_proxy_topology_catches_multihop_indirect_direct_and_cycles(self) -> None:
        proxies = {
            "AI-EGRESS": {"type": "Selector", "all": ["HOP-1"]},
            "HOP-1": {"type": "Fallback", "all": ["HOP-2"]},
            "HOP-2": {"type": "URLTest", "all": ["COMPATIBLE"]},
            "PASS-GROUP": {"type": "Selector", "all": ["PassRule"]},
            "CYCLE-A": {"type": "Selector", "all": ["CYCLE-B"]},
            "CYCLE-B": {"type": "Fallback", "all": ["CYCLE-A"]},
            "CLEAN": {"type": "Selector", "all": ["vps-node-1"]},
            "vps-node-1": {"type": "Hysteria2"},
        }
        topo = VERIFY.audit_proxy_topology(proxies)
        self.assertEqual(topo["direct_fallback_groups"], ["AI-EGRESS", "HOP-1", "HOP-2", "PASS-GROUP"])
        self.assertTrue(any("CYCLE-A" in c for c in topo["cycles"]))
        self.assertNotIn("CLEAN", topo["direct_fallback_groups"])

    def test_detects_cidr_or_keyword_before_protected_domains(self) -> None:
        bad_order = """\
mixed-port: 7897
ipv6: false
tun:
  enable: false
rules:
  - AND,((NETWORK,UDP),(DST-PORT,443)),REJECT
  - AND,((NETWORK,UDP),(DST-PORT,3478)),REJECT
  - DOMAIN-SUFFIX,stun.l.google.com,REJECT
  - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve
  - DOMAIN-KEYWORD,leak,MEDIA
  - DOMAIN-SUFFIX,openai.com,AI-EGRESS
  - DOMAIN-SUFFIX,google.com,AI-EGRESS
  - DOMAIN-SUFFIX,googleapis.com,AI-EGRESS
  - DOMAIN-SUFFIX,gstatic.com,AI-EGRESS
  - DOMAIN-SUFFIX,googleusercontent.com,AI-EGRESS
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,MEDIA
"""
        parsed = VERIFY.parse_mihomo_config(bad_order, [], "AI-EGRESS")
        self.assertEqual(len(parsed["cidr_before_protected"]), 2)
        cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))
        rep = {
            "mihomo_config": parsed,
            "mihomo": {"port": 7897, "listening": True, "controller_loopback": True, "controller_ok": True, "pinned_ok": True, "alive_nodes": 1, "direct_fallback_groups": [], "topology_cycles": []},
            "per_app_router": {"kind": "none", "state": "not-configured"},
            "tailscale": {"installed": False},
            "shell_fail_open": [],
            "browser_policies": {},
        }
        codes = {i["code"] for i in VERIFY.evaluate_issues(rep, cfg) if i["blocking"]}
        self.assertIn("cidr-or-keyword-before-protected", codes)

    def test_check_mihomo_live_checks_configs_mode_and_port_ownership(self) -> None:
        cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))

        class FakeResp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        class FakeOpener:
            def open(self, req, timeout=4):
                if req.full_url.endswith("/configs"):
                    return FakeResp(json.dumps({"mode": "direct", "mixed-port": 9999}).encode("utf-8"))
                return FakeResp(json.dumps({
                    "proxies": {
                        "AI-EGRESS": {"type": "Selector", "now": "VPS-PRIMARY", "all": ["VPS-PRIMARY"]},
                        "VPS-PRIMARY": {"type": "Fallback", "all": ["n1"]},
                        "n1": {"type": "Hysteria2", "alive": True},
                    }
                }).encode("utf-8"))

        res = VERIFY.check_mihomo_live(cfg, {"controller": "127.0.0.1:9090", "secret": ""}, opener=FakeOpener(), listen_fn=lambda _h, _p: True)
        self.assertEqual(res["runtime_mode"], "direct")
        self.assertFalse(res["port_owner_ok"])

        rep = {
            "mihomo_config": {"tun_enabled": False, "ipv6_disabled": True, "quic_udp443_reject": True, "stun_udp_reject": True, "google_stun_shadowed": False, "missing_google_pinned": [], "cidr_before_protected": [], "missing_remote_bypass": [], "dns_local_plain": False, "geoip_cn_no_resolve": True},
            "mihomo": res,
            "per_app_router": {"kind": "none", "state": "not-configured"},
            "tailscale": {"installed": False},
            "shell_fail_open": [],
            "browser_policies": {},
        }
        codes = {i["code"] for i in VERIFY.evaluate_issues(rep, cfg) if i["blocking"]}
        self.assertIn("mihomo-mode-not-rule", codes)
        self.assertIn("controller-port-mismatch", codes)

    def test_check_mihomo_live_leaf_node_does_not_count_unselected_sibling(self) -> None:
        cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))
        cfg["proxy"]["pinned_target"] = "dead-leaf"

        class FakeResp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        payload = json.dumps({
            "proxies": {
                "AI-EGRESS": {"type": "Selector", "now": "dead-leaf", "all": ["dead-leaf", "alive-sibling"]},
                "dead-leaf": {"type": "Hysteria2", "alive": False, "history": [{"delay": 0}]},
                "alive-sibling": {"type": "Hysteria2", "alive": True, "history": [{"delay": 55}]},
            }
        }).encode("utf-8")

        class FakeOpener:
            def open(self, _req, timeout=4):
                return FakeResp(payload)

        res = VERIFY.check_mihomo_live(cfg, {"controller": "127.0.0.1:9090", "secret": ""}, opener=FakeOpener(), listen_fn=lambda _h, _p: True)
        self.assertTrue(res["controller_ok"])
        self.assertTrue(res["pinned_ok"])
        self.assertEqual(res["alive_nodes"], 0)

    def test_shell_fail_open_detector_catches_nc_z_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad_rc = Path(td) / ".zshrc"
            bad_rc.write_text(
                "if nc -z 127.0.0.1 7897 >/dev/null 2>&1; then\n"
                "  export HTTP_PROXY=http://127.0.0.1:7897\n"
                "fi\n",
                encoding="utf-8",
            )
            hits = VERIFY.check_shell_fail_open([str(bad_rc)], port=7897)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["line"], 1)

    def test_macos_tailscale_widget_and_symlink_protection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wp = Path(td) / "WidgetStatusData.json"
            wp.write_text(json.dumps({
                "isConnected": True,
                "isUsingExitNode": True,
                "exitNodeID": "node-123",
                "exitNodeLabel": "exit-us",
            }), encoding="utf-8")
            st = VERIFY.read_macos_tailscale_widget_status([str(wp)])
            assert st is not None
            self.assertEqual(st["source"], "widget-json-passive")
            self.assertTrue(st["exit_active"])
            self.assertEqual(st["exit_node"], "exit-us")

        # Symlink /usr/local/bin/tailscale -> /Applications/Tailscale.app/... MUST NOT invoke runner!
        old_mac = VERIFY.MAC
        try:
            VERIFY.MAC = True
            called = []
            st2 = VERIFY.check_tailscale(
                runner=lambda a, timeout=5.0: (called.append(a) or (0, "{}", "")),
                which_fn=lambda _name: "/usr/local/bin/tailscale",
                realpath_fn=lambda _p: "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
                widget_reader=lambda: None,
                kernel_checker=lambda runner=None: None,
            )
            self.assertEqual(called, [])
            self.assertNotEqual(st2["source"], "cli")
        finally:
            VERIFY.MAC = old_mac

    def test_macos_tailscale_kernel_route_dual_stack_and_drift(self) -> None:
        ifconfig_ts = "en0: flags=8863\n\tinet 192.0.2.10 netmask 0xffffff00\nutun4: flags=8051\n\tinet 100.64.0.10 --> 100.64.0.10 netmask 0xffffffff\n"

        # Case 1: IPv4 on en0 + IPv6 "not in table" -> clean exit_active=False
        def runner_clean(argv, timeout=3.0):
            if argv[0] == "/sbin/ifconfig":
                return (0, ifconfig_ts, "")
            if "-inet6" in argv:
                return (1, "", "route: writing to routing socket: not in table")
            return (0, "   route to: 1.1.1.1\n  interface: en0\n", "")

        st_clean = VERIFY.check_macos_tailscale_kernel(runner=runner_clean)
        assert st_clean is not None
        self.assertEqual(st_clean["source"], "kernel-route")
        self.assertTrue(st_clean["status_ok"])
        self.assertFalse(st_clean["exit_active"])

        # Case 2: IPv6 route exits via Tailscale utun4 -> exit_active=True
        def runner_v6_exit(argv, timeout=3.0):
            if argv[0] == "/sbin/ifconfig":
                return (0, ifconfig_ts, "")
            if "-inet6" in argv:
                return (0, "   route to: 2606:4700:4700::1111\n  interface: utun4\n", "")
            return (0, "   route to: 1.1.1.1\n  interface: en0\n", "")

        st_v6 = VERIFY.check_macos_tailscale_kernel(runner=runner_v6_exit)
        assert st_v6 is not None
        self.assertTrue(st_v6["exit_active"])
        self.assertEqual(st_v6["exit_node"], "utun4")

        # Case 3: utun changes mid-check -> status_ok=False
        if_calls = [0]
        def runner_drift(argv, timeout=3.0):
            if argv[0] == "/sbin/ifconfig":
                if_calls[0] += 1
                return (0, ifconfig_ts if if_calls[0] == 1 else ifconfig_ts.replace("utun4", "utun5"), "")
            return (0, "  interface: en0\n", "")

        st_drift = VERIFY.check_macos_tailscale_kernel(runner=runner_drift)
        assert st_drift is not None
        self.assertFalse(st_drift["status_ok"])

    def test_shell_rc_candidates_includes_zdotdir_chain(self) -> None:
        home = "/home/youruser"
        zdot = "/home/youruser/.config/zsh"
        cands = VERIFY.shell_rc_candidates(home=home, env={"ZDOTDIR": zdot})
        self.assertIn(os.path.join(zdot, ".zshenv"), cands)
        self.assertIn(os.path.join(zdot, ".zprofile"), cands)
        self.assertIn(os.path.join(zdot, ".zshrc"), cands)
        self.assertIn(os.path.join(zdot, ".zlogin"), cands)
        self.assertIn(os.path.join(home, ".bashrc"), cands)

    def test_forced_proxy_ignores_wildcard_no_proxy_and_blocks_file_redirect(self) -> None:
        seen = []
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def handle_once():
            conn, _ = srv.accept()
            with conn:
                data = conn.recv(4096).decode("utf-8", errors="replace")
                seen.append(data.splitlines()[0] if data else "")
                conn.sendall(b"HTTP/1.1 302 Found\r\nLocation: file:///etc/passwd\r\nContent-Length: 0\r\n\r\n")

        t = threading.Thread(target=handle_once, daemon=True)
        t.start()
        old_np = os.environ.get("NO_PROXY")
        old_np_l = os.environ.get("no_proxy")
        try:
            os.environ["NO_PROXY"] = "*"
            os.environ["no_proxy"] = "*"
            opener = urllib.request.build_opener(
                VERIFY._ForcedProxyHandler(f"http://127.0.0.1:{port}"),
                VERIFY._HttpOnlyRedirect(),
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(urllib.request.Request("http://example.com/probe"), timeout=3)
            try:
                self.assertEqual(ctx.exception.code, 302)
                reason = str(ctx.exception.reason).lower()
                self.assertTrue("not allowed" in reason or "non-http redirect" in reason, f"unexpected reason: {reason}")
            finally:
                ctx.exception.close()

            # Also verify _HttpOnlyRedirect directly blocks non-HTTP schemes like ftp://
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                VERIFY._HttpOnlyRedirect().redirect_request(
                    urllib.request.Request("http://example.com/probe"),
                    None,
                    302,
                    "Found",
                    {},
                    "ftp://example.com/file",
                )
            self.assertIn("non-HTTP redirect", str(ctx2.exception.reason))
        finally:
            if old_np is None:
                os.environ.pop("NO_PROXY", None)
            else:
                os.environ["NO_PROXY"] = old_np
            if old_np_l is None:
                os.environ.pop("no_proxy", None)
            else:
                os.environ["no_proxy"] = old_np_l
            srv.close()
            t.join(timeout=2)
        self.assertTrue(seen and seen[0].startswith("GET http://example.com/probe"))

    def test_per_app_router_prevents_cross_line_and_cross_process_false_positives(self) -> None:
        old_win, old_mac, old_linux = VERIFY.WIN, VERIFY.MAC, VERIFY.LINUX
        try:
            # macOS Antify disabled while another extension is activated enabled -> MUST be inactive
            VERIFY.WIN, VERIFY.MAC, VERIFY.LINUX = False, True, False
            res_mac = VERIFY.check_per_app_router(
                "antify",
                runner=lambda _a, timeout=5.0: (
                    0,
                    "TEAM1 com.other.Ext (1.0) [activated enabled]\nTEAM2 com.lester.Antify.Ext (1.0) [terminated waiting to uninstall]",
                    "",
                ),
            )
            self.assertEqual(res_mac["state"], "inactive")

            # Linux Chrome --profile-directory + idle ProxyBridge --daemon -> MUST NOT be active
            VERIFY.WIN, VERIFY.MAC, VERIFY.LINUX = False, False, True
            res_linux_idle = VERIFY.check_per_app_router(
                "proxybridge",
                runner=lambda a, timeout=3.0: (
                    (0, "cgroup2fs", "") if a[0] == "stat"
                    else (0, "/usr/bin/chrome --profile-directory=Default\n/usr/local/bin/ProxyBridge --daemon", "")
                ),
            )
            self.assertEqual(res_linux_idle["state"], "standby-or-stopped")

            res_linux_active = VERIFY.check_per_app_router(
                "proxybridge",
                runner=lambda a, timeout=3.0: (
                    (0, "cgroup2fs", "") if a[0] == "stat"
                    else (0, "/usr/local/bin/ProxyBridge --profile /etc/pb/safe.pbprofile", "")
                ),
            )
            self.assertEqual(res_linux_active["state"], "active")

            # Windows ProxyBridgeSvc standby vs ProxyBridge_CLI active
            VERIFY.WIN, VERIFY.MAC, VERIFY.LINUX = True, False, False
            standby = VERIFY.check_per_app_router(
                "proxybridge",
                runner=lambda _a, timeout=5.0: (0, '"ProxyBridgeSvc.exe","1234","Services","0","8,000 K"', ""),
            )
            self.assertEqual(standby["state"], "standby-svc-only")
            active = VERIFY.check_per_app_router(
                "proxybridge",
                runner=lambda _a, timeout=5.0: (0, '"ProxyBridge_CLI.exe","5678","Services","0","12,000 K"', ""),
            )
            self.assertEqual(active["state"], "active")
        finally:
            VERIFY.WIN, VERIFY.MAC, VERIFY.LINUX = old_win, old_mac, old_linux

    def test_evaluate_issues_blocks_missing_config_tun_ipv6_quic_router_and_doh(self) -> None:
        cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))
        rep = {
            "mihomo_config_path": "/tmp/missing.yaml",
            "mihomo_config": {
                "tun_enabled": True,
                "ipv6_disabled": False,
                "quic_udp443_reject": False,
                "stun_udp_reject": False,
                "google_stun_shadowed": False,
                "missing_google_pinned": [],
                "missing_remote_bypass": [],
                "dns_local_plain": False,
                "geoip_cn_no_resolve": True,
            },
            "mihomo": {"port": 7897, "listening": True, "controller_loopback": True, "controller_ok": True, "pinned_ok": True, "alive_nodes": 1, "direct_fallback_groups": []},
            "per_app_router": {"kind": "proxybridge", "state": "standby-svc-only"},
            "tailscale": {"installed": False},
            "shell_fail_open": [],
            "browser_policies": {"invalid_key_dirs": [], "unprotected_dirs": [], "doh_not_off_dirs": ["/etc/opt/chrome/policies/managed"]},
        }
        codes = {i["code"] for i in VERIFY.evaluate_issues(rep, cfg) if i["blocking"]}
        self.assertIn("mihomo-tun-enabled", codes)
        self.assertIn("mihomo-ipv6-enabled", codes)
        self.assertIn("quic-not-blocked", codes)
        self.assertIn("stun-not-blocked", codes)
        self.assertIn("per-app-router-inactive", codes)
        self.assertIn("browser-doh-not-off", codes)

    def test_chrome_policy_audit_rejects_deprecated_key_and_public_exception(self) -> None:
        deprecated = VERIFY.audit_chrome_policy_dict({
            "WebRtcIPHandlingPolicy": "disable_non_proxied_udp",
            "DnsOverHttpsMode": "off",
        })
        self.assertTrue(deprecated["invalid_deprecated_key"])
        self.assertFalse(deprecated["public_webrtc_locked"])

        public_leak = VERIFY.audit_chrome_policy_dict({
            "WebRtcIPHandling": "disable_non_proxied_udp",
            "WebRtcIPHandlingUrl": [{"url": "https://example.com:*", "handling": "default"}],
            "DnsOverHttpsMode": "off",
        })
        self.assertFalse(public_leak["public_webrtc_locked"])

        int_ip_leak = VERIFY.audit_chrome_policy_dict({
            "WebRtcIPHandling": "disable_non_proxied_udp",
            "WebRtcIPHandlingUrl": [{"url": "http://134744072:*", "handling": "default"}],
            "DnsOverHttpsMode": "off",
        })
        self.assertFalse(int_ip_leak["public_webrtc_locked"])

    def test_app_guard_fails_closed_on_unreachable_controller_or_direct_fallback(self) -> None:
        cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))

        class FakeVerifyUnreachableCtrl:
            @staticmethod
            def run_verify(_cfg, offline=True, live=False):
                return {
                    "mihomo": {"listening": True, "port": 7897, "controller_ok": False},
                    "per_app_router": {"kind": "antify", "state": "active"},
                }

        ok, reasons = GUARD.check_preflight(cfg, verify_mod=FakeVerifyUnreachableCtrl)
        self.assertFalse(ok)
        self.assertTrue(any("controller" in r for r in reasons))

        class FakeVerifyDirectLeak:
            @staticmethod
            def run_verify(_cfg, offline=True, live=False):
                return {
                    "mihomo": {"listening": True, "port": 7897, "controller_ok": True, "pinned_ok": True, "alive_nodes": 1, "direct_fallback_groups": ["AI-EGRESS"]},
                    "per_app_router": {"kind": "antify", "state": "active"},
                }

        ok2, reasons2 = GUARD.check_preflight(cfg, verify_mod=FakeVerifyDirectLeak)
        self.assertFalse(ok2)
        self.assertTrue(any("DIRECT" in r for r in reasons2))

        class FakeVerifyGood:
            @staticmethod
            def run_verify(_cfg, offline=True, live=False):
                return {
                    "mihomo": {"listening": True, "port": 7897, "controller_ok": True, "pinned_ok": True, "alive_nodes": 1, "direct_fallback_groups": []},
                    "per_app_router": {"kind": "antify", "state": "active"},
                }

        ok3, reasons3 = GUARD.check_preflight(cfg, verify_mod=FakeVerifyGood)
        self.assertTrue(ok3)
        self.assertEqual(reasons3, [])


if __name__ == "__main__":
    unittest.main()

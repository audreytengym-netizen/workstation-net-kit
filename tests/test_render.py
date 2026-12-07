#!/usr/bin/env python3
"""Behavior tests for bin/wnk-render.py."""
from __future__ import annotations

import copy
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest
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


RENDER = load_mod("wnk_render", "bin/wnk-render.py")
VERIFY = load_mod("wnk_verify", "bin/wnk-verify.py")


class TestRender(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))

    def test_rendered_mihomo_passes_static_hygiene_parser(self) -> None:
        yml = RENDER.render_mihomo_yaml(self.cfg)
        self.assertIn("tun:\n  enable: false", yml)
        self.assertNotIn("global-client-fingerprint", yml)
        self.assertIn("client-fingerprint: chrome", yml)
        self.assertIn("IP-CIDR,8.8.8.8/32,AI-EGRESS,no-resolve", yml)

        parsed = VERIFY.parse_mihomo_config(
            yml,
            remote_domains=self.cfg["remote_desktop_bypass"]["domains"],
            pinned_group=self.cfg["proxy"]["pinned_group"],
        )
        self.assertFalse(parsed["tun_enabled"])
        self.assertTrue(parsed["ipv6_disabled"])
        self.assertTrue(parsed["quic_udp443_reject"])
        self.assertTrue(parsed["stun_udp_reject"])
        self.assertFalse(parsed["google_stun_shadowed"])
        self.assertEqual(parsed["missing_google_pinned"], [])
        self.assertEqual(parsed["cidr_before_protected"], [])
        self.assertEqual(parsed["missing_remote_bypass"], [])
        self.assertFalse(parsed["dns_local_plain"])
        self.assertTrue(parsed["geoip_cn_no_resolve"])
        self.assertTrue(parsed["client_fingerprint_ok"])

        # Four-Stage Strict Rule Ordering: Stage 2 protected domains MUST precede Stage 3 IP-CIDR,
        # and Stage 3 IP-CIDR MUST precede Stage 4 GEOIP/MATCH.
        idx_openai = yml.index("DOMAIN-SUFFIX,openai.com,AI-EGRESS")
        idx_google = yml.index("DOMAIN-SUFFIX,google.com,AI-EGRESS")
        idx_dns_cidr = yml.index("IP-CIDR,8.8.8.8/32,AI-EGRESS,no-resolve")
        idx_geoip = yml.index("GEOIP,CN,DIRECT,no-resolve")
        idx_match = yml.index("MATCH,MEDIA")
        self.assertLess(idx_openai, idx_dns_cidr)
        self.assertLess(idx_google, idx_dns_cidr)
        self.assertLess(idx_dns_cidr, idx_geoip)
        self.assertLess(idx_geoip, idx_match)

    def test_clean_ai_group_and_port_1080_and_secret_escaping(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        cfg["proxy"]["mixed_port"] = 1080
        cfg["proxy"]["socks_port"] = 1080
        cfg["proxy"]["clean_ai_group"] = "CLEAN-AI"
        cfg["proxy"]["clean_ai_nodes"] = ["vps-clean-residential"]
        cfg["proxy"]["controller_secret"] = 'sec"ret\\#val'
        yml = RENDER.render_mihomo_yaml(cfg)
        self.assertIn("mixed-port: 1080", yml)
        self.assertIn("socks-port: 1081", yml)
        self.assertIn("- name: CLEAN-AI", yml)
        self.assertIn("- vps-clean-residential", yml)
        self.assertIn('secret: "sec\\"ret\\\\#val"', yml)

    def test_nodes_file_validation_and_auto_discovery(self) -> None:
        custom_nodes = (
            "proxies:\n"
            "  - name: \"my-primary-a\"\n"
            "    type: hysteria2\n"
            "    server: 203.0.113.10\n"
            "    port: 443\n"
            "    password: \"REPLACE_WITH_PW\"\n"
            "    client-fingerprint: chrome\n"
            "  - name: \"my-secondary-b\"\n"
            "    type: hysteria2\n"
            "    server: 198.51.100.20\n"
            "    port: 443\n"
            "    password: \"REPLACE_WITH_PW2\"\n"
            "    client-fingerprint: chrome\n"
        )
        yml = RENDER.render_mihomo_yaml(self.cfg, nodes_yaml=custom_nodes)
        self.assertIn("- my-primary-a", yml)
        self.assertIn("- my-secondary-b", yml)
        with self.assertRaises(ValueError):
            RENDER.render_mihomo_yaml(self.cfg, nodes_yaml="not-proxies: []")

    def test_proxybridge_profile_encodes_port_string_and_rule_order(self) -> None:
        for target_os, core_hint in (("windows", "mihomo.exe"), ("linux", "verge-mihomo")):
            prof = RENDER.render_proxybridge_profile(self.cfg, target_os=target_os)
            self.assertFalse(prof["LocalhostViaProxy"])
            p0 = prof["ProxyConfigs"][0]
            self.assertIsInstance(p0["Port"], str)
            self.assertEqual(p0["Port"], "7897")
            self.assertEqual(p0["Type"], "HTTP")
            self.assertTrue(p0["SendDomainToProxy"])

            rules = prof["Rules"]
            self.assertEqual(rules[0]["Action"], "DIRECT")
            self.assertIn(core_hint, rules[0]["ProcessName"])
            idx_udp_block = next(i for i, r in enumerate(rules) if r["Action"] == "BLOCK" and r["Protocol"] == "UDP")
            idx_tcp_proxy = next(i for i, r in enumerate(rules) if r["Action"] == "PROXY" and r["Protocol"] == "TCP")
            self.assertLess(idx_udp_block, idx_tcp_proxy)
            self.assertFalse(rules[idx_tcp_proxy]["LocalhostViaProxy"])

    def test_antify_guide_recommends_http_and_kill_switch(self) -> None:
        guide = RENDER.render_antify_guide(self.cfg)
        rec = guide["recommended_settings"]
        self.assertEqual(rec["defaultMode"], "direct")
        self.assertEqual(rec["upstream"]["type"], "HTTP")
        self.assertEqual(rec["upstream"]["failureBehavior"], "block")
        self.assertTrue(rec["per_app_rules"][0]["killSwitch"])

    def test_shell_env_is_unconditional_and_no_proxy_works_with_urllib(self) -> None:
        posix_env = RENDER.render_shell_env(self.cfg, target_os="darwin")
        active_lines = [ln for ln in posix_env.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertTrue(all("nc -z" not in ln for ln in active_lines))
        self.assertIn('export HTTP_PROXY="http://127.0.0.1:7897"', posix_env)
        self.assertIn("unset ALL_PROXY all_proxy", posix_env)

        no_proxy_line = next(ln for ln in active_lines if ln.startswith("export NO_PROXY="))
        no_proxy_val = no_proxy_line.split("=", 1)[1].strip('"')
        # Python urllib.request.proxy_bypass_environment reads key "no" (stripped from no_proxy).
        self.assertTrue(urllib.request.proxy_bypass_environment("node.example.ts.net", {"no": no_proxy_val}))
        self.assertTrue(urllib.request.proxy_bypass_environment("printer.local", {"no": no_proxy_val}))
        self.assertFalse(urllib.request.proxy_bypass_environment("openai.com", {"no": no_proxy_val}))

        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / ".zshenv"
            f.write_text(posix_env, encoding="utf-8")
            self.assertEqual(VERIFY.check_shell_fail_open([str(f)], port=7897), [])

        ps_env = RENDER.render_shell_env(self.cfg, target_os="windows")
        self.assertIn('$env:HTTP_PROXY  = "http://127.0.0.1:7897"', ps_env)
        self.assertIn("Remove-Item Env:ALL_PROXY", ps_env)

    def test_cli_handles_utf8_bom_and_sets_0600_on_mihomo_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "machine.json"
            out_d = Path(td) / "out"
            # Simulate Windows PowerShell 5.1 UTF-8 BOM file
            cfg_p.write_bytes(b"\xef\xbb\xbf" + json.dumps(self.cfg).encode("utf-8"))
            rc = RENDER.main(["--config", str(cfg_p), "--target", "all", "--os", "linux", "--out", str(out_d)])
            self.assertEqual(rc, 0)
            for fn in ("mihomo-config.yaml", "safe-failclosed.pbprofile", "antify-profile.json", "proxy-env.sh"):
                self.assertTrue((out_d / fn).is_file(), f"missing {fn}")
            if os.name != "nt":
                mode = stat.S_IMODE((out_d / "mihomo-config.yaml").stat().st_mode)
                self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()

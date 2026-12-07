#!/usr/bin/env python3
"""Behavior tests for bin/wnk-import.py, render --overlay-file, and bin/wnk-fleet-probe.py."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_mod(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


IMPORT = load_mod("wnk_import", "bin/wnk-import.py")
RENDER = load_mod("wnk_render", "bin/wnk-render.py")
VERIFY = load_mod("wnk_verify", "bin/wnk-verify.py")
FLEET = load_mod("wnk_fleet", "bin/wnk-fleet-probe.py")


class TestImportOverlayAndFleet(unittest.TestCase):
    def test_import_and_render_roundtrip_preserves_custom_sections_and_passes_hygiene(self) -> None:
        sample_live = """\
mixed-port: 7897
socks-port: 1080
allow-lan: true
bind-address: "*"
mode: rule
log-level: warning
ipv6: false
tcp-concurrent: true
unified-delay: true
find-process-mode: strict
external-controller: 127.0.0.1:9095
secret: "LOCAL_TEST_SECRET_123"

lan-allowed-ips:
  - 127.0.0.1/32
  - 10.0.0.0/8

sniffer:
  enable: true
  parse-pure-ip: true

listeners:
  - name: lane-test
    type: http
    listen: 127.0.0.1
    port: 17897
    proxy: PRIMARY-B

dns:
  enable: true
  listen: 127.0.0.1:1053
  ipv6: false
  enhanced-mode: normal
  default-nameserver: [223.5.5.5]
  nameserver:
    - https://1.1.1.1/dns-query#PRIMARY-B

proxies:
  - name: "node-a"
    type: hysteria2
    server: 203.0.113.10
    port: 443
    password: "REPLACE_PASSWORD"
    client-fingerprint: chrome

proxy-groups:
  - name: CUSTOM-AI
    type: select
    proxies: [PRIMARY-B]
  - name: PRIMARY-B
    type: fallback
    proxies: [node-a]
    url: https://www.gstatic.com/generate_204
    interval: 120
  - name: MEDIA
    type: fallback
    proxies: [node-a]

rules:
  - DOMAIN-SUFFIX,oray.com,DIRECT
  - DOMAIN-SUFFIX,oray.net,DIRECT
  - DOMAIN-SUFFIX,awesun.com,DIRECT
  - DOMAIN-SUFFIX,sunlogin.net,DIRECT
  - AND,((NETWORK,UDP),(DST-PORT,443)),REJECT
  - AND,((NETWORK,UDP),(DST-PORT,3478)),REJECT
  - DOMAIN-SUFFIX,stun.l.google.com,REJECT
  - DOMAIN-SUFFIX,openai.com,CUSTOM-AI
  - DOMAIN-SUFFIX,google.com,CUSTOM-AI
  - DOMAIN-SUFFIX,googleapis.com,CUSTOM-AI
  - DOMAIN-SUFFIX,gstatic.com,CUSTOM-AI
  - DOMAIN-SUFFIX,googleusercontent.com,CUSTOM-AI
  - IP-CIDR,8.8.8.8/32,CUSTOM-AI,no-resolve
  - GEOIP,CN,DIRECT,no-resolve
  - MATCH,MEDIA
"""
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "live.yaml"
            src.write_text(sample_live, encoding="utf-8")
            out_dir = Path(td) / "cfg"
            rendered_dir = Path(td) / "rendered"

            info = IMPORT.import_mihomo_config(src, out_dir, machine_name="hub-test", os_name="linux", per_app_router="none")
            self.assertEqual(info["node_count"], 1)
            self.assertEqual(info["group_count"], 3)
            self.assertEqual(info["pinned_group"], "CUSTOM-AI")
            self.assertEqual(info["pinned_target"], "PRIMARY-B")
            self.assertEqual(info["controller"], "127.0.0.1:9095")

            if os.name != "nt":
                for fn in ("vps-nodes.yaml", "local-overlay.json", "machine.json"):
                    self.assertEqual(stat.S_IMODE((out_dir / fn).stat().st_mode), 0o600)

            rc = RENDER.main(["--config", str(out_dir / "machine.json"), "--target", "mihomo", "--out", str(rendered_dir)])
            self.assertEqual(rc, 0)
            rendered_txt = (rendered_dir / "mihomo-config.yaml").read_text(encoding="utf-8")
            self.assertIn("tun:\n  enable: false", rendered_txt)
            self.assertIn("allow-lan: true", rendered_txt)
            self.assertIn("lan-allowed-ips:", rendered_txt)
            self.assertIn("sniffer:", rendered_txt)
            self.assertIn("port: 17897", rendered_txt)
            self.assertIn("external-controller: 127.0.0.1:9095", rendered_txt)

            parsed = VERIFY.parse_mihomo_config(
                rendered_txt,
                remote_domains=[".oray.com", ".oray.net", ".awesun.com", ".sunlogin.net"],
                pinned_group="CUSTOM-AI",
            )
            self.assertFalse(parsed["tun_enabled"])
            self.assertTrue(parsed["ipv6_disabled"])
            self.assertFalse(parsed["google_stun_shadowed"])
            self.assertEqual(parsed["missing_google_pinned"], [])
            self.assertEqual(parsed["cidr_before_protected"], [])
            self.assertEqual(parsed["missing_remote_bypass"], [])

    def test_stage_overlay_injects_rules_in_four_stage_order(self) -> None:
        cfg = json.loads((REPO / "templates/machine.example.json").read_text(encoding="utf-8"))
        overlay = {
            "stage1_rules": ["DOMAIN-SUFFIX,custom-direct.example,DIRECT"],
            "stage2_rules": ["DOMAIN-SUFFIX,custom-ai.example,AI-EGRESS"],
            "stage3_rules": ["IP-CIDR,203.0.113.0/24,AI-EGRESS,no-resolve"],
            "stage4_rules": ["DOMAIN-SUFFIX,domestic-extra.example,DIRECT"],
        }
        yml = RENDER.render_mihomo_yaml(cfg, overlay=overlay)
        i1 = yml.index("DOMAIN-SUFFIX,custom-direct.example,DIRECT")
        i2 = yml.index("DOMAIN-SUFFIX,custom-ai.example,AI-EGRESS")
        i3 = yml.index("IP-CIDR,203.0.113.0/24,AI-EGRESS,no-resolve")
        i4 = yml.index("DOMAIN-SUFFIX,domestic-extra.example,DIRECT")
        im = yml.index("MATCH,MEDIA")
        self.assertTrue(i1 < i2 < i3 < i4 < im)
        parsed = VERIFY.parse_mihomo_config(yml, cfg["remote_desktop_bypass"]["domains"], "AI-EGRESS")
        self.assertEqual(parsed["cidr_before_protected"], [])

    def test_fleet_probe_standalone_fallback_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rep = FLEET.run_fleet_probe(Path(td) / "no-fleet.json", default_config=Path(td) / "no-machine.json")
            self.assertEqual(rep["mode"], "standalone")
            self.assertEqual(rep["summary"]["total"], 1)
            self.assertEqual(rep["summary"]["errors"], 1)
            self.assertFalse(rep["hosts"][0]["reachable"])

        sample_verify = {
            "platform": "darwin",
            "ok": True,
            "mihomo": {
                "port": 7897,
                "listening": True,
                "controller_ok": True,
                "runtime_mode": "rule",
                "pinned_group": "AI-EGRESS",
                "pinned_now": "VPS-PRIMARY",
                "pinned_target": "VPS-PRIMARY",
                "pinned_ok": True,
                "alive_nodes": 3,
                "direct_fallback_groups": [],
                "topology_cycles": [],
            },
            "mihomo_config": {"ipv6_disabled": True, "missing_remote_bypass": []},
            "per_app_router": {"kind": "antify", "state": "active"},
            "tailscale": {"installed": True, "source": "kernel-route", "exit_active": False},
            "issues": [],
        }
        s = FLEET.summarize_verify_report("mac", "Mac", sample_verify, 42, expected_country="US")
        self.assertTrue(s["ok"])
        self.assertTrue(s["fail_closed_groups"])
        self.assertTrue(s["remote_bypass_ok"])
        self.assertTrue(s["ipv6_off"])
        self.assertEqual(s["alive_nodes"], 3)

    @unittest.skipIf(os.name == "nt", "POSIX symlink wrapper test")
    def test_wnk_wrapper_resolves_symlink_target_directory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            link = Path(td) / "wnk"
            os.symlink(REPO / "bin" / "wnk", link)
            res = subprocess.run([str(link), "verify", "--help"], capture_output=True, text=True, timeout=10)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("--gate", res.stdout)

    def test_wnk_cli_dispatcher_forwards_args_and_exit_code(self) -> None:
        cli = REPO / "bin" / ("wnk.cmd" if os.name == "nt" else "wnk-cli.py")
        cmd = ["cmd.exe", "/c", str(cli), "verify", "--help"] if os.name == "nt" else [sys.executable, "-B", str(cli), "verify", "--help"]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--gate", res.stdout)

        bad_cmd = ["cmd.exe", "/c", str(cli), "unknown-subcmd"] if os.name == "nt" else [sys.executable, "-B", str(cli), "unknown-subcmd"]
        res_bad = subprocess.run(bad_cmd, capture_output=True, text=True, timeout=15)
        self.assertEqual(res_bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()

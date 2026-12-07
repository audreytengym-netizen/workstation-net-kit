#!/usr/bin/env python3
"""wnk-app-guard.py — Fail-closed pre-launch guard for stubborn desktop apps.

Before launching an app that ignores system proxy / HTTP_PROXY, verifies:
  1. Local proxy port (127.0.0.1:<mixed_port>) is listening.
  2. Loopback controller (when configured) is reachable, pinned egress group matches target
     with >=1 alive node, and zero non-exempt proxy groups contain DIRECT.
  3. Per-app transparent proxy is active (Antify on macOS / ProxyBridge on Win & Linux).

If ANY check fails, refuses to launch and exits 1 (zero direct-IP leak).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = os.path.join(os.path.expanduser("~"), ".config", "workstation-net-kit", "machine.json")


def _load_verify_module():
    spec = importlib.util.spec_from_file_location("wnk_verify", HERE / "wnk-verify.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wnk_verify"] = mod
    spec.loader.exec_module(mod)
    return mod


def check_preflight(cfg: dict, verify_mod=None) -> tuple[bool, list[str]]:
    mod = verify_mod or _load_verify_module()
    report = mod.run_verify(cfg, offline=True, live=False)
    reasons: list[str] = []

    proxy_cfg = cfg.get("proxy") or {}
    mihomo = report.get("mihomo") or {}
    if not mihomo.get("listening"):
        reasons.append(f"local proxy 127.0.0.1:{mihomo.get('port')} is not listening")

    ctrl_configured = bool(proxy_cfg.get("controller") or (report.get("mihomo_config") or {}).get("controller"))
    if ctrl_configured:
        if not mihomo.get("controller_ok"):
            reasons.append("mihomo loopback controller is unreachable (fail-closed)")
        else:
            if mihomo.get("port_owner_ok") is False:
                reasons.append(f"controller inbound port does not match probed port {mihomo.get('port')}")
            if mihomo.get("runtime_mode") and mihomo.get("runtime_mode") != "rule":
                reasons.append(f"mihomo runtime mode is '{mihomo.get('runtime_mode')}' (expected 'rule')")
            if not mihomo.get("pinned_ok"):
                reasons.append(
                    f"pinned egress drifted: {mihomo.get('pinned_group')}={mihomo.get('pinned_now')} "
                    f"(expected {mihomo.get('pinned_target')})"
                )
            elif (mihomo.get("alive_nodes") or 0) < 1:
                reasons.append(f"pinned egress '{mihomo.get('pinned_group')}' has 0 alive nodes")
            if mihomo.get("direct_fallback_groups"):
                reasons.append(f"non-exempt proxy groups reach DIRECT/COMPATIBLE/PASS: {mihomo['direct_fallback_groups']}")
            if mihomo.get("topology_cycles"):
                reasons.append(f"proxy topology cycle detected: {mihomo['topology_cycles']}")

    router = report.get("per_app_router") or {}
    kind = router.get("kind")
    if kind in ("antify", "proxybridge") and router.get("state") != "active":
        reasons.append(f"per-app router '{kind}' is not active (state={router.get('state')})")

    return (len(reasons) == 0), reasons


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    ap = argparse.ArgumentParser(description="Fail-closed pre-launch wrapper for stubborn desktop apps.")
    ap.add_argument("--config", default=os.environ.get("WNK_CONFIG") or DEFAULT_CONFIG)
    ap.add_argument("--dry-run", action="store_true", help="Only run preflight checks; do not launch target command")
    ap.add_argument("cmd", nargs=argparse.REMAINDER, help="Target launch command after `--`")
    args = ap.parse_args(argv)

    cmd = list(args.cmd)
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
    if not args.dry_run and not cmd:
        print("usage: wnk-app-guard.py [--config FILE] [--dry-run] -- <command...>", file=sys.stderr)
        return 2

    cfg_path = Path(args.config).expanduser()
    if not cfg_path.is_file():
        print(f"[BLOCKED] machine config not found: {cfg_path}", file=sys.stderr)
        return 1

    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    ok, reasons = check_preflight(cfg)
    if not ok:
        print("[BLOCKED] Refusing to launch app (fail-closed guard tripped):", file=sys.stderr)
        for r in reasons:
            print(f"  - {r}", file=sys.stderr)
        return 1

    if args.dry_run:
        print("[PASS] Fail-closed preflight passed; safe to launch.")
        return 0

    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())

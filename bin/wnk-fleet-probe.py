#!/usr/bin/env python3
"""wnk-fleet-probe.py — Parallel local + optional SSH fleet verifier for workstation-net-kit (stdlib only).

Standalone by default:
  - If ~/.config/workstation-net-kit/fleet.json does NOT exist, probes ONLY the local machine
    via `wnk-verify.py`.
  - If fleet.json exists (Layer 2 optional multi-machine fleet), probes local + configured SSH
    hosts in parallel by invoking each host's own `wnk verify --offline`, returning one clean
    JSON report for CLI or macOS WardWidget.app.

Zero personal data hardcoded; zero credentials read or emitted.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CONFIG = Path.home() / ".config" / "workstation-net-kit" / "machine.json"
DEFAULT_FLEET = Path.home() / ".config" / "workstation-net-kit" / "fleet.json"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _load_verify():
    if "wnk_verify" in sys.modules:
        return sys.modules["wnk_verify"]
    spec = importlib.util.spec_from_file_location("wnk_verify", HERE / "wnk-verify.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wnk_verify"] = mod
    spec.loader.exec_module(mod)
    return mod


def summarize_verify_report(host_id: str, display_name: str, report: dict, elapsed_ms: int, expected_country: str = "") -> dict:
    ml = report.get("mihomo") or {}
    mc = report.get("mihomo_config") or {}
    rt = report.get("per_app_router") or {}
    ts = report.get("tailscale") or {}
    issues = report.get("issues") or []
    blocking = [i for i in issues if i.get("blocking")]
    warnings = [i for i in issues if not i.get("blocking")]

    fail_closed_groups = bool(
        ml.get("controller_ok")
        and not (ml.get("direct_fallback_groups") or [])
        and not (ml.get("topology_cycles") or [])
        and (not ml.get("runtime_mode") or ml.get("runtime_mode") == "rule")
    )
    remote_bypass_ok = bool(mc and not (mc.get("missing_remote_bypass") or []))
    ipv6_off = bool(mc and mc.get("ipv6_disabled") is True)
    ok = bool(report.get("ok"))

    return {
        "id": host_id,
        "name": display_name,
        "platform": str(report.get("platform") or "unknown"),
        "reachable": True,
        "ok": ok,
        "status": "ok" if (ok and not warnings) else ("warn" if ok else "error"),
        "blocking_count": len(blocking),
        "warning_count": len(warnings),
        "port": int(ml.get("port") or 7897),
        "listening": bool(ml.get("listening")),
        "controller_ok": bool(ml.get("controller_ok")),
        "runtime_mode": str(ml.get("runtime_mode") or "rule"),
        "pinned_group": str(ml.get("pinned_group") or ""),
        "pinned_now": ml.get("pinned_now"),
        "pinned_target": str(ml.get("pinned_target") or ""),
        "pinned_ok": bool(ml.get("pinned_ok")),
        "alive_nodes": int(ml.get("alive_nodes") or 0),
        "fail_closed_groups": fail_closed_groups,
        "router_kind": str(rt.get("kind") or "none"),
        "router_state": str(rt.get("state") or "unchecked"),
        "tailscale_installed": bool(ts.get("installed")),
        "tailscale_source": str(ts.get("source") or "not-installed"),
        "tailscale_exit": bool(ts.get("exit_active")) if ts.get("exit_active") is not None else False,
        "remote_bypass_ok": remote_bypass_ok,
        "ipv6_off": ipv6_off,
        "expected_country": expected_country,
        "issues": [f"{i.get('code', 'issue')}: {i.get('message', '')}" for i in issues[:6]],
        "elapsed_ms": elapsed_ms,
    }


def unreachable_host(host_id: str, display_name: str, reason: str, elapsed_ms: int) -> dict:
    return {
        "id": host_id,
        "name": display_name,
        "platform": "unknown",
        "reachable": False,
        "ok": False,
        "status": "error",
        "blocking_count": 1,
        "warning_count": 0,
        "port": 7897,
        "listening": False,
        "controller_ok": False,
        "runtime_mode": "unknown",
        "pinned_group": "",
        "pinned_now": None,
        "pinned_target": "",
        "pinned_ok": False,
        "alive_nodes": 0,
        "fail_closed_groups": False,
        "router_kind": "none",
        "router_state": "unreachable",
        "tailscale_installed": False,
        "tailscale_source": "unknown",
        "tailscale_exit": False,
        "remote_bypass_ok": False,
        "ipv6_off": False,
        "expected_country": "",
        "issues": [reason],
        "elapsed_ms": elapsed_ms,
    }


def probe_local(entry: dict, default_config: Path, live: bool = False) -> dict:
    t0 = time.monotonic()
    host_id = str(entry.get("id") or "local")
    name = str(entry.get("name") or socket.gethostname().split(".")[0])
    cfg_path = Path(str(entry.get("config") or default_config)).expanduser()
    if not cfg_path.is_file():
        return unreachable_host(host_id, name, f"machine.json not found ({cfg_path})", int((time.monotonic() - t0) * 1000))
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        verify = _load_verify()
        rep = verify.run_verify(cfg, offline=not live, live=live)
        exp_cc = str((cfg.get("proxy") or {}).get("expected_country") or "")
        return summarize_verify_report(host_id, name, rep, int((time.monotonic() - t0) * 1000), expected_country=exp_cc)
    except Exception as exc:
        return unreachable_host(host_id, name, f"local verify error: {type(exc).__name__}: {exc}", int((time.monotonic() - t0) * 1000))


def probe_remote_ssh(entry: dict, live: bool = False, timeout: float = 10.0) -> dict:
    t0 = time.monotonic()
    host_id = str(entry.get("id") or entry.get("ssh") or "remote")
    name = str(entry.get("name") or host_id)
    ssh_host = str(entry.get("ssh") or "")
    verify_cmd = str(entry.get("verify_cmd") or "~/.local/bin/wnk verify --offline")
    if live and "--offline" in verify_cmd:
        verify_cmd = verify_cmd.replace("--offline", "--live")
    argv = [
        "ssh",
        "-n",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=4",
        "-o", "ServerAliveInterval=3",
        "-o", "ServerAliveCountMax=1",
        ssh_host,
        verify_cmd,
    ]
    try:
        # Use TemporaryFile instead of PIPE to avoid Windows OpenSSH 9.5 + `Match exec`
        # anonymous-pipe inheritance deadlocks while keeping CREATE_NO_WINDOW.
        with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
            res = subprocess.run(
                argv,
                stdout=out_f,
                stderr=err_f,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            out_f.seek(0)
            err_f.seek(0)
            out_raw = out_f.read().decode("utf-8", errors="replace")
            err_raw = err_f.read().decode("utf-8", errors="replace")
        elapsed = int((time.monotonic() - t0) * 1000)
        out = out_raw.strip()
        if not out:
            err = err_raw.strip().splitlines()[-1:] or [f"ssh exit {res.returncode}"]
            return unreachable_host(host_id, name, f"ssh-unreachable: {err[0]}", elapsed)
        start = out.find("{")
        end = out.rfind("}")
        if start < 0 or end <= start:
            return unreachable_host(host_id, name, "remote verify returned non-JSON output", elapsed)
        rep = json.loads(out[start : end + 1])
        exp_cc = str(entry.get("expected_country") or "US")
        return summarize_verify_report(host_id, name, rep, elapsed, expected_country=exp_cc)
    except subprocess.TimeoutExpired:
        return unreachable_host(host_id, name, f"ssh timeout ({int(timeout)}s)", int((time.monotonic() - t0) * 1000))
    except Exception as exc:
        return unreachable_host(host_id, name, f"ssh error: {type(exc).__name__}", int((time.monotonic() - t0) * 1000))


def run_fleet_probe(fleet_path: Path, default_config: Path = DEFAULT_CONFIG, live: bool = False) -> dict:
    t0 = time.monotonic()
    entries: list[dict]
    mode = "standalone"
    if fleet_path.is_file():
        raw = json.loads(fleet_path.read_text(encoding="utf-8-sig"))
        if isinstance(raw, dict) and isinstance(raw.get("hosts"), list) and raw["hosts"]:
            entries = list(raw["hosts"])
            mode = "fleet"
        else:
            entries = [{"id": "local", "name": socket.gethostname().split(".")[0], "ssh": None}]
    else:
        entries = [{"id": "local", "name": socket.gethostname().split(".")[0], "ssh": None}]

    def _run_one(entry: dict) -> dict:
        if entry.get("ssh"):
            return probe_remote_ssh(entry, live=live)
        return probe_local(entry, default_config=default_config, live=live)

    results: list[dict] = []
    if len(entries) == 1:
        results = [_run_one(entries[0])]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(entries))) as pool:
            futs = [pool.submit(_run_one, e) for e in entries]
            results = [f.result() for f in futs]

    ok_count = sum(1 for h in results if h["ok"])
    warn_count = sum(1 for h in results if h["status"] == "warn")
    err_count = sum(1 for h in results if not h["ok"])
    return {
        "schema_version": 1,
        "mode": mode,
        "collected_at": round(time.time(), 3),
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
        "summary": {
            "total": len(results),
            "ok": ok_count,
            "warnings": warn_count,
            "errors": err_count,
        },
        "hosts": results,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    ap = argparse.ArgumentParser(description="Probe local host or optional multi-machine fleet via wnk verify.")
    ap.add_argument("--fleet", default=os.environ.get("WNK_FLEET") or str(DEFAULT_FLEET), help="Optional fleet.json path")
    ap.add_argument("--config", default=os.environ.get("WNK_CONFIG") or str(DEFAULT_CONFIG), help="Local machine.json path")
    ap.add_argument("--live", action="store_true", help="Run live egress trace instead of offline verify")
    ap.add_argument("--pretty", action="store_true", help="Pretty-print JSON")
    ap.add_argument("--gate", action="store_true", help="Exit 2 if any host has errors")
    args = ap.parse_args(argv)

    rep = run_fleet_probe(Path(args.fleet).expanduser(), Path(args.config).expanduser(), live=args.live)
    print(json.dumps(rep, ensure_ascii=False, indent=2 if args.pretty else None))
    if args.gate and rep["summary"]["errors"] > 0:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

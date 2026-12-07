#!/usr/bin/env python3
"""wnk-import.py — Split an existing local mihomo config.yaml into sanitized local files (stdlib only).

Splits an existing machine's config.yaml cleanly into:
  - ~/.config/workstation-net-kit/vps-nodes.yaml       (mode 0600, `proxies:` block)
  - ~/.config/workstation-net-kit/local-overlay.json   (mode 0600, custom groups/dns/rules/sniffer/listeners)
  - ~/.config/workstation-net-kit/machine.json         (mode 0600, updated ports/controller/paths)

Never prints passwords, UUIDs, controller secrets, or VPS IPs to stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import socket
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = Path.home() / ".config" / "workstation-net-kit"

TOP_OVERRIDE_KEYS = (
    "allow-lan",
    "bind-address",
    "log-level",
    "find-process-mode",
    "global-client-fingerprint",
)
EXTRA_TOP_SECTIONS = ("lan-allowed-ips", "sniffer", "listeners")


def split_mihomo_sections(text: str) -> dict:
    """Split top-level YAML sections and scalar keys without external YAML libraries."""
    scalars: dict[str, str] = {}
    sections: dict[str, list[str]] = {}
    cur_sec: str | None = None

    for raw in text.splitlines():
        stripped = raw.strip()
        if raw and not raw[0].isspace() and not stripped.startswith("#"):
            m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", raw)
            if m:
                key = m.group(1)
                val = m.group(2).strip()
                if val and not val.startswith("#"):
                    scalars[key] = val.split(" #", 1)[0].strip()
                    cur_sec = None
                else:
                    cur_sec = key
                    sections.setdefault(cur_sec, [f"{key}:"])
                continue
        if cur_sec is not None:
            sections[cur_sec].append(raw)

    return {"scalars": scalars, "sections": sections}


def _clean_unquoted(val: str) -> str:
    return val.strip().strip("\"'")


def _extract_group_info(proxy_groups_yaml: str) -> list[dict]:
    groups: list[dict] = []
    cur: dict | None = None
    for raw in proxy_groups_yaml.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^-\s*name\s*:\s*(.+)$", s)
        if m:
            cur = {"name": _clean_unquoted(m.group(1)), "type": "", "first_proxy": None}
            groups.append(cur)
        elif cur is not None:
            if s.startswith("type:"):
                cur["type"] = _clean_unquoted(s.split(":", 1)[1])
            elif s.startswith("proxies:") and "[" in s:
                inner = s.split("[", 1)[1].rsplit("]", 1)[0]
                first = inner.split(",")[0].strip()
                if first:
                    cur["first_proxy"] = _clean_unquoted(first)
            elif s.startswith("- ") and cur["first_proxy"] is None:
                cur["first_proxy"] = _clean_unquoted(s[2:])
    return groups


def import_mihomo_config(
    src_path: Path,
    out_dir: Path,
    machine_name: str | None = None,
    os_name: str | None = None,
    per_app_router: str | None = None,
    pinned_group: str | None = None,
    pinned_target: str | None = None,
    expected_country: str = "US",
) -> dict:
    raw_text = src_path.read_text(encoding="utf-8-sig")
    parsed = split_mihomo_sections(raw_text)
    scalars = parsed["scalars"]
    sections = parsed["sections"]

    if "proxies" not in sections:
        raise ValueError(f"source config missing top-level `proxies:` section: {src_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    nodes_path = out_dir / "vps-nodes.yaml"
    overlay_path = out_dir / "local-overlay.json"
    machine_path = out_dir / "machine.json"

    nodes_yaml = "\n".join(sections["proxies"]).rstrip() + "\n"
    nodes_path.write_text(nodes_yaml, encoding="utf-8")

    top_overrides = {k: scalars[k] for k in TOP_OVERRIDE_KEYS if k in scalars}
    extra_top_blocks = [
        "\n".join(sections[sec]).rstrip()
        for sec in EXTRA_TOP_SECTIONS
        if sec in sections
    ]
    overlay: dict = {"schema_version": 1}
    if top_overrides:
        overlay["top_overrides"] = top_overrides
    if extra_top_blocks:
        overlay["extra_top_yaml"] = "\n\n".join(extra_top_blocks) + "\n"
    if "dns" in sections:
        overlay["dns_yaml"] = "\n".join(sections["dns"]).rstrip() + "\n"
    if "proxy-groups" in sections:
        overlay["proxy_groups_yaml"] = "\n".join(sections["proxy-groups"]).rstrip() + "\n"
    if "rules" in sections:
        overlay["rules_yaml"] = "\n".join(sections["rules"]).rstrip() + "\n"

    overlay_path.write_text(json.dumps(overlay, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if machine_path.is_file():
        cfg = json.loads(machine_path.read_text(encoding="utf-8-sig"))
    else:
        cfg = json.loads((REPO_ROOT / "templates/machine.example.json").read_text(encoding="utf-8-sig"))

    sys_os = (os_name or platform.system().lower())
    norm_os = "darwin" if ("darwin" in sys_os or "mac" in sys_os) else ("windows" if "win" in sys_os else "linux")
    cfg.setdefault("machine", {})
    if machine_name:
        cfg["machine"]["name"] = machine_name
    elif not machine_path.is_file():
        cfg["machine"]["name"] = socket.gethostname().split(".")[0].lower()
    cfg["machine"]["os"] = norm_os

    groups = _extract_group_info(overlay.get("proxy_groups_yaml") or "")
    select_groups = [g for g in groups if g["type"].lower() == "select"]
    inferred_pg = pinned_group or (select_groups[0]["name"] if select_groups else "AI-EGRESS")
    inferred_pt = pinned_target
    if not inferred_pt:
        match = next((g for g in groups if g["name"] == inferred_pg), None)
        inferred_pt = (match and match.get("first_proxy")) or "VPS-PRIMARY"

    proxy = cfg.setdefault("proxy", {})
    mp = scalars.get("mixed-port", "")
    sp = scalars.get("socks-port", "")
    proxy["enabled"] = True
    proxy["engine"] = "mihomo"
    if mp.isdigit():
        proxy["mixed_port"] = int(mp)
    if sp.isdigit():
        proxy["socks_port"] = int(sp)
    if "external-controller" in scalars:
        proxy["controller"] = _clean_unquoted(scalars["external-controller"])
    if "secret" in scalars:
        proxy["controller_secret"] = _clean_unquoted(scalars["secret"])
    proxy["config_path"] = str(src_path)
    proxy["nodes_file"] = str(nodes_path)
    proxy["overlay_file"] = str(overlay_path)
    proxy["pinned_group"] = inferred_pg
    proxy["pinned_target"] = inferred_pt
    proxy["expected_country"] = expected_country
    proxy["disable_ipv6"] = True
    if per_app_router is not None:
        proxy["per_app_router"] = per_app_router

    machine_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if os.name != "nt":
        for p in (nodes_path, overlay_path, machine_path):
            os.chmod(p, 0o600)

    node_count = sum(1 for ln in sections["proxies"] if re.match(r"^\s*-\s*name\s*:", ln))
    rule_count = sum(1 for ln in sections.get("rules", []) if ln.strip().startswith("- "))
    return {
        "nodes_file": str(nodes_path),
        "overlay_file": str(overlay_path),
        "machine_file": str(machine_path),
        "node_count": node_count,
        "group_count": len(groups),
        "rule_count": rule_count,
        "mixed_port": proxy.get("mixed_port"),
        "controller": proxy.get("controller"),
        "pinned_group": inferred_pg,
        "pinned_target": inferred_pt,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    ap = argparse.ArgumentParser(description="Import an existing local mihomo config.yaml into workstation-net-kit.")
    ap.add_argument("--from", dest="src", required=True, help="Path to existing live mihomo config.yaml")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="Local config directory (default: ~/.config/workstation-net-kit)")
    ap.add_argument("--name", default=None, help="Machine name in machine.json")
    ap.add_argument("--os", dest="os_name", default=None, help="Target OS override (darwin|linux|windows)")
    ap.add_argument("--router", choices=("antify", "proxybridge", "system-proxy", "none"), default=None)
    ap.add_argument("--pinned-group", default=None, help="Pinned selector group name (auto-detected if omitted)")
    ap.add_argument("--pinned-target", default=None, help="Pinned target group/node name (auto-detected if omitted)")
    ap.add_argument("--expected-country", default="US", help="Expected egress country code (default: US)")
    args = ap.parse_args(argv)

    src_p = Path(args.src).expanduser()
    if not src_p.is_file():
        print(f"error: source config not found: {src_p}", file=sys.stderr)
        return 2

    info = import_mihomo_config(
        src_p,
        Path(args.out_dir).expanduser(),
        machine_name=args.name,
        os_name=args.os_name,
        per_app_router=args.router,
        pinned_group=args.pinned_group,
        pinned_target=args.pinned_target,
        expected_country=args.expected_country,
    )
    print(
        f"[IMPORTED] nodes={info['node_count']} groups={info['group_count']} rules={info['rule_count']} "
        f"port={info['mixed_port']} ctrl={info['controller']} pinned={info['pinned_group']}->{info['pinned_target']}"
    )
    print(f"           machine={info['machine_file']}")
    print(f"           nodes  ={info['nodes_file']}")
    print(f"           overlay={info['overlay_file']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

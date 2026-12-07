#!/usr/bin/env python3
"""wnk-verify.py — Read-only deterministic preflight & anti-leak verification gate (stdlib only).

Usage:
  wnk-verify.py [--config FILE] [--offline] [--gate] [--live] [--pretty]

Exit codes:
  0  Pass (or non-gate summary mode)
  2  One or more blocking issues detected in --gate mode
"""
from __future__ import annotations

import argparse
import glob
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

WIN = os.name == "nt"
MAC = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")
HOME = os.path.expanduser("~")
NO_WINDOW = 0x08000000 if WIN else 0
DEFAULT_CONFIG = os.path.join(HOME, ".config", "workstation-net-kit", "machine.json")

GOOGLE_PINNED_ROOTS = ("google.com", "googleapis.com", "gstatic.com", "googleusercontent.com")
DIRECT_EQUIVALENT_NAMES = frozenset({"DIRECT", "COMPATIBLE", "PASS", "PASSRULE"})
BLOCKING_CODES = frozenset({
    "proxy-down",
    "mihomo-config-missing",
    "mihomo-tun-enabled",
    "mihomo-ipv6-enabled",
    "mihomo-mode-not-rule",
    "controller-exposed",
    "controller-unreachable",
    "controller-port-mismatch",
    "egress-unpinned",
    "egress-dead",
    "group-direct-fallback",
    "proxy-topology-cycle",
    "remote-bypass-missing",
    "quic-not-blocked",
    "stun-not-blocked",
    "google-stun-shadowed",
    "google-rules-unpinned",
    "cidr-or-keyword-before-protected",
    "mihomo-dns-local-leak",
    "geoip-cn-missing-no-resolve",
    "tailscale-exit-loop",
    "tailscale-status-unknown",
    "per-app-router-inactive",
    "shell-proxy-fail-open",
    "browser-webrtc-invalid-key",
    "browser-webrtc-unprotected",
    "browser-doh-not-off",
    "egress-trace-fail",
    "egress-country-mismatch",
    "fail-closed-probe-leaked",
})
PROXY_GROUP_TYPES = frozenset({"Selector", "Fallback", "URLTest", "LoadBalance", "Relay", "Smart"})
PLAIN_LOCAL_DNS = ("127.0.0.53", "223.5.5.5", "119.29.29.29", "114.114.114.114")

_LOOPBACK_CTRL_RE = re.compile(r"^(?:127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})$", re.IGNORECASE)
_WEBRTC_LOCK_MODES = {"disable_non_proxied_udp", "default_public_interface_only"}
_WEBRTC_LOCAL_V4_NETS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
)
_WEBRTC_LOCAL_V6_NETS = (
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect blocked on loopback controller", headers, fp)


class _HttpOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Allow only HTTP/HTTPS redirects (blocks scheme downgrade to file:// or ftp://)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        scheme = urllib.parse.urlsplit(newurl).scheme.lower()
        if scheme not in ("http", "https"):
            raise urllib.error.HTTPError(req.full_url, code, f"blocked non-HTTP redirect scheme: {scheme}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _ForcedProxyHandler(urllib.request.ProxyHandler):
    """Force HTTP/HTTPS requests through an explicit loopback proxy, ignoring NO_PROXY env vars."""
    def __init__(self, proxy_url: str) -> None:
        self._proxy_host = urllib.parse.urlsplit(proxy_url).netloc
        super().__init__({"http": proxy_url, "https": proxy_url})

    def proxy_open(self, req, proxy, type):
        # Bypass stdlib proxy_bypass() so NO_PROXY="*" cannot silently leak direct.
        orig_type = req.type
        req.set_proxy(self._proxy_host, "http")
        if orig_type in ("http", "https"):
            return None
        return self.parent.open(req, timeout=req.timeout)


def _read_text(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _read_json(path: str):
    txt = _read_text(path)
    try:
        return json.loads(txt) if txt is not None else None
    except ValueError:
        return None


def _strip_yaml_comment(raw: str) -> str:
    """Strip unquoted `# ...` YAML comments without truncating `#` inside quotes or DoH `#GROUP` tags."""
    in_single = False
    in_double = False
    escaped = False
    for i, ch in enumerate(raw):
        if escaped:
            escaped = False
            continue
        if in_double and ch == "\\":
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or raw[i - 1].isspace():
                return raw[:i].rstrip()
    return raw.rstrip()


def run_cmd(argv: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        r = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=NO_WINDOW,
        )
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as exc:
        return 127, "", type(exc).__name__


def is_loopback_ctrl(ctrl: str) -> bool:
    """Strictly allow only loopback host:port (rejects @ userinfo SSRF, paths, and bare IPv6)."""
    s = str(ctrl or "").strip()
    m = _LOOPBACK_CTRL_RE.fullmatch(s)
    if not m:
        return False
    port = int(m.group(1))
    return 1 <= port <= 65535


def tcp_listening(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def parse_mihomo_config(text: str, remote_domains: list[str], pinned_group: str) -> dict:
    """Pure parser for mihomo YAML hygiene and four-stage strict rule ordering."""
    top: dict[str, str] = {}
    rule_lines: list[str] = []
    in_sec = ""
    in_dns_sub = ""
    tun_enabled: bool | None = None
    dns_local_plain = False
    geoip_cn_seen = False
    geoip_cn_bad = False
    seen_match = False
    has_quic = False
    has_stun_port = False
    stun_google_idx: int | None = None
    google_idx: dict[str, int] = {}
    google_targets: dict[str, str] = {}
    first_generic_idx: int | None = None
    has_node_fingerprint = False
    direct_remote_hits: set[str] = set()
    req_remote = [d.lstrip(".").lower() for d in remote_domains]
    early_cidr_or_keyword: list[tuple[int, str]] = []
    last_protected_idx: int | None = None

    for raw in text.splitlines():
        line = _strip_yaml_comment(raw)
        if not line:
            continue
        if not line[:1].isspace():
            m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
            if m:
                in_sec, in_dns_sub = m.group(1), ""
                top[in_sec] = m.group(2).strip().strip("\"'")
            continue
        s = line.strip()
        if in_sec == "tun":
            tm = re.match(r"^enable\s*:\s*(true|false)\b", s, re.IGNORECASE)
            if tm:
                tun_enabled = tm.group(1).lower() == "true"
        elif in_sec == "proxies" and "client-fingerprint:" in s.lower():
            has_node_fingerprint = True
        elif in_sec == "dns":
            sub_m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", s)
            if len(line) - len(line.lstrip()) <= 4 and sub_m:
                in_dns_sub = sub_m.group(1)
                if in_dns_sub == "nameserver" and any(ip in sub_m.group(2) for ip in PLAIN_LOCAL_DNS):
                    dns_local_plain = True
            elif in_dns_sub == "nameserver" and s.startswith("-"):
                if any(ip in s for ip in PLAIN_LOCAL_DNS):
                    dns_local_plain = True
        elif in_sec == "rules" and s.startswith("-"):
            r_txt = s[1:].strip().strip("\"'")
            idx = len(rule_lines)
            parts = [p.strip() for p in r_txt.split(",")]
            rl = ",".join(p.lower() for p in parts)
            rule_lines.append(r_txt)
            if rl.startswith("match,"):
                seen_match = True
            if first_generic_idx is None and rl.startswith(("geosite,", "geoip,", "match,")):
                first_generic_idx = idx
            if not seen_match:
                if "udp" in rl and "443" in rl and "reject" in rl:
                    has_quic = True
                if any(p in rl for p in ("3478", "5349", "19302")) and "reject" in rl:
                    has_stun_port = True
                if len(parts) >= 3 and parts[0].lower() in ("domain-suffix", "domain") and parts[1].lower() == "stun.l.google.com" and parts[2].upper() == "REJECT":
                    if stun_google_idx is None:
                        stun_google_idx = idx
                if len(parts) >= 3:
                    rtype, target, action = parts[0].lower(), parts[1].lower(), parts[2]
                    if rtype in ("ip-cidr", "ip-cidr6", "domain-keyword"):
                        early_cidr_or_keyword.append((idx, f"#{idx}:{parts[0]}->{action}"))
                    if action.upper() == "DIRECT" and rtype == "domain-suffix":
                        norm_target = target.lstrip(".")
                        for dom in req_remote:
                            if norm_target == dom:
                                direct_remote_hits.add(dom)
                    if rtype in ("domain-suffix", "domain") and target in GOOGLE_PINNED_ROOTS:
                        if target not in google_idx:
                            google_idx[target] = idx
                            google_targets[target] = action
                        last_protected_idx = idx
                    elif rtype in ("domain-suffix", "domain") and target in ("openai.com", "chatgpt.com", "anthropic.com", "claude.ai"):
                        last_protected_idx = idx
            if len(parts) >= 2 and parts[0].lower() == "geoip" and parts[1].lower() == "cn":
                geoip_cn_seen = True
                if not any(p.lower() == "no-resolve" for p in parts[2:]):
                    geoip_cn_bad = True

    google_com_idx = google_idx.get("google.com")
    google_stun_shadowed = (
        google_com_idx is not None
        and (stun_google_idx is None or google_com_idx < stun_google_idx)
    )
    missing_google = [
        dom for dom in GOOGLE_PINNED_ROOTS
        if dom not in google_idx
        or (first_generic_idx is not None and google_idx[dom] > first_generic_idx)
        or google_targets.get(dom) != pinned_group
    ]
    cidr_before_protected = [
        desc for idx, desc in early_cidr_or_keyword
        if last_protected_idx is not None and idx < last_protected_idx
    ]
    missing_remote = [dom for dom in req_remote if dom not in direct_remote_hits]
    mp = top.get("mixed-port", "")
    v6 = top.get("ipv6", "").lower()
    return {
        "controller": top.get("external-controller", ""),
        "secret": top.get("secret", ""),
        "port": int(mp) if mp.isdigit() else 7897,
        "tun_enabled": tun_enabled,
        "ipv6_disabled": (v6 == "false") if v6 in ("true", "false") else None,
        "tcp_concurrent": top.get("tcp-concurrent", "").lower() == "true",
        "unified_delay": top.get("unified-delay", "").lower() == "true",
        "client_fingerprint_ok": has_node_fingerprint or bool(top.get("global-client-fingerprint")),
        "dns_local_plain": dns_local_plain,
        "geoip_cn_no_resolve": (not geoip_cn_bad) if geoip_cn_seen else True,
        "quic_udp443_reject": has_quic,
        "stun_udp_reject": has_stun_port,
        "google_stun_shadowed": google_stun_shadowed,
        "missing_google_pinned": missing_google,
        "cidr_before_protected": cidr_before_protected,
        "missing_remote_bypass": missing_remote,
    }


def audit_proxy_topology(proxies_map: dict, exempt_groups: set[str] | None = None) -> dict:
    """Three-color DFS over proxy groups: detects direct & multi-hop indirect DIRECT/COMPATIBLE/PASS
    fallbacks as well as cycles (A -> B -> A).
    """
    exempt = {"GLOBAL", *(exempt_groups or set())}
    direct_leakers: set[str] = set()
    cycles: set[str] = set()

    def is_direct_leaf(name: str) -> bool:
        if name.upper() in DIRECT_EQUIVALENT_NAMES:
            return True
        info = proxies_map.get(name)
        return isinstance(info, dict) and str(info.get("type") or "").lower() in ("direct", "compatible", "pass")

    # Memoized reachability to a direct leaf + cycle detection per start group
    for root, info in proxies_map.items():
        if root in exempt or not isinstance(info, dict) or info.get("type") not in PROXY_GROUP_TYPES:
            continue
        color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited

        def dfs(node: str) -> bool:
            if is_direct_leaf(node):
                return True
            st = color.get(node, 0)
            if st == 1:
                cycles.add(f"{root}:{node}")
                return False
            if st == 2:
                return False
            color[node] = 1
            nd = proxies_map.get(node)
            reaches_direct = False
            if isinstance(nd, dict) and nd.get("type") in PROXY_GROUP_TYPES:
                for child in nd.get("all") or []:
                    if dfs(str(child)):
                        reaches_direct = True
            color[node] = 2
            return reaches_direct

        if dfs(root):
            direct_leakers.add(root)

    return {"direct_fallback_groups": sorted(direct_leakers), "cycles": sorted(cycles)}


def find_direct_fallback_groups(proxies_map: dict, exempt_groups: set[str] | None = None) -> list[str]:
    return audit_proxy_topology(proxies_map, exempt_groups=exempt_groups)["direct_fallback_groups"]


def shell_rc_candidates(home: str = HOME, env: dict | None = None) -> list[str]:
    env = os.environ if env is None else env
    zdotdir = os.path.expanduser(env.get("ZDOTDIR") or home)
    cands = [
        os.path.join(zdotdir, ".zshenv"),
        os.path.join(zdotdir, ".zprofile"),
        os.path.join(zdotdir, ".zshrc"),
        os.path.join(zdotdir, ".zlogin"),
        os.path.join(home, ".zshenv"),
        os.path.join(home, ".zshrc"),
        os.path.join(home, ".bashrc"),
        os.path.join(home, ".profile"),
    ]
    return list(dict.fromkeys(cands))


def check_shell_fail_open(paths: list[str], port: int = 7897) -> list[dict]:
    """Detect `nc -z 127.0.0.1 <port>` guarding HTTP_PROXY exports (causes Fail-Open leaks)."""
    findings: list[dict] = []
    nc_re = re.compile(rf"\bnc\b[^\n]*-z[^\n]*(?:127\.0\.0\.1|localhost)[^\n]*\b{port}\b")
    proxy_re = re.compile(r"\b(?:export|unset)\s+(?:HTTP_PROXY|HTTPS_PROXY|http_proxy|https_proxy)\b")
    for p in paths:
        txt = _read_text(p)
        if not txt:
            continue
        lines = txt.splitlines()
        for i, ln in enumerate(lines):
            if ln.lstrip().startswith("#"):
                continue
            if nc_re.search(ln):
                window = "\n".join(lines[i : min(len(lines), i + 8)])
                if proxy_re.search(window):
                    findings.append({"file": p, "line": i + 1})
    return findings


def read_macos_tailscale_widget_status(widget_paths: list[str] | None = None) -> dict | None:
    """Passively read Tailscale macOS WidgetStatusData.json without invoking Tailscale.app."""
    if widget_paths is None:
        widget_paths = sorted(glob.glob(os.path.join(
            HOME, "Library", "Group Containers", "group.*.io.tailscale.shared", "WidgetStatusData.json"
        )))
    for wp in widget_paths:
        data = _read_json(wp)
        if isinstance(data, dict) and isinstance(data.get("isConnected"), bool):
            using_exit = bool(data.get("isUsingExitNode"))
            return {
                "installed": True,
                "source": "widget-json-passive",
                "status_ok": True,
                "connected": data.get("isConnected"),
                "exit_active": using_exit,
                "exit_node": data.get("exitNodeLabel") or data.get("exitNodeID") if using_exit else None,
            }
    return None


def _parse_macos_ts_utuns(ifconfig_out: str) -> set[str]:
    """Return set of utun interfaces carrying a Tailscale 100.64.0.0/10 address."""
    cgnat = ipaddress.ip_network("100.64.0.0/10")
    ts_ifaces: set[str] = set()
    cur: str | None = None
    for ln in ifconfig_out.splitlines():
        if ln and not ln[0].isspace():
            cur = ln.split(":", 1)[0].strip()
        elif cur and cur.startswith("utun"):
            m = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)\b", ln)
            if m:
                try:
                    if ipaddress.ip_address(m.group(1)) in cgnat:
                        ts_ifaces.add(cur)
                except ValueError:
                    pass
    return ts_ifaces


def check_macos_tailscale_kernel(runner=run_cmd) -> dict | None:
    """Zero-side-effect macOS dual-stack kernel route check (never invokes Tailscale.app).

    Checks if the IPv4 (1.1.1.1) or IPv6 (2606:4700:4700::1111) route exits through a Tailscale
    utun interface (carrying 100.64.0.0/10). Handles macOS IPv6 `not in table` cleanly.
    """
    rc1, if1, _ = runner(["/sbin/ifconfig"], timeout=3.0)
    if rc1 != 0:
        return None
    ts_utuns = _parse_macos_ts_utuns(if1)
    if not ts_utuns:
        return None

    rc_v4, out_v4, _ = runner(["/sbin/route", "-n", "get", "1.1.1.1"], timeout=3.0)
    rc_v6, out_v6, err_v6 = runner(["/sbin/route", "-n", "get", "-inet6", "2606:4700:4700::1111"], timeout=3.0)
    rc2, if2, _ = runner(["/sbin/ifconfig"], timeout=3.0)
    if rc2 != 0 or _parse_macos_ts_utuns(if2) != ts_utuns:
        return {"installed": True, "source": "kernel-route", "status_ok": False, "exit_active": None, "exit_node": None}

    def extract_iface(txt: str) -> str | None:
        m = re.search(r"(?m)^\s*interface:\s*(\S+)", txt or "")
        return m.group(1).strip() if m else None

    v4_if = extract_iface(out_v4) if rc_v4 == 0 else None
    v6_no_table = (not out_v6.strip()) and ("not in table" in (err_v6 or "").lower())
    v6_if = None if v6_no_table else (extract_iface(out_v6) if rc_v6 == 0 else None)

    if rc_v4 != 0 or (not v6_no_table and rc_v6 != 0):
        return {"installed": True, "source": "kernel-route", "status_ok": False, "exit_active": None, "exit_node": None}

    exit_if = v4_if if (v4_if in ts_utuns) else (v6_if if (v6_if in ts_utuns) else None)
    return {
        "installed": True,
        "source": "kernel-route",
        "status_ok": True,
        "connected": True,
        "exit_active": bool(exit_if),
        "exit_node": exit_if,
    }


def check_tailscale(
    runner=run_cmd,
    which_fn=shutil.which,
    realpath_fn=os.path.realpath,
    widget_reader=read_macos_tailscale_widget_status,
    kernel_checker=check_macos_tailscale_kernel,
) -> dict:
    # Encoded lesson: On macOS, NEVER invoke Tailscale.app GUI binary (even via symlink).
    # Authoritative order on macOS: dual-stack kernel routes -> passive WidgetStatusData.json -> standalone non-App CLI.
    if MAC:
        kern = kernel_checker(runner=runner) if kernel_checker else None
        if kern is not None:
            return kern
        passive = widget_reader()
        if passive is not None:
            return passive
        standalone_cli = which_fn("tailscale")
        if standalone_cli and "/Tailscale.app/" not in realpath_fn(standalone_cli):
            ts_bin = standalone_cli
        else:
            has_app = os.path.isdir("/Applications/Tailscale.app")
            return {
                "installed": has_app,
                "source": "app-present-no-route-or-widget" if has_app else "not-installed",
                "status_ok": not has_app,
                "exit_active": None if has_app else False,
                "exit_node": None,
            }
    else:
        ts_bin = which_fn("tailscale") or (
            r"C:\Program Files\Tailscale\tailscale.exe" if WIN and os.path.isfile(r"C:\Program Files\Tailscale\tailscale.exe") else None
        )
        if not ts_bin:
            return {"installed": False, "source": "not-installed", "status_ok": True, "exit_active": False, "exit_node": None}

    rc, out, _ = runner([ts_bin, "status", "--json"], timeout=5.0)
    try:
        d = json.loads(out) if (rc == 0 and out) else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        return {"installed": True, "source": "cli", "status_ok": False, "exit_active": None, "exit_node": None}
    eid = "" if str(d.get("BackendState") or "") == "Stopped" else ((d.get("ExitNodeStatus") or {}).get("ID") or "")
    return {"installed": True, "source": "cli", "status_ok": True, "exit_active": bool(eid), "exit_node": eid or None}


def check_per_app_router(router_kind: str, runner=run_cmd) -> dict:
    kind = (router_kind or "none").lower()
    if kind in ("none", "system-proxy"):
        return {"kind": kind, "state": "not-configured"}
    if kind == "antify" and MAC:
        rc, out, _ = runner(["systemextensionsctl", "list"], timeout=5.0)
        lines = out.lower().splitlines() if rc == 0 else []
        active = any("antify" in ln and "activated enabled" in ln for ln in lines)
        return {"kind": "antify", "installed": os.path.isdir("/Applications/Antify.app"), "state": "active" if active else "inactive"}
    if kind == "proxybridge":
        if WIN:
            rc, out, _ = runner(["tasklist", "/FO", "CSV", "/NH"], timeout=5.0)
            low = out.lower() if rc == 0 else ""
            if "proxybridge_cli.exe" in low or "proxybridge.exe" in low:
                return {"kind": "proxybridge", "state": "active"}
            if "proxybridgesvc.exe" in low:
                return {"kind": "proxybridge", "state": "standby-svc-only"}
            return {"kind": "proxybridge", "state": "stopped"}
        if LINUX:
            btf = os.path.isfile("/sys/kernel/btf/vmlinux")
            rc_cg, cg_out, _ = runner(["stat", "-fc", "%T", "/sys/fs/cgroup"], timeout=3.0)
            cgroup2 = rc_cg == 0 and "cgroup2" in cg_out
            rc_ps, ps_out, _ = runner(["ps", "-eo", "args="], timeout=3.0)
            active = False
            if rc_ps == 0:
                for ln in ps_out.splitlines():
                    toks = ln.strip().split()
                    if not toks:
                        continue
                    exe = os.path.basename(toks[0]).lower()
                    if exe in ("proxybridge", "proxybridge_cli") and any(t == "--profile" or t.startswith("--profile=") for t in toks[1:]):
                        active = True
                        break
            return {
                "kind": "proxybridge",
                "btf_available": btf,
                "cgroup2": cgroup2,
                "state": "active" if active else "standby-or-stopped",
            }
    return {"kind": kind, "state": "unchecked"}


def _webrtc_rule_is_local_only(url_pat: str) -> bool:
    pat = str(url_pat or "").strip().lower()
    m = re.match(r"^(?:https?|\*)://(\[[^\]]+\]|[^/:]+)(?::(?:\*|\d+))?$", pat)
    if not m:
        return False
    host = m.group(1)
    if host in ("127.0.0.1", "localhost", "[*.]localhost", "[*.]local", "[::1]") or host.endswith(".local"):
        return True
    if host.startswith("[") and host.endswith("]"):
        try:
            ip = ipaddress.ip_address(host[1:-1])
            return ip.version == 6 and any(ip in net for net in _WEBRTC_LOCAL_V6_NETS)
        except ValueError:
            return False
    try:
        ip = ipaddress.ip_address(host)
        return ip.version == 4 and any(ip in net for net in _WEBRTC_LOCAL_V4_NETS)
    except ValueError:
        return bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", host) and any(c.isalpha() for c in host) and not re.fullmatch(r"0x[0-9a-f]+", host))


def audit_chrome_policy_dict(pol: dict) -> dict:
    invalid_key = "WebRtcIPHandlingPolicy" in pol
    default_pol = str(pol.get("WebRtcIPHandling") or "").strip()
    rules = pol.get("WebRtcIPHandlingUrl")
    public_locked = default_pol in _WEBRTC_LOCK_MODES
    if public_locked and isinstance(rules, list):
        for item in rules:
            if not isinstance(item, dict):
                continue
            handling = str(item.get("handling") or "").strip()
            if handling not in _WEBRTC_LOCK_MODES and not _webrtc_rule_is_local_only(item.get("url")):
                public_locked = False
                break
    doh_off = str(pol.get("DnsOverHttpsMode") or "").strip().lower() == "off"
    return {
        "invalid_deprecated_key": invalid_key,
        "public_webrtc_locked": public_locked,
        "doh_off": doh_off,
    }


def check_linux_browser_policies(policy_dirs: list[str] | None = None) -> dict:
    dirs = policy_dirs or [
        "/etc/opt/chrome/policies/managed",
        "/etc/chromium/policies/managed",
    ]
    checked = {}
    any_found = False
    invalid_keys = []
    unprotected = []
    doh_not_off = []
    for d in dirs:
        if not os.path.isdir(d):
            continue
        merged: dict = {}
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                obj = _read_json(os.path.join(d, fn))
                if isinstance(obj, dict):
                    merged.update(obj)
        if not merged:
            continue
        any_found = True
        res = audit_chrome_policy_dict(merged)
        checked[d] = res
        if res["invalid_deprecated_key"]:
            invalid_keys.append(d)
        if not res["public_webrtc_locked"]:
            unprotected.append(d)
        if not res["doh_off"]:
            doh_not_off.append(d)
    return {
        "checked_dirs": checked,
        "any_found": any_found,
        "invalid_key_dirs": invalid_keys,
        "unprotected_dirs": unprotected,
        "doh_not_off_dirs": doh_not_off,
    }


def check_mihomo_live(cfg: dict, parsed: dict | None, opener=None, listen_fn=tcp_listening) -> dict:
    proxy_cfg = cfg.get("proxy") or {}
    want_port = int(proxy_cfg.get("mixed_port", 7897))
    pinned_group = str(proxy_cfg.get("pinned_group") or "AI-EGRESS")
    pinned_target = str(proxy_cfg.get("pinned_target") or "VPS-PRIMARY")
    exempt = set(proxy_cfg.get("exempt_direct_groups") or [])

    ctrl = (parsed or {}).get("controller") or str(proxy_cfg.get("controller") or "")
    secret = (parsed or {}).get("secret") or str(proxy_cfg.get("controller_secret") or "")
    loop_ok = is_loopback_ctrl(ctrl) if ctrl else None
    out = {
        "port": want_port,
        "listening": listen_fn("127.0.0.1", want_port),
        "controller_loopback": loop_ok,
        "controller_ok": False,
        "port_owner_ok": None,
        "runtime_mode": None,
        "pinned_group": pinned_group,
        "pinned_target": pinned_target,
        "pinned_now": None,
        "pinned_ok": False,
        "alive_nodes": 0,
        "direct_fallback_groups": [],
        "topology_cycles": [],
    }
    if not ctrl or not loop_ok:
        return out
    headers = {"Authorization": f"Bearer {secret}"} if secret and not secret.startswith("REPLACE_") else {}
    http_opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        # Step 1: Verify runtime /configs owns the probed inbound port & runs in mode=rule
        try:
            with http_opener.open(urllib.request.Request(f"http://{ctrl}/configs", headers=headers), timeout=3) as cresp:
                cjson = json.loads(cresp.read())
            if isinstance(cjson, dict):
                out["runtime_mode"] = str(cjson.get("mode") or "").lower() or None
                rt_ports = {cjson.get("mixed-port"), cjson.get("port")}
                if any(isinstance(p, int) and p > 0 for p in rt_ports):
                    out["port_owner_ok"] = want_port in rt_ports
        except urllib.error.HTTPError:
            # Optional if custom mock only implements /proxies (404/405); keep None unless mismatched
            pass
        except (urllib.error.URLError, OSError):
            # Controller socket unreachable: fail fast without waiting a second TCP refusal timeout on /proxies
            out["controller_ok"] = False
            return out
        except Exception:
            pass

        with http_opener.open(urllib.request.Request(f"http://{ctrl}/proxies", headers=headers), timeout=3) as resp:
            proxies = json.loads(resp.read()).get("proxies") or {}
        out["controller_ok"] = True
        topo = audit_proxy_topology(proxies, exempt_groups=exempt)
        out["direct_fallback_groups"] = topo["direct_fallback_groups"]
        out["topology_cycles"] = topo["cycles"]
        pg = proxies.get(pinned_group)
        if isinstance(pg, dict):
            now = pg.get("now")
            out["pinned_now"] = now
            out["pinned_ok"] = pg.get("type") == "Selector" and now == pinned_target
            sub = proxies.get(now) if isinstance(now, str) else None
            cands = (sub.get("all") if isinstance(sub, dict) and sub.get("all") else ([now] if isinstance(now, str) and now else []))
            out["alive_nodes"] = sum(
                1 for n in cands
                if (proxies.get(n) or {}).get("alive") is True
                or (((proxies.get(n) or {}).get("history") or [{}])[-1].get("delay") or 0) > 0
            )
    except Exception:
        out["controller_ok"] = False
    return out


def check_live_egress(port: int, expected_country: str) -> dict:
    proxy_url = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(_ForcedProxyHandler(proxy_url), _HttpOnlyRedirect())
    out = {"ok": False, "country": None, "expected_country": expected_country, "fail_closed_ok": None}
    try:
        with opener.open(urllib.request.Request("https://www.cloudflare.com/cdn-cgi/trace"), timeout=10) as r:
            body = r.read().decode("utf-8", errors="replace")
        kv = dict(ln.split("=", 1) for ln in body.splitlines() if "=" in ln)
        out["country"] = kv.get("loc")
        out["ok"] = bool(out["country"])
    except Exception as exc:
        out["error"] = type(exc).__name__

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    dead_opener = urllib.request.build_opener(_ForcedProxyHandler(f"http://127.0.0.1:{dead_port}"), _HttpOnlyRedirect())
    try:
        dead_opener.open(urllib.request.Request("https://www.cloudflare.com/cdn-cgi/trace"), timeout=3)
        out["fail_closed_ok"] = False
    except Exception:
        out["fail_closed_ok"] = True
    return out


def evaluate_issues(report: dict, cfg: dict) -> list[dict]:
    issues: list[dict] = []

    def add(code: str, msg: str) -> None:
        issues.append({"code": code, "blocking": code in BLOCKING_CODES, "message": msg})

    mihomo = report.get("mihomo") or {}
    parsed = report.get("mihomo_config")
    proxy_cfg = cfg.get("proxy") or {}
    if proxy_cfg.get("enabled", True):
        if parsed is None:
            add("mihomo-config-missing", f"mihomo config file not found at {report.get('mihomo_config_path')}")
        if not mihomo.get("listening"):
            add("proxy-down", f"Local proxy 127.0.0.1:{mihomo.get('port')} is not listening")
        if mihomo.get("controller_loopback") is False:
            add("controller-exposed", "mihomo external-controller is not bound to loopback")
        if mihomo.get("listening") and mihomo.get("controller_loopback") and not mihomo.get("controller_ok"):
            add("controller-unreachable", "mihomo loopback controller did not respond")
        if mihomo.get("port_owner_ok") is False:
            add("controller-port-mismatch", f"Controller inbound port does not match probed port {mihomo.get('port')}")
        if mihomo.get("runtime_mode") and mihomo.get("runtime_mode") != "rule":
            add("mihomo-mode-not-rule", f"mihomo runtime mode is '{mihomo.get('runtime_mode')}' (expected 'rule')")
        if mihomo.get("controller_ok"):
            if not mihomo.get("pinned_ok"):
                add("egress-unpinned", f"Pinned group '{mihomo.get('pinned_group')}' is '{mihomo.get('pinned_now')}' (expected '{mihomo.get('pinned_target')}')")
            elif (mihomo.get("alive_nodes") or 0) < 1:
                add("egress-dead", f"Pinned group '{mihomo.get('pinned_group')}' has 0 alive nodes")
            if mihomo.get("direct_fallback_groups"):
                add("group-direct-fallback", f"Non-exempt proxy groups reach DIRECT/COMPATIBLE/PASS: {mihomo['direct_fallback_groups']}")
            if mihomo.get("topology_cycles"):
                add("proxy-topology-cycle", f"Cycle detected in proxy groups: {mihomo['topology_cycles']}")
        if isinstance(parsed, dict):
            if parsed.get("tun_enabled") is True:
                add("mihomo-tun-enabled", "Global TUN is enabled in mihomo config (use per-app proxy instead)")
            if proxy_cfg.get("disable_ipv6", True) and parsed.get("ipv6_disabled") is False:
                add("mihomo-ipv6-enabled", "mihomo config has ipv6: true while disable_ipv6 is required")
            if not parsed.get("quic_udp443_reject"):
                add("quic-not-blocked", "mihomo rules missing UDP 443 (QUIC) REJECT rule")
            if not parsed.get("stun_udp_reject"):
                add("stun-not-blocked", "mihomo rules missing UDP STUN (3478/5349/19302) REJECT rule")
            if parsed.get("google_stun_shadowed"):
                add("google-stun-shadowed", "DOMAIN-SUFFIX,google.com appears before stun.l.google.com,REJECT (or STUN reject missing)")
            if parsed.get("missing_google_pinned"):
                add("google-rules-unpinned", f"Google roots not pinned above MATCH: {parsed['missing_google_pinned']}")
            if parsed.get("cidr_before_protected"):
                add("cidr-or-keyword-before-protected", f"IP-CIDR/DOMAIN-KEYWORD appears above protected AI domains: {parsed['cidr_before_protected'][:4]}")
            if parsed.get("missing_remote_bypass"):
                add("remote-bypass-missing", f"mihomo rules missing DIRECT for remote desktop domains: {parsed['missing_remote_bypass']}")
            if parsed.get("dns_local_plain"):
                add("mihomo-dns-local-leak", "mihomo overseas dns.nameserver contains local plain DNS")
            if parsed.get("geoip_cn_no_resolve") is False:
                add("geoip-cn-missing-no-resolve", "GEOIP,CN rule is missing `no-resolve`")

    router = report.get("per_app_router") or {}
    if router.get("kind") in ("antify", "proxybridge") and router.get("state") not in ("active", "unchecked"):
        add("per-app-router-inactive", f"Per-app router '{router.get('kind')}' is not active (state={router.get('state')})")

    ts_cfg = cfg.get("tailscale") or {}
    ts = report.get("tailscale") or {}
    if ts_cfg.get("enabled", True) and ts_cfg.get("forbid_exit_node", True) and ts.get("installed"):
        if ts.get("exit_active") is True:
            add("tailscale-exit-loop", f"Tailscale Exit Node is active ({ts.get('exit_node')}); forbidden when local split proxy runs")
        elif ts.get("status_ok") is False:
            add("tailscale-status-unknown", "Tailscale is installed but status could not be verified")

    if report.get("shell_fail_open"):
        add("shell-proxy-fail-open", f"Shell rc uses `nc -z` fail-open proxy guard: {report['shell_fail_open']}")

    bp = report.get("browser_policies") or {}
    if bp.get("invalid_key_dirs"):
        add("browser-webrtc-invalid-key", f"Deprecated WebRtcIPHandlingPolicy key found in {bp['invalid_key_dirs']} (use WebRtcIPHandling)")
    if bp.get("unprotected_dirs"):
        add("browser-webrtc-unprotected", f"Public WebRTC not locked in {bp['unprotected_dirs']}")
    if bp.get("doh_not_off_dirs"):
        add("browser-doh-not-off", f"Browser DoH is not set to 'off' in {bp['doh_not_off_dirs']}")

    live = report.get("live_egress")
    if isinstance(live, dict):
        if not live.get("ok"):
            add("egress-trace-fail", f"Live egress trace failed ({live.get('error', 'unknown')})")
        elif live.get("expected_country") and live.get("country") != live.get("expected_country"):
            add("egress-country-mismatch", f"Egress country {live.get('country')} != expected {live.get('expected_country')}")
        if live.get("fail_closed_ok") is False:
            add("fail-closed-probe-leaked", "Dead-port proxy probe unexpectedly succeeded (fail-open leak)")

    return issues


def run_verify(cfg: dict, offline: bool = False, live: bool = False) -> dict:
    proxy_cfg = cfg.get("proxy") or {}
    rd_cfg = cfg.get("remote_desktop_bypass") or {}
    rd_domains = list(rd_cfg.get("domains") or []) if rd_cfg.get("enabled", True) else []
    pinned_group = str(proxy_cfg.get("pinned_group") or "AI-EGRESS")

    cfg_file = os.path.expanduser(str(proxy_cfg.get("config_path") or "~/.config/mihomo-split/config.yaml"))
    mihomo_txt = _read_text(cfg_file)
    parsed = parse_mihomo_config(mihomo_txt, rd_domains, pinned_group) if mihomo_txt else None
    mihomo_live = check_mihomo_live(cfg, parsed)

    shell_files = shell_rc_candidates()
    report = {
        "machine": (cfg.get("machine") or {}).get("name") or socket.gethostname(),
        "platform": platform.system().lower(),
        "timestamp": int(time.time()),
        "mihomo_config_path": cfg_file,
        "mihomo_config": parsed,
        "mihomo": mihomo_live,
        "tailscale": check_tailscale(),
        "per_app_router": check_per_app_router(str(proxy_cfg.get("per_app_router") or "none")),
        "shell_fail_open": check_shell_fail_open(shell_files, port=int(proxy_cfg.get("mixed_port", 7897))),
        "browser_policies": check_linux_browser_policies() if LINUX else {},
    }
    if live and not offline and proxy_cfg.get("enabled", True):
        report["live_egress"] = check_live_egress(
            int(proxy_cfg.get("mixed_port", 7897)),
            str(proxy_cfg.get("expected_country") or ""),
        )
    if isinstance(report.get("mihomo_config"), dict):
        report["mihomo_config"] = {k: v for k, v in report["mihomo_config"].items() if k != "secret"}

    issues = evaluate_issues(report, cfg)
    report["issues"] = issues
    report["blocking_count"] = sum(1 for i in issues if i["blocking"])
    report["ok"] = report["blocking_count"] == 0
    return report


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    ap = argparse.ArgumentParser(description="Read-only workstation network & anti-leak verifier.")
    ap.add_argument("--config", default=os.environ.get("WNK_CONFIG") or DEFAULT_CONFIG)
    ap.add_argument("--offline", action="store_true", help="Skip all external network probes")
    ap.add_argument("--live", action="store_true", help="Include online Cloudflare trace & fail-closed dead-port probe")
    ap.add_argument("--gate", action="store_true", help="Exit 2 if any blocking issue is present")
    ap.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    args = ap.parse_args(argv)

    cfg_path = os.path.expanduser(args.config)
    if not os.path.isfile(cfg_path):
        print(f"machine config not found: {cfg_path}", file=sys.stderr)
        return 2
    cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8-sig"))
    report = run_verify(cfg, offline=args.offline, live=args.live)
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None))
    if args.gate and not report["ok"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

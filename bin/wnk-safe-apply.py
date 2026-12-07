#!/usr/bin/env python3
"""wnk-safe-apply.py — Safe system-proxy & browser-hygiene applier with a 60s rollback fuse.

Usage:
  wnk-safe-apply.py plan [--config FILE] [--state-dir DIR]
  wnk-safe-apply.py apply [--config FILE] [--fuse 60] [--state-dir DIR]
  wnk-safe-apply.py confirm [--token TOKEN] [--state-dir DIR]
  wnk-safe-apply.py rollback [--state-dir DIR]
  wnk-safe-apply.py recover-if-expired [--state-dir DIR]
  wnk-safe-apply.py chrome-policy [--config FILE] [--peers FILE]
"""
from __future__ import annotations

import contextlib
import ipaddress
import json
import os
import re
import secrets
import shlex
import signal
import socket
import subprocess
import sys
import time

WIN = os.name == "nt"
MAC = sys.platform == "darwin"
HOME = os.path.expanduser("~")
NO_WINDOW = 0x08000000 if WIN else 0
DETACHED = (0x00000008 | 0x00000200 | NO_WINDOW) if WIN else 0
DEFAULT_CONFIG = os.path.join(HOME, ".config", "workstation-net-kit", "machine.json")
DEFAULT_STATE = os.path.join(HOME, ".cache", "workstation-net-kit", "net-fuse")

REMOTE_DESKTOP_PRESETS: dict[str, tuple[str, ...]] = {
    "sunlogin": (".oray.com", ".oray.net", ".awesun.com", ".sunlogin.net"),
    "todesk": (".todesk.com", ".todesk.net"),
    "rustdesk": (".rustdesk.com",),
    "none": (),
}


def load_machine_config(path: str | None = None) -> dict:
    p = os.path.expanduser(path or os.environ.get("WNK_CONFIG") or DEFAULT_CONFIG)
    if not os.path.isfile(p):
        raise FileNotFoundError(f"machine config not found: {p} (run `wnk init` or pass --config)")
    with open(p, encoding="utf-8-sig") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("machine config must be a JSON object")
    return data


def run_cmd(argv: list[str], timeout: float = 3.0) -> tuple[int, str, str]:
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
    except subprocess.TimeoutExpired:
        return 124, "", "TimeoutExpired"
    except OSError as exc:
        return 127, "", type(exc).__name__


def _refresh_wininet_proxy() -> None:
    """Notify running WinINet apps (browsers/system) that proxy registry settings changed."""
    if not WIN:
        return
    with contextlib.suppress(Exception):
        import ctypes
        wininet = ctypes.windll.wininet
        # INTERNET_OPTION_SETTINGS_CHANGED (39) + INTERNET_OPTION_REFRESH (37)
        wininet.InternetSetOptionW(0, 39, 0, 0)
        wininet.InternetSetOptionW(0, 37, 0, 0)


def port_listening(host: str = "127.0.0.1", port: int = 7897, timeout: float = 1.5) -> bool:
    if os.environ.get("WNK_SKIP_PORT_CHECK") == "1":
        return True
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _pid_alive(pid: int | None) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if WIN:
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return k32.GetLastError() == 5
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok and code.value == 259)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                if fh.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return False
        except (OSError, IndexError):
            pass
    return True


def _conn_id() -> str:
    override = os.environ.get("WNK_CONN_ID", "").strip()
    if override:
        return override
    ssh = os.environ.get("SSH_CONNECTION", "").strip()
    if ssh:
        return ssh
    sess = os.environ.get("TERM_SESSION_ID") or os.environ.get("WT_SESSION")
    if not sess:
        if hasattr(os, "getsid"):
            try:
                sess = str(os.getsid(0))
            except OSError:
                sess = str(os.getppid())
        else:
            sess = str(os.getppid())
    return f"local:{sess}"


@contextlib.contextmanager
def _reclaim_gate(state_dir: str):
    gf = open(os.path.join(state_dir, "tx.reclaim.lck"), "a+", encoding="utf-8")
    try:
        if WIN:
            import msvcrt
            gf.seek(0)
            msvcrt.locking(gf.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(gf.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        with contextlib.suppress(OSError):
            if WIN:
                import msvcrt
                gf.seek(0)
                msvcrt.locking(gf.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(gf.fileno(), fcntl.LOCK_UN)
        gf.close()


def _clean_lock_dir(lock_dir: str) -> None:
    with contextlib.suppress(OSError):
        for fn in os.listdir(lock_dir):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(lock_dir, fn))
        os.rmdir(lock_dir)


@contextlib.contextmanager
def tx_lock(state_dir: str, timeout: float = 10.0, stale: float = 300.0):
    os.makedirs(state_dir, exist_ok=True)
    lock_dir = os.path.join(state_dir, "tx.lock")
    owner_f = os.path.join(lock_dir, "owner.json")
    my_tok = secrets.token_hex(6)
    deadline = time.time() + timeout
    acquired = False
    while time.time() < deadline:
        try:
            os.mkdir(lock_dir)
            tmp = f"{owner_f}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"pid": os.getpid(), "at": time.time(), "tok": my_tok}, fh)
            os.replace(tmp, owner_f)
            acquired = True
            break
        except FileExistsError:
            with _reclaim_gate(state_dir):
                now = time.time()
                reclaim = False
                try:
                    with open(owner_f, encoding="utf-8") as fh:
                        ow = json.load(fh)
                    reclaim = (not _pid_alive(ow.get("pid"))) or (now - float(ow.get("at") or 0) > max(stale, 300.0))
                except (OSError, ValueError):
                    with contextlib.suppress(OSError):
                        reclaim = os.path.isdir(lock_dir) and (now - os.path.getmtime(lock_dir)) > 2.0
                if reclaim:
                    _clean_lock_dir(lock_dir)
                    continue
            time.sleep(0.05)
        except OSError:
            time.sleep(0.05)
    if not acquired:
        raise RuntimeError("Could not acquire net-fuse transaction lock (another apply is in progress)")
    try:
        yield
    finally:
        with _reclaim_gate(state_dir):
            # Default False prevents a stale holder from deleting a newly-created lock whose owner.json is not yet written.
            still_mine = False
            with contextlib.suppress(OSError, ValueError):
                with open(owner_f, encoding="utf-8") as fh:
                    still_mine = json.load(fh).get("tok") == my_tok
            if still_mine:
                _clean_lock_dir(lock_dir)


def required_remote_domains(cfg: dict) -> list[str]:
    rd = cfg.get("remote_desktop_bypass") or {}
    if not rd.get("enabled", True):
        return []
    preset = str(rd.get("preset") or "sunlogin").lower()
    preset_doms = list(REMOTE_DESKTOP_PRESETS.get(preset, ()))
    explicit = [str(d).strip() for d in (rd.get("domains") or []) if str(d).strip()]
    if not explicit:
        return preset_doms
    if preset in REMOTE_DESKTOP_PRESETS and preset != "none":
        norm_explicit = {d.lstrip(".").lower() for d in explicit}
        missing = [req for req in preset_doms if req.lstrip(".").lower() not in norm_explicit]
        if missing:
            raise RuntimeError(
                f"Safety trip: remote_desktop_bypass preset '{preset}' is missing required domains {missing}"
            )
    return explicit


def bypass_entries(cfg: dict) -> list[str]:
    req = required_remote_domains(cfg)
    direct = [str(x).strip() for x in (cfg.get("direct_bypass") or []) if str(x).strip()]
    out: list[str] = []
    for item in req + direct:
        entry = ("*" + item) if item.startswith(".") else item
        if entry not in out:
            out.append(entry)
    return out


def verify_required_bypass_text(txt: str, required: list[str]) -> bool:
    if not required:
        return True
    low = (txt or "").lower()
    return all(d.lstrip(".").lower() in low for d in required)


def cidr_to_wininet_wildcards(cidr: str) -> tuple[str, ...]:
    """Expand IPv4 CIDR strictly into WinINet wildcard tokens without widening the subnet."""
    net = ipaddress.ip_network(cidr, strict=False)
    if net.version != 4:
        return ()
    p, b = net.prefixlen, net.network_address.packed
    if p == 24:
        return (f"{b[0]}.{b[1]}.{b[2]}.*",)
    if p == 16:
        return (f"{b[0]}.{b[1]}.*",)
    if p == 8:
        return (f"{b[0]}.*",)
    if 16 < p < 24:
        return tuple(f"{b[0]}.{b[1]}.{b[2] + i}.*" for i in range(1 << (24 - p)))
    if 8 < p < 16:
        return tuple(f"{b[0]}.{b[1] + i}.*" for i in range(1 << (16 - p)))
    if 25 <= p <= 32:
        return tuple(str(h) for h in net)
    raise ValueError(f"Unsupported CIDR prefix for WinINet wildcard expansion: {cidr}")


def win_bypass_entries(cfg: dict) -> list[str]:
    out: list[str] = []
    for item in bypass_entries(cfg):
        expanded = cidr_to_wininet_wildcards(item) if "/" in item else (item,)
        for token in expanded:
            if token not in out:
                out.append(token)
    if "<local>" not in out:
        out.append("<local>")
    return out


def mac_target_services(runner=run_cmd) -> list[str]:
    rc, out, _ = runner(["networksetup", "-listallnetworkservices"])
    enabled = [
        ln.strip()
        for ln in (out.splitlines()[1:] if rc == 0 else [])
        if ln.strip() and not ln.strip().startswith("*")
    ]
    if not enabled:
        return ["Ethernet"]
    primary = None
    rc_r, out_r, _ = runner(["route", "-n", "get", "default"])
    dev_m = re.search(r"(?m)^\s*interface:\s*(\S+)", out_r or "") if rc_r == 0 else None
    if dev_m:
        dev = dev_m.group(1).strip()
        rc_o, out_o, _ = runner(["networksetup", "-listnetworkserviceorder"])
        if rc_o == 0:
            cur_svc = None
            for ln in out_o.splitlines():
                m_svc = re.match(r"^\(\d+\)\s+(.+)$", ln.strip())
                if m_svc:
                    cur_svc = m_svc.group(1).strip()
                elif cur_svc and f"Device: {dev})" in ln and cur_svc in enabled:
                    primary = cur_svc
                    break
    chosen = [primary] if primary else []
    for cand in ("Ethernet", "Wi-Fi", "USB 10/100/1000 LAN", "Thunderbolt Ethernet"):
        if cand in enabled and cand not in chosen and (cand in ("Ethernet", "Wi-Fi") or not chosen):
            chosen.append(cand)
    return chosen or [enabled[0]]


def build_chrome_hygiene_policy(cfg: dict, peers_file: str | None = None) -> dict:
    hyg = cfg.get("browser_hygiene") or {}
    webrtc = str(hyg.get("webrtc_policy") or "disable_non_proxied_udp")
    doh = str(hyg.get("doh_mode") or "off")
    allow_local = bool(hyg.get("allow_local_webrtc", True))
    policy: dict = {
        "WebRtcIPHandling": webrtc,
        "DnsOverHttpsMode": doh,
        "NetworkPredictionOptions": 2,
    }
    if not allow_local:
        return policy

    origins = ["localhost", "[*.]localhost", "[*.]local", "127.0.0.1", "[::1]"]
    allowed_lan_nets = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
    )
    cgnat = ipaddress.ip_network("100.64.0.0/10")
    pf = peers_file or ((cfg.get("mesh") or {}).get("peers_file") if (cfg.get("mesh") or {}).get("enabled") else None)
    if pf:
        pf_path = os.path.expanduser(pf)
        if os.path.isfile(pf_path):
            with contextlib.suppress(OSError):
                with open(pf_path, encoding="utf-8-sig", errors="replace") as pfh:
                    for raw in pfh:
                        s = raw.split("#", 1)[0].strip()
                        if not s:
                            continue
                        parts = s.split()
                        hn = parts[0].lower()
                        if re.fullmatch(r"[a-z0-9][a-z0-9-]*", hn) and any(c.isalpha() for c in hn) and not re.fullmatch(r"0x[0-9a-f]+", hn):
                            if hn not in origins:
                                origins.append(hn)
                        if len(parts) >= 2:
                            with contextlib.suppress(ValueError):
                                ip = ipaddress.ip_address(parts[1])
                                if ip.version == 4 and any(ip in net for net in allowed_lan_nets) and str(ip) not in origins:
                                    origins.append(str(ip))
                        for tok in parts[2:]:
                            if tok.startswith("ts="):
                                with contextlib.suppress(ValueError):
                                    tip = ipaddress.ip_address(tok[3:])
                                    if tip.version == 4 and (tip in cgnat or any(tip in net for net in allowed_lan_nets)) and str(tip) not in origins:
                                        origins.append(str(tip))
    urls = [f"{scheme}://{host}:*" for host in origins for scheme in ("http", "https")]
    policy["WebRtcIPHandlingUrl"] = [{"url": u, "handling": "default"} for u in urls]
    policy["WebRtcLocalIpsAllowedUrls"] = urls
    return policy


def build_plan(cfg: dict, state_dir: str, plat: str | None = None, runner=run_cmd) -> dict:
    plat = plat or sys.platform
    req = required_remote_domains(cfg)
    byp = bypass_entries(cfg)
    proxy_cfg = cfg.get("proxy") or {}
    port = str(int(proxy_cfg.get("mixed_port", 7897)))
    hyg = cfg.get("browser_hygiene") or {}
    webrtc = str(hyg.get("webrtc_policy") or "disable_non_proxied_udp")
    doh = str(hyg.get("doh_mode") or "off")
    actions: list[dict] = []
    if plat == "darwin":
        for svc in mac_target_services(runner=runner):
            actions.append({
                "kind": "mac_sysproxy",
                "service": svc,
                "host": "127.0.0.1",
                "port": port,
                "bypass": byp,
                "required_bypass": req,
            })
        actions.append({"kind": "mac_browser_policy", "webrtc": webrtc, "doh": doh})
    elif plat.startswith("win"):
        actions.append({
            "kind": "win_sysproxy",
            "server": f"127.0.0.1:{port}",
            "bypass": ";".join(win_bypass_entries(cfg)),
            "required_bypass": req,
        })
        actions.append({"kind": "win_browser_policy", "webrtc": webrtc, "doh": doh})
    return {
        "platform": plat,
        "remote_bypass_required": req,
        "state_dir": state_dir,
        "actions": actions,
    }


def _parse_mac_proxy(txt: str) -> tuple[bool, str, str]:
    sv = re.search(r"(?m)^Server:\s*(\S*)", txt or "")
    pt = re.search(r"(?m)^Port:\s*(\d+)", txt or "")
    return "Enabled: Yes" in (txt or ""), (sv.group(1).strip() if sv else ""), (pt.group(1).strip() if pt else "0")


def _parse_win_reg_sz(raw: str, name: str) -> str | None:
    m = re.search(rf"(?m)^\s*{re.escape(name)}\s+REG_SZ\s+(.*)$", raw or "")
    return m.group(1).strip() if m else None


def _parse_win_reg_dword(raw: str, name: str) -> int | None:
    m = re.search(rf"(?m)^\s*{re.escape(name)}\s+REG_DWORD\s+0x([0-9a-fA-F]+)", raw or "")
    return int(m.group(1), 16) if m else None


def snapshot_current(plan: dict, runner=run_cmd) -> dict:
    snap = {"created_at": time.time(), "items": []}
    for act in plan["actions"]:
        k = act["kind"]
        if k == "mac_sysproxy":
            svc = act["service"]
            _, w, _ = runner(["networksetup", "-getwebproxy", svc])
            _, sw, _ = runner(["networksetup", "-getsecurewebproxy", svc])
            _, bp, _ = runner(["networksetup", "-getproxybypassdomains", svc])
            w_on, w_host, w_port = _parse_mac_proxy(w)
            s_on, s_host, s_port = _parse_mac_proxy(sw)
            byp = [ln.strip() for ln in bp.splitlines() if ln.strip() and "There aren't any" not in ln]
            snap["items"].append({
                "kind": k, "service": svc,
                "web_on": w_on, "web_host": w_host, "web_port": w_port,
                "sec_on": s_on, "sec_host": s_host, "sec_port": s_port,
                "bypass": byp,
            })
        elif k == "mac_browser_policy":
            prev = {}
            for dom in ("com.google.Chrome", "com.microsoft.Edge"):
                rc1, v1, _ = runner(["defaults", "read", dom, "WebRtcIPHandling"])
                rc2, v2, _ = runner(["defaults", "read", dom, "DnsOverHttpsMode"])
                prev[dom] = {"webrtc": v1 if rc1 == 0 else None, "doh": v2 if rc2 == 0 else None}
            snap["items"].append({"kind": k, "prev": prev})
        elif k == "win_sysproxy":
            key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            _, out, _ = runner(["reg", "query", key])
            snap["items"].append({
                "kind": k, "key": key,
                "enable": _parse_win_reg_dword(out, "ProxyEnable"),
                "server": _parse_win_reg_sz(out, "ProxyServer"),
                "override": _parse_win_reg_sz(out, "ProxyOverride"),
            })
        elif k == "win_browser_policy":
            prev = {}
            for key in (r"HKCU\Software\Policies\Google\Chrome", r"HKCU\Software\Policies\Microsoft\Edge"):
                rc1, v1, _ = runner(["reg", "query", key, "/v", "WebRtcIPHandling"])
                rc2, v2, _ = runner(["reg", "query", key, "/v", "DnsOverHttpsMode"])
                prev[key] = {
                    "webrtc": _parse_win_reg_sz(v1, "WebRtcIPHandling") if rc1 == 0 else None,
                    "doh": _parse_win_reg_sz(v2, "DnsOverHttpsMode") if rc2 == 0 else None,
                }
            snap["items"].append({"kind": k, "prev": prev})
    return snap


def apply_actions(plan: dict, deadline: float | None = None, runner=run_cmd) -> None:
    def must(argv: list[str], what: str) -> str:
        if deadline is not None and time.time() >= deadline - 1.0:
            raise RuntimeError("Approaching fuse deadline mid-apply; aborting and rolling back")
        rc, out, err = runner(argv)
        if rc != 0:
            raise RuntimeError(f"{what} failed (rc={rc}): {(err or out)[:160]}")
        return out

    touched_win_sysproxy = False
    for act in plan["actions"]:
        k = act["kind"]
        if k == "mac_sysproxy":
            if not port_listening(act["host"], int(act["port"])):
                raise RuntimeError(f"Local proxy {act['host']}:{act['port']} is not listening; refusing to enable macOS proxy")
            svc = act["service"]
            byp_args = act["bypass"] if act["bypass"] else ["Empty"]
            must(["networksetup", "-setproxybypassdomains", svc, *byp_args], "write macOS bypass list")
            readback = must(["networksetup", "-getproxybypassdomains", svc], "read back macOS bypass list")
            if not verify_required_bypass_text(readback, act.get("required_bypass") or []):
                raise RuntimeError("macOS bypass read-back missing required remote-desktop domains; aborting")
            must(["networksetup", "-setwebproxy", svc, act["host"], act["port"]], "set macOS HTTP proxy")
            must(["networksetup", "-setsecurewebproxy", svc, act["host"], act["port"]], "set macOS HTTPS proxy")
            must(["networksetup", "-setwebproxystate", svc, "on"], "enable macOS HTTP proxy")
            must(["networksetup", "-setsecurewebproxystate", svc, "on"], "enable macOS HTTPS proxy")
        elif k == "mac_browser_policy":
            for dom in ("com.google.Chrome", "com.microsoft.Edge"):
                must(["defaults", "write", dom, "WebRtcIPHandling", "-string", act["webrtc"]], f"write {dom} WebRtcIPHandling")
                must(["defaults", "write", dom, "DnsOverHttpsMode", "-string", act["doh"]], f"write {dom} DnsOverHttpsMode")
        elif k == "win_sysproxy":
            host, port = act["server"].rsplit(":", 1)
            if not port_listening(host, int(port)):
                raise RuntimeError(f"Local proxy {act['server']} is not listening; refusing to enable Windows proxy")
            key = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            must(["reg", "add", key, "/v", "ProxyOverride", "/t", "REG_SZ", "/d", act["bypass"], "/f"], "write Windows ProxyOverride")
            readback = must(["reg", "query", key, "/v", "ProxyOverride"], "read back Windows ProxyOverride")
            if not verify_required_bypass_text(readback, act.get("required_bypass") or []):
                raise RuntimeError("Windows ProxyOverride read-back missing required remote-desktop domains; aborting")
            must(["reg", "add", key, "/v", "ProxyServer", "/t", "REG_SZ", "/d", act["server"], "/f"], "write Windows ProxyServer")
            must(["reg", "add", key, "/v", "ProxyEnable", "/t", "REG_DWORD", "/d", "1", "/f"], "enable Windows ProxyEnable")
            touched_win_sysproxy = True
        elif k == "win_browser_policy":
            for key in (r"HKCU\Software\Policies\Google\Chrome", r"HKCU\Software\Policies\Microsoft\Edge"):
                must(["reg", "add", key, "/v", "WebRtcIPHandling", "/t", "REG_SZ", "/d", act["webrtc"], "/f"], f"write {key} WebRtcIPHandling")
                must(["reg", "add", key, "/v", "DnsOverHttpsMode", "/t", "REG_SZ", "/d", act["doh"], "/f"], f"write {key} DnsOverHttpsMode")

    if touched_win_sysproxy:
        _refresh_wininet_proxy()


def restore_snapshot(snap: dict, runner=run_cmd) -> list[str]:
    errs: list[str] = []
    touched_win_sysproxy = False

    def try_run(argv: list[str], what: str, ignore_missing: bool = False) -> None:
        try:
            rc, out, err = runner(argv)
        except Exception as exc:
            errs.append(f"{what} ({type(exc).__name__}): {str(exc)[:120]}")
            return
        if rc != 0 and not (ignore_missing and rc not in (124, 127)):
            errs.append(f"{what} (rc={rc}): {(err or out)[:120]}")

    for item in snap.get("items") or []:
        k = item["kind"]
        if k == "mac_sysproxy":
            svc = item["service"]
            byp = item.get("bypass") or []
            try_run(["networksetup", "-setproxybypassdomains", svc, *(byp if byp else ["Empty"])], "restore macOS bypass")
            if item.get("web_host") and item.get("web_port") and item["web_port"] != "0":
                try_run(["networksetup", "-setwebproxy", svc, item["web_host"], str(item["web_port"])], "restore macOS HTTP host")
            if item.get("sec_host") and item.get("sec_port") and item["sec_port"] != "0":
                try_run(["networksetup", "-setsecurewebproxy", svc, item["sec_host"], str(item["sec_port"])], "restore macOS HTTPS host")
            try_run(["networksetup", "-setwebproxystate", svc, "on" if item.get("web_on") else "off"], "restore macOS HTTP state")
            try_run(["networksetup", "-setsecurewebproxystate", svc, "on" if item.get("sec_on") else "off"], "restore macOS HTTPS state")
        elif k == "mac_browser_policy":
            for dom, pv in (item.get("prev") or {}).items():
                if pv.get("webrtc") is None:
                    try_run(["defaults", "delete", dom, "WebRtcIPHandling"], f"delete {dom} WebRtcIPHandling", ignore_missing=True)
                else:
                    try_run(["defaults", "write", dom, "WebRtcIPHandling", "-string", pv["webrtc"]], f"restore {dom} WebRtcIPHandling")
                if pv.get("doh") is None:
                    try_run(["defaults", "delete", dom, "DnsOverHttpsMode"], f"delete {dom} DnsOverHttpsMode", ignore_missing=True)
                else:
                    try_run(["defaults", "write", dom, "DnsOverHttpsMode", "-string", pv["doh"]], f"restore {dom} DnsOverHttpsMode")
        elif k == "win_sysproxy":
            key = item.get("key") or r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            if item.get("override") is None:
                try_run(["reg", "delete", key, "/v", "ProxyOverride", "/f"], "delete Windows ProxyOverride", ignore_missing=True)
            else:
                try_run(["reg", "add", key, "/v", "ProxyOverride", "/t", "REG_SZ", "/d", item["override"], "/f"], "restore Windows ProxyOverride")
            if item.get("server") is None:
                try_run(["reg", "delete", key, "/v", "ProxyServer", "/f"], "delete Windows ProxyServer", ignore_missing=True)
            else:
                try_run(["reg", "add", key, "/v", "ProxyServer", "/t", "REG_SZ", "/d", item["server"], "/f"], "restore Windows ProxyServer")
            try_run(["reg", "add", key, "/v", "ProxyEnable", "/t", "REG_DWORD", "/d", "1" if item.get("enable") == 1 else "0", "/f"], "restore Windows ProxyEnable")
            touched_win_sysproxy = True
        elif k == "win_browser_policy":
            for key, pv in (item.get("prev") or {}).items():
                if pv.get("webrtc") is None:
                    try_run(["reg", "delete", key, "/v", "WebRtcIPHandling", "/f"], f"delete {key} WebRtcIPHandling", ignore_missing=True)
                else:
                    try_run(["reg", "add", key, "/v", "WebRtcIPHandling", "/t", "REG_SZ", "/d", pv["webrtc"], "/f"], f"restore {key} WebRtcIPHandling")
                if pv.get("doh") is None:
                    try_run(["reg", "delete", key, "/v", "DnsOverHttpsMode", "/f"], f"delete {key} DnsOverHttpsMode", ignore_missing=True)
                else:
                    try_run(["reg", "add", key, "/v", "DnsOverHttpsMode", "/t", "REG_SZ", "/d", pv["doh"], "/f"], f"restore {key} DnsOverHttpsMode")

    if touched_win_sysproxy:
        _refresh_wininet_proxy()
    return errs


def atomic_write_json(path: str, obj: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    if not WIN:
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _do_rollback(state_dir: str, st: dict | None = None, reason: str = "", runner=run_cmd) -> tuple[bool, list[str]]:
    state_f = os.path.join(state_dir, "fuse.json")
    snap_f = os.path.join(state_dir, "snapshot.json")
    err_f = os.path.join(state_dir, "fuse-error.json")
    st = dict(st or {})
    if reason:
        st["reason"] = reason
    if not os.path.isfile(snap_f):
        errs = ["snapshot.json not found; cannot restore"]
    else:
        try:
            with open(snap_f, encoding="utf-8") as sf:
                snap = json.load(sf)
        except (OSError, ValueError) as exc:
            errs = [f"failed to read snapshot.json: {exc}"]
        else:
            errs = restore_snapshot(snap, runner=runner)
    if not errs:
        st["status"] = "rolled_back"
        st["rolled_back_at"] = time.time()
        st.pop("errors", None)
        with contextlib.suppress(OSError):
            os.remove(err_f)
        atomic_write_json(state_f, st)
        return True, []
    st["status"] = "rollback_failed"
    st["failed_at"] = time.time()
    st["errors"] = errs
    atomic_write_json(state_f, st)
    atomic_write_json(err_f, {"errors": errs, "reason": reason, "at": st["failed_at"]})
    return False, errs


def watch_fuse(state_dir: str, token: str, deadline: float) -> int:
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    state_f = os.path.join(state_dir, "fuse.json")
    ready_f = os.path.join(state_dir, f"ready.{token}")
    atomic_write_json(ready_f, {"pid": os.getpid(), "at": time.time()})
    while time.time() < deadline:
        try:
            with open(state_f, encoding="utf-8") as fh:
                st = json.load(fh)
            if st.get("token") != token or st.get("status") != "armed":
                return 0
        except (OSError, ValueError):
            pass
        time.sleep(min(0.25, max(0.05, deadline - time.time())))
    try:
        with tx_lock(state_dir, timeout=15.0):
            st = {"token": token, "status": "armed"}
            with contextlib.suppress(OSError, ValueError):
                with open(state_f, encoding="utf-8") as fh:
                    st = json.load(fh)
            if st.get("token") != token or st.get("status") != "armed":
                return 0
            _do_rollback(state_dir, st, reason="fuse_expired")
    except Exception as exc:
        atomic_write_json(os.path.join(state_dir, "fuse-error.json"), {"error": str(exc), "at": time.time()})
    return 0


def spawn_watcher_and_wait_ready(state_dir: str, token: str, deadline: float) -> int:
    ready_f = os.path.join(state_dir, f"ready.{token}")
    with contextlib.suppress(OSError):
        os.remove(ready_f)
    kw = {"creationflags": DETACHED} if WIN else {"start_new_session": True}
    proc = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "_watch", state_dir, token, str(deadline)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw,
    )
    wait_until = time.time() + 3.0
    while time.time() < wait_until:
        if os.path.isfile(ready_f):
            with contextlib.suppress(OSError):
                os.remove(ready_f)
            return proc.pid
        time.sleep(0.03)
    with contextlib.suppress(OSError):
        proc.kill()
    raise RuntimeError("Rollback watcher failed to signal readiness; aborting network apply")


def _format_confirm_cmd(token: str, state_dir: str) -> str:
    py = sys.executable or "python3"
    script = os.path.abspath(__file__)
    if WIN:
        return f'"{py}" "{script}" confirm --token {token} --state-dir "{state_dir}"'
    return f"{shlex.quote(py)} {shlex.quote(script)} confirm --token {shlex.quote(token)} --state-dir {shlex.quote(state_dir)}"


def _pop_opt(argv: list[str], flag: str, default=None):
    val = default
    out: list[str] = []
    i = 0
    prefix = flag + "="
    while i < len(argv):
        tok = argv[i]
        if tok == flag:
            if i + 1 >= len(argv):
                raise ValueError(f"missing value for option {flag}")
            val = argv[i + 1]
            i += 2
        elif tok.startswith(prefix):
            val = tok[len(prefix):]
            i += 1
        else:
            out.append(tok)
            i += 1
    return val, out


def main(argv: list[str] | None = None, runner=run_cmd, plat: str | None = None, spawn_watcher=spawn_watcher_and_wait_ready) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            with contextlib.suppress(OSError, ValueError):
                stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["_watch"] and len(argv) == 4:
        return watch_fuse(argv[1], argv[2], float(argv[3]))

    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0

    try:
        cfg_path, argv = _pop_opt(argv, "--config", None)
        peers_path, argv = _pop_opt(argv, "--peers", None)
        state_dir, argv = _pop_opt(argv, "--state-dir", DEFAULT_STATE)
        fuse_raw, argv = _pop_opt(argv, "--fuse", "60")
        want_token, argv = _pop_opt(argv, "--token", None)
        fuse_secs = float(fuse_raw)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    state_dir = os.path.expanduser(state_dir)
    cmd = argv[0] if argv else "plan"
    if cmd not in ("plan", "chrome-policy", "apply", "confirm", "rollback", "recover-if-expired"):
        print(__doc__.strip(), file=sys.stderr)
        return 2

    state_f = os.path.join(state_dir, "fuse.json")
    snap_f = os.path.join(state_dir, "snapshot.json")

    cfg = load_machine_config(cfg_path) if cmd in ("plan", "chrome-policy", "apply") else {}

    if cmd == "chrome-policy":
        print(json.dumps(build_chrome_hygiene_policy(cfg, peers_file=peers_path), ensure_ascii=False, indent=2))
        return 0

    if cmd == "plan":
        plan = build_plan(cfg, state_dir, plat=plat, runner=runner)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    if cmd == "apply":
        plan = build_plan(cfg, state_dir, plat=plat, runner=runner)
        if not plan["actions"]:
            print(json.dumps({
                "ok": True,
                "status": "noop",
                "platform": plan["platform"],
                "message": (
                    "Linux has no OS-wide GUI proxy toggle here: deploy rendered proxy-env.sh to shell rc / "
                    "/etc/environment and install `wnk chrome-policy` into /etc/opt/chrome/policies/managed & "
                    "/etc/chromium/policies/managed."
                ),
            }, ensure_ascii=False))
            return 0

    with tx_lock(state_dir):
        if cmd == "apply":
            if os.path.exists(state_f):
                try:
                    with open(state_f, encoding="utf-8") as fh:
                        cur = json.load(fh)
                except (OSError, ValueError):
                    print("Refusing apply: fuse.json is corrupted; run rollback first to preserve snapshot.json.", file=sys.stderr)
                    return 2
                if cur.get("status") in ("armed", "rollback_failed"):
                    print(f"Refusing apply: current fuse status is '{cur.get('status')}'; confirm or rollback first.", file=sys.stderr)
                    return 2
            snap = snapshot_current(plan, runner=runner)
            token = secrets.token_hex(8)
            deadline = time.time() + fuse_secs
            fuse_st = {
                "token": token,
                "status": "armed",
                "armed_at": time.time(),
                "deadline": deadline,
                "fuse_secs": fuse_secs,
                "host": socket.gethostname(),
                "apply_conn": _conn_id(),
                "watcher_pid": None,
            }
            atomic_write_json(snap_f, snap)
            atomic_write_json(state_f, fuse_st)
            try:
                fuse_st["watcher_pid"] = spawn_watcher(state_dir, token, deadline)
                atomic_write_json(state_f, fuse_st)
                apply_actions(plan, deadline=deadline, runner=runner)
            except Exception as exc:
                ok, errs = _do_rollback(state_dir, fuse_st, reason=str(exc), runner=runner)
                if ok:
                    print(f"Apply failed and rolled back cleanly: {exc}", file=sys.stderr)
                else:
                    print(f"Apply failed AND rollback had errors: {exc}; {'; '.join(errs)}", file=sys.stderr)
                return 1
            print(json.dumps({
                "ok": True,
                "status": "armed",
                "token": token,
                "fuse_secs": fuse_secs,
                "deadline": round(deadline, 2),
                "confirm_cmd": _format_confirm_cmd(token, state_dir),
            }, ensure_ascii=False))
            return 0

        if cmd == "confirm":
            if not os.path.isfile(state_f):
                print("No pending fuse transaction to confirm.", file=sys.stderr)
                return 1
            with open(state_f, encoding="utf-8") as fh:
                st = json.load(fh)
            if want_token and st.get("token") != want_token:
                print(f"Token mismatch (got {want_token}, expected {st.get('token')}).", file=sys.stderr)
                return 2
            if st.get("status") != "armed":
                print(f"Cannot confirm: current status is '{st.get('status')}' (expected 'armed').", file=sys.stderr)
                return 2
            if time.time() >= float(st.get("deadline") or 0):
                ok, _ = _do_rollback(state_dir, st, reason="confirm_after_deadline", runner=runner)
                print("Fuse already expired; rolled back." if ok else "Fuse expired and rollback failed.", file=sys.stderr)
                return 2
            apply_conn = st.get("apply_conn") or ""
            if not apply_conn or _conn_id() == apply_conn:
                msg = (
                    "Refusing confirm from the same SSH connection; open a fresh SSH connection to prove reachability."
                    if not apply_conn.startswith("local:")
                    else "Refusing confirm from the same terminal session; open a new terminal window and run confirm."
                )
                print(msg, file=sys.stderr)
                return 2
            st["status"] = "confirmed"
            st["confirmed_at"] = time.time()
            atomic_write_json(state_f, st)
            print(json.dumps({"ok": True, "status": "confirmed", "token": st.get("token")}, ensure_ascii=False))
            return 0

        if cmd == "rollback":
            if not os.path.isfile(snap_f):
                print("snapshot.json not found; cannot rollback.", file=sys.stderr)
                return 1
            st = {}
            if os.path.isfile(state_f):
                with contextlib.suppress(OSError, ValueError):
                    with open(state_f, encoding="utf-8") as fh:
                        st = json.load(fh)
            ok, errs = _do_rollback(state_dir, st, reason="manual_rollback", runner=runner)
            if not ok:
                print(f"Rollback had errors: {'; '.join(errs)}", file=sys.stderr)
                return 1
            print(json.dumps({"ok": True, "status": "rolled_back"}, ensure_ascii=False))
            return 0

        if cmd == "recover-if-expired":
            if not os.path.isfile(state_f):
                print(json.dumps({"ok": True, "action": "noop", "status": None}, ensure_ascii=False))
                return 0
            try:
                with open(state_f, encoding="utf-8") as fh:
                    st = json.load(fh)
            except (OSError, ValueError):
                st = {"status": "rollback_failed"}
            status = st.get("status")
            reason = None
            if status == "rollback_failed":
                reason = "retry_rollback_failed"
            elif status == "armed":
                if time.time() >= float(st.get("deadline") or 0):
                    reason = "expired"
                elif not _pid_alive(st.get("watcher_pid")):
                    reason = "watcher_dead"
            if not reason:
                print(json.dumps({"ok": True, "action": "noop", "status": status}, ensure_ascii=False))
                return 0
            ok, errs = _do_rollback(state_dir, st, reason=reason, runner=runner)
            if not ok:
                print(f"Recovery rollback failed: {'; '.join(errs)}", file=sys.stderr)
                return 1
            print(json.dumps({"ok": True, "action": "rolled_back", "status": "rolled_back", "reason": reason}, ensure_ascii=False))
            return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())

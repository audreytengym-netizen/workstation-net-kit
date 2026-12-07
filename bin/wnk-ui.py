#!/usr/bin/env python3
"""wnk-ui.py — Local loopback anime-tactical dashboard for workstation-net-kit (stdlib only).

Binds STRICTLY to 127.0.0.1 (works 100% offline with zero external CDN requests).
Read-only and secret-safe: strips controller secrets, proxy credentials, and fuse confirm tokens
before sending any JSON to the browser.

Usage:
  wnk-ui.py [--port 8788] [--config FILE] [--state-dir DIR] [--open]
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
import platform
import socket
import sys
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
UI_DIR = REPO_ROOT / "ui"
DEFAULT_CONFIG = os.path.join(os.path.expanduser("~"), ".config", "workstation-net-kit", "machine.json")
DEFAULT_STATE = os.path.join(os.path.expanduser("~"), ".cache", "workstation-net-kit", "net-fuse")

STATIC_ALLOWLIST: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def _load_sibling(name: str, filename: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _sanitize_cfg(cfg: dict) -> dict:
    clean = copy.deepcopy(cfg)
    proxy = clean.get("proxy")
    if isinstance(proxy, dict) and proxy.get("controller_secret"):
        proxy["controller_secret"] = "***REDACTED***"
    return clean


def read_fuse_summary(state_dir: str) -> dict:
    """Read net-fuse status without EVER exposing the confirm token to browser clients."""
    state_f = Path(state_dir).expanduser() / "fuse.json"
    if not state_f.is_file():
        return {"status": "idle", "remaining_sec": 0, "reason": None, "errors": []}
    try:
        st = json.loads(state_f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"status": "corrupted", "remaining_sec": 0, "reason": "fuse.json unreadable", "errors": []}
    status = str(st.get("status") or "idle")
    deadline = float(st.get("deadline") or 0)
    rem = max(0, int(round(deadline - time.time()))) if status == "armed" else 0
    return {
        "status": status,
        "remaining_sec": rem,
        "fuse_secs": st.get("fuse_secs"),
        "reason": st.get("reason"),
        "errors": list(st.get("errors") or [])[:5],
    }


def read_peers_summary(cfg: dict) -> dict:
    mesh = cfg.get("mesh") or {}
    if not mesh.get("enabled"):
        return {"enabled": False, "count": 0, "peers": []}
    pf = os.path.expanduser(str(mesh.get("peers_file") or "~/.config/workstation-net-kit/peers.conf"))
    if not os.path.isfile(pf):
        return {"enabled": True, "count": 0, "peers": [], "missing_file": pf}
    mesh_mod = _load_sibling("wnk_mesh", "wnk-mesh.py")
    try:
        peers = mesh_mod.parse_peers(Path(pf).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        return {"enabled": True, "count": 0, "peers": [], "error": str(exc)}
    return {
        "enabled": True,
        "count": len(peers),
        "peers": [
            {"name": p.name, "lan_ip": p.lan_ip, "ts_ip": p.ts_ip, "port": p.port, "shell": p.shell}
            for p in peers
        ],
    }


def build_status_payload(config_path: str, state_dir: str, live: bool = False) -> dict:
    cfg_p = Path(config_path).expanduser()
    fuse = read_fuse_summary(state_dir)
    if not cfg_p.is_file():
        return {
            "configured": False,
            "config_path": str(cfg_p),
            "platform": platform.system().lower(),
            "host": socket.gethostname(),
            "timestamp": int(time.time()),
            "fuse": fuse,
            "mesh": {"enabled": False, "count": 0, "peers": []},
            "report": None,
        }
    cfg = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
    verify_mod = _load_sibling("wnk_verify", "wnk-verify.py")
    report = verify_mod.run_verify(cfg, offline=not live, live=live)
    return {
        "configured": True,
        "config_path": str(cfg_p),
        "platform": platform.system().lower(),
        "host": socket.gethostname(),
        "timestamp": int(time.time()),
        "machine_config": _sanitize_cfg(cfg),
        "fuse": fuse,
        "mesh": read_peers_summary(cfg),
        "report": report,
    }


def build_preview_payload(config_path: str, target: str) -> dict:
    cfg_p = Path(config_path).expanduser()
    if cfg_p.is_file():
        cfg = json.loads(cfg_p.read_text(encoding="utf-8-sig"))
        source = str(cfg_p)
    else:
        cfg = json.loads((REPO_ROOT / "templates/machine.example.json").read_text(encoding="utf-8-sig"))
        source = "templates/machine.example.json (example)"

    safe_cfg = _sanitize_cfg(cfg)
    render_mod = _load_sibling("wnk_render", "wnk-render.py")
    apply_mod = _load_sibling("wnk_safe_apply", "wnk-safe-apply.py")

    if target == "mihomo":
        content = render_mod.render_mihomo_yaml(safe_cfg)
        filename = "mihomo-config.yaml"
    elif target == "proxybridge":
        content = json.dumps(render_mod.render_proxybridge_profile(safe_cfg), ensure_ascii=False, indent=2)
        filename = "safe-failclosed.pbprofile"
    elif target == "antify":
        content = json.dumps(render_mod.render_antify_guide(safe_cfg), ensure_ascii=False, indent=2)
        filename = "antify-profile.json"
    elif target == "shell-env":
        content = render_mod.render_shell_env(safe_cfg)
        os_name = (safe_cfg.get("machine") or {}).get("os", "")
        filename = "proxy-env.ps1" if str(os_name).startswith("win") else "proxy-env.sh"
    elif target == "chrome-policy":
        content = json.dumps(apply_mod.build_chrome_hygiene_policy(safe_cfg), ensure_ascii=False, indent=2)
        filename = "chrome-managed-policy.json"
    else:
        raise ValueError(f"unsupported preview target: {target}")

    return {"ok": True, "target": target, "filename": filename, "source": source, "content": content}


def make_handler(config_path: str, state_dir: str, ui_dir: Path = UI_DIR):
    class WnkUIHandler(BaseHTTPRequestHandler):
        server_version = "wnk-ui/1.0"

        def log_message(self, fmt: str, *args) -> None:
            if os.environ.get("WNK_UI_VERBOSE") == "1":
                super().log_message(fmt, *args)

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, obj: dict) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", raw)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in STATIC_ALLOWLIST:
                fn, ctype = STATIC_ALLOWLIST[path]
                asset = (ui_dir / fn).resolve()
                if not asset.is_file() or ui_dir.resolve() not in asset.parents:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "UI asset missing"})
                    return
                self._send_bytes(HTTPStatus.OK, ctype, asset.read_bytes())
                return

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"ok": True, "service": "wnk-ui", "loopback": True})
                return

            if path == "/api/status":
                live = qs.get("live", ["0"])[0] in ("1", "true", "yes")
                try:
                    payload = build_status_payload(config_path, state_dir, live=live)
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, payload)
                return

            if path == "/api/preview":
                target = qs.get("target", ["mihomo"])[0]
                try:
                    payload = build_preview_payload(config_path, target)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, payload)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "Not found"})

    return WnkUIHandler


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass

    ap = argparse.ArgumentParser(description="Local loopback anime-tactical UI for workstation-net-kit.")
    ap.add_argument("--port", type=int, default=8788, help="Loopback port on 127.0.0.1 (default: 8788)")
    ap.add_argument("--config", default=os.environ.get("WNK_CONFIG") or DEFAULT_CONFIG, help="Path to machine.json")
    ap.add_argument("--state-dir", default=DEFAULT_STATE, help="Path to net-fuse state directory")
    ap.add_argument("--open", dest="open_browser", action="store_true", help="Open default browser automatically")
    args = ap.parse_args(argv)

    if not (1 <= args.port <= 65535):
        print(f"error: invalid port {args.port}", file=sys.stderr)
        return 2

    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.config, args.state_dir))
    url = f"http://127.0.0.1:{args.port}/"
    print(f"[wnk-ui] Listening on {url} (loopback-only, read-only, Ctrl+C to stop)")
    if args.open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[wnk-ui] Shutting down cleanly.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

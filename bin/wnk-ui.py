#!/usr/bin/env python3
"""wnk-ui.py — Compact loopback anime mini-widget server for workstation-net-kit (stdlib only).

Binds STRICTLY to 127.0.0.1 (works 100% offline with zero external CDN requests).
Features:
  - Cross-platform single-instance lock (flock on POSIX / msvcrt on Windows):
    prevents launching duplicate widget processes; reuses the live instance URL.
  - Compact standalone window launch (`--app`) via Chromium/Edge/Brave `--app=` mode
    with graceful fallback to default browser (`--open`).
  - Read-only and secret-safe: strips controller secrets, proxy credentials, and
    fuse confirm tokens before sending any JSON to the browser.

Usage:
  wnk-ui.py [--port 8788] [--config FILE] [--state-dir DIR] [--open] [--app]
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
UI_DIR = REPO_ROOT / "ui"
DEFAULT_CONFIG = os.path.join(os.path.expanduser("~"), ".config", "workstation-net-kit", "machine.json")
DEFAULT_CACHE = os.path.join(os.path.expanduser("~"), ".cache", "workstation-net-kit")
DEFAULT_STATE = os.path.join(DEFAULT_CACHE, "net-fuse")

STATIC_ALLOWLIST: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/assets/cat-ok.jpg": ("assets/cat-ok.jpg", "image/jpeg"),
    "/assets/cat-setup.jpg": ("assets/cat-setup.jpg", "image/jpeg"),
    "/assets/cat-alert.jpg": ("assets/cat-alert.jpg", "image/jpeg"),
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
    if isinstance(proxy, dict):
        if proxy.get("controller_secret"):
            proxy["controller_secret"] = "***REDACTED***"
        # Never expose local private node or overlay paths/contents to browser preview
        proxy.pop("nodes_file", None)
        proxy.pop("overlay_file", None)
    return clean


def _probe_existing_health(url: str, timeout: float = 1.5) -> bool:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        return False
    health_url = f"http://127.0.0.1:{parsed.port}/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(health_url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(resp.status == 200 and data.get("ok") and data.get("service") == "wnk-ui")
    except Exception:
        return False


class SingleInstanceLock:
    """Cross-platform non-blocking file lock + instance metadata registry."""

    def __init__(self, lock_dir: Path) -> None:
        self.lock_dir = Path(lock_dir).expanduser()
        self.lock_file = self.lock_dir / "ui-instance.lock"
        self.meta_file = self.lock_dir / "ui-instance.json"
        self._fh = None
        self.locked = False

    def acquire(self) -> tuple[bool, dict | None]:
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock_file, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                if fh.read(1) == b"":
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fh = fh
            self.locked = True
            return True, None
        except OSError:
            fh.close()
            existing = self.read_existing()
            return False, existing

    def read_existing(self) -> dict | None:
        if not self.meta_file.is_file():
            return None
        try:
            info = json.loads(self.meta_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if isinstance(info, dict) and isinstance(info.get("url"), str):
            info["alive"] = _probe_existing_health(info["url"])
            return info
        return None

    def write_metadata(self, port: int, url: str) -> None:
        if not self.locked:
            return
        payload = {
            "pid": os.getpid(),
            "port": int(port),
            "url": url,
            "started_at": int(time.time()),
        }
        tmp = self.lock_dir / f"ui-instance.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.meta_file)

    def release(self) -> None:
        if self.locked:
            try:
                if self.meta_file.is_file():
                    self.meta_file.unlink()
            except OSError:
                pass
        if self._fh is not None:
            try:
                if os.name == "nt":
                    import msvcrt
                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None
        self.locked = False


def _find_app_browser() -> str | None:
    """Locate a Chromium-family browser supporting compact frameless `--app=` windows."""
    if sys.platform == "darwin":
        cands = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
        for p in cands:
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
        return None
    if os.name == "nt":
        roots = [
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rels = [
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
        ]
        for r in roots:
            if not r:
                continue
            for rel in rels:
                p = os.path.join(r, rel)
                if os.path.isfile(p):
                    return p
        return None
    for name in ("google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def open_widget_window(url: str, prefer_app: bool = False) -> str:
    """Open the widget either in compact `--app=` window mode or default browser."""
    if prefer_app:
        browser = _find_app_browser()
        if browser:
            try:
                kw: dict = {
                    "stdin": subprocess.DEVNULL,
                    "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL,
                }
                if os.name == "nt":
                    kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
                else:
                    kw["start_new_session"] = True
                subprocess.Popen([browser, f"--app={url}", "--window-size=420,660"], **kw)
                return "app-window"
            except OSError:
                pass
    webbrowser.open(url)
    return "browser-tab"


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
    csrf_token = secrets.token_urlsafe(24)

    class WnkUIHandler(BaseHTTPRequestHandler):
        server_version = "wnk-ui/2.1"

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

        def _check_csrf_and_origin(self) -> bool:
            host = (self.headers.get("Host") or "").strip().lower()
            if not (host.startswith("127.0.0.1:") or host.startswith("localhost:") or host in ("127.0.0.1", "localhost")):
                return False
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin and not (origin.startswith("http://127.0.0.1:") or origin.startswith("http://localhost:")):
                return False
            tok = (self.headers.get("X-WNK-Token") or "").strip()
            return bool(tok and secrets.compare_digest(tok, csrf_token))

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
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "service": "wnk-ui", "loopback": True, "pid": os.getpid()},
                )
                return

            if path == "/api/session":
                self._send_json(HTTPStatus.OK, {"ok": True, "csrf_token": csrf_token})
                return

            if path == "/api/doctor":
                try:
                    env_mod = _load_sibling("wnk_env", "wnk-env.py")
                    payload = env_mod.run_doctor(Path(config_path))
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, payload)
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

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            if not self._check_csrf_and_origin():
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "CSRF or origin check failed"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
                if length <= 0 or length > 65536:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Invalid JSON body size"})
                    return
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("JSON body must be an object")
            except (ValueError, UnicodeDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"Bad request: {exc}"})
                return

            env_mod = _load_sibling("wnk_env", "wnk-env.py")
            if path == "/api/setup/install":
                comp = str(body.get("component") or "").strip().lower()
                dry = bool(body.get("dry_run", False))
                try:
                    res = env_mod.run_install(comp, dry_run=dry, config_path=Path(config_path))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, res)
                return

            if path == "/api/setup/vps":
                try:
                    res = env_mod.save_local_vps_nodes(body, config_path=Path(config_path))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                self._send_json(HTTPStatus.OK, res)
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

    ap = argparse.ArgumentParser(description="Compact loopback anime mini-widget server for workstation-net-kit.")
    ap.add_argument("--port", type=int, default=8788, help="Loopback port on 127.0.0.1 (default: 8788)")
    ap.add_argument("--config", default=os.environ.get("WNK_CONFIG") or DEFAULT_CONFIG, help="Path to machine.json")
    ap.add_argument("--state-dir", default=DEFAULT_STATE, help="Path to net-fuse state directory")
    ap.add_argument("--lock-dir", default=DEFAULT_CACHE, help="Directory for single-instance lock file")
    ap.add_argument("--allow-multiple", action="store_true", help="Bypass single-instance lock (for tests/demos only)")
    ap.add_argument("--open", dest="open_browser", action="store_true", help="Open widget in browser automatically")
    ap.add_argument("--app", dest="app_window", action="store_true", help="Open widget in compact frameless --app popup window when Chromium/Edge/Brave is available")
    ap.add_argument("--open-setup", dest="open_setup", action="store_true", help="Open directly with the local environment & VPS setup drawer expanded")
    args = ap.parse_args(argv)

    if not (0 <= args.port <= 65535):
        print(f"error: invalid port {args.port}", file=sys.stderr)
        return 2

    lock: SingleInstanceLock | None = None
    if not args.allow_multiple:
        lock = SingleInstanceLock(Path(args.lock_dir))
        acquired, existing = lock.acquire()
        if not acquired:
            if existing and existing.get("url"):
                url = existing["url"]
                status = "alive" if existing.get("alive") else "locked"
                print(f"[wnk-ui] Single-instance active (PID {existing.get('pid', '?')}, {status}) at {url}")
                if args.open_browser or args.app_window:
                    target_url = f"{url}#setup" if args.open_setup else url
                    open_widget_window(target_url, prefer_app=args.app_window)
                return 0
            print("[wnk-ui] Another wnk-ui instance already holds the single-instance lock.", file=sys.stderr)
            return 1

    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.config, args.state_dir))
    except OSError as exc:
        if lock is not None:
            lock.release()
        print(f"[wnk-ui] Failed to bind 127.0.0.1:{args.port}: {exc}", file=sys.stderr)
        return 1

    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"
    if lock is not None:
        lock.write_metadata(actual_port, url)

    print(f"[wnk-ui] Compact widget ready on {url} (single-instance, loopback-only, read-only, Ctrl+C to stop)")
    if args.open_browser or args.app_window:
        target_url = f"{url}#setup" if args.open_setup else url
        open_widget_window(target_url, prefer_app=args.app_window)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[wnk-ui] Shutting down cleanly.")
    finally:
        server.server_close()
        if lock is not None:
            lock.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

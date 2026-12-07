#!/usr/bin/env python3
"""wnk-ssh-reach.py — Fast LAN TCP + SSH-banner probe with atomic TTL cache.

Usage:
  wnk-ssh-reach.py [--ssh] [--no-cache] <host> <port> [timeout_sec]

Exit codes:
  0  Reachable (direct LAN path alive)
  1  Unreachable (SSH falls back to Tailscale HostName)
  2  Invalid arguments

Encoded lessons:
  1. On port 22 or with `--ssh` (for custom SSH ports like 2222), sends an SSH banner and
     verifies an "SSH-" reply. Plain TCP connect() gives false positives behind TUN/sandbox layers.
  2. Results are cached atomically (60s reachable, 20s unreachable) to avoid OpenSSH 10
     PerSourcePenalties when scripts invoke SSH repeatedly.
"""
from __future__ import annotations

import contextlib
import os
import re
import socket
import sys
import time

TTL_SECONDS = {True: 60.0, False: 20.0}
DEFAULT_CACHE_DIR = os.path.join(os.path.expanduser("~"), ".cache", "wnk-ssh-reach")


def cache_key(host: str, port: int, ssh_mode: bool = False) -> str:
    safe_host = re.sub(r"[^A-Za-z0-9._-]", "_", host)
    return f"{safe_host}_{port}{'_ssh' if ssh_mode else ''}"


def read_cache(cache_path: str, now: float | None = None) -> bool | None:
    now = time.time() if now is None else now
    try:
        with open(cache_path, encoding="ascii") as fh:
            flag, ts = fh.read().split()
        ok = flag == "1"
        age = now - float(ts)
        if -0.5 <= age < TTL_SECONDS[ok]:
            return ok
    except (OSError, ValueError):
        return None
    return None


def write_cache(cache_path: str, ok: bool, now: float | None = None) -> None:
    now = time.time() if now is None else now
    tmp = f"{cache_path}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(tmp, "w", encoding="ascii") as fh:
            fh.write(f"{int(ok)} {now:.6f}")
        os.replace(tmp, cache_path)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def probe(host: str, port: int, timeout: float = 2.0, require_ssh_banner: bool | None = None) -> bool:
    check_banner = (port == 22) if require_ssh_banner is None else require_ssh_banner
    deadline = time.monotonic() + timeout
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            if not check_banner:
                return True
            sock.sendall(b"SSH-2.0-wnk-reach\r\n")
            got = b""
            while len(got) < 4:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                sock.settimeout(max(0.05, rem))
                chunk = sock.recv(4 - len(got))
                if not chunk:
                    break
                got += chunk
            return got == b"SSH-"
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cache_dir = os.environ.get("WNK_REACH_CACHE_DIR") or DEFAULT_CACHE_DIR
    no_cache = False
    force_ssh = False
    while "--no-cache" in args:
        no_cache = True
        args.remove("--no-cache")
    while "--ssh" in args:
        force_ssh = True
        args.remove("--ssh")
    try:
        host = args[0]
        port = int(args[1])
        timeout = float(args[2]) if len(args) > 2 else 2.0
    except (IndexError, ValueError):
        print("usage: wnk-ssh-reach.py [--ssh] [--no-cache] <host> <port> [timeout_sec]", file=sys.stderr)
        return 2

    check_banner = force_ssh or (port == 22)
    cache_path = os.path.join(cache_dir, cache_key(host, port, ssh_mode=check_banner))
    if not no_cache:
        cached = read_cache(cache_path)
        if cached is not None:
            return 0 if cached else 1

    ok = probe(host, port, timeout, require_ssh_banner=check_banner)
    if not no_cache:
        write_cache(cache_path, ok)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

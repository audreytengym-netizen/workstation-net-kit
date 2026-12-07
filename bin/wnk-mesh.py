#!/usr/bin/env python3
"""wnk-mesh.py — Optional Layer 2 multi-machine SSH mesh (LAN-first, Tailscale fallback).

Each machine stays independent; opt in only when you want seamless SSH across 2+ machines.

Usage:
  wnk-mesh.py init-key [--name NAME] [--key PATH]
  wnk-mesh.py apply --peers FILE --self NAME [--ssh-config PATH] [--keys-dir DIR] [--dry-run]
  wnk-mesh.py test --peers FILE --self NAME [--ssh-config PATH]
  wnk-mesh.py clear-cache

peers.conf format (whitespace-separated, # comments allowed):
  <name> <lan_ip> <user> [ts=<tailscale_ip>] [port=<ssh_port>] [shell=cmd]
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

BEGIN_MARK = "# workstation-net-kit begin (managed by wnk-mesh; do not hand-edit inside)"
END_MARK = "# workstation-net-kit end"
HERE = Path(__file__).resolve().parent
WIN = os.name == "nt"
MAC = sys.platform == "darwin"
_SSH_KEY_TYPES = (
    "ssh-ed25519", "ssh-rsa", "ssh-dss",
    "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com",
)


@dataclass(frozen=True)
class Peer:
    name: str
    lan_ip: str
    user: str
    ts_ip: str = ""
    port: int = 22
    shell: str = "posix"


def _validate_host_or_ip(value: str, field: str) -> str:
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", value):
            return value
    raise ValueError(f"invalid {field}: {value!r}")


def parse_peers(text: str) -> list[Peer]:
    peers: list[Peer] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 3:
            raise ValueError(f"invalid peers line (need: name lan_ip user): {raw!r}")
        name, lan_ip, user = parts[0], parts[1], parts[2]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ValueError(f"invalid peer name: {name!r}")
        _validate_host_or_ip(lan_ip, "lan_ip")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", user):
            raise ValueError(f"invalid ssh user: {user!r}")
        ts_ip, port, shell = "", 22, "posix"
        for tok in parts[3:]:
            if tok.startswith("ts="):
                ts_ip = _validate_host_or_ip(tok[3:], "ts_ip")
            elif tok.startswith("port="):
                port = int(tok[5:])
                if not (1 <= port <= 65535):
                    raise ValueError(f"invalid SSH port: {port}")
            elif tok.startswith("shell="):
                shell = tok[6:]
        peers.append(Peer(name=name, lan_ip=lan_ip, user=user, ts_ip=ts_ip, port=port, shell=shell))
    return peers


def resolve_reach_exec(python_exe: str | None = None, reach_script: Path | None = None) -> str | None:
    """Return a clean Match-exec command string, or None if paths contain spaces or WindowsApps stub."""
    if python_exe:
        py = python_exe
    elif MAC and os.path.isfile("/usr/bin/python3"):
        py = "/usr/bin/python3"
    else:
        py = sys.executable
    if not py or "WindowsApps" in py:
        return None
    script = str((reach_script or (HERE / "wnk-ssh-reach.py")).resolve())
    if WIN:
        py = py.replace("\\", "/")
        script = script.replace("\\", "/")
        if py.lower().endswith("pythonw.exe"):
            py = py[:-11] + "python.exe"
    if " " in py or " " in script:
        return None
    return f"{py} -I -S {script}"


def render_ssh_block(
    peers: list[Peer],
    self_name: str,
    reach_cmd: str | None,
    identity_file: str = "~/.ssh/id_ed25519",
    include_self_loopback: bool = True,
) -> str:
    lines = [BEGIN_MARK]
    for p in peers:
        if p.name == self_name:
            if include_self_loopback:
                lines.extend([
                    f"Host {p.name}",
                    "  HostName 127.0.0.1",
                    f"  User {p.user}",
                    f"  Port {p.port}",
                    f"  IdentityFile {identity_file}",
                    "  StrictHostKeyChecking accept-new",
                    "  ConnectTimeout 5",
                ])
            continue
        if p.ts_ip and reach_cmd:
            lines.extend([
                f'Match originalhost {p.name} exec "{reach_cmd} --ssh {p.lan_ip} {p.port}"',
                f"  HostName {p.lan_ip}",
                f"Host {p.name}",
                f"  HostName {p.ts_ip}",
            ])
        else:
            lines.extend([
                f"Host {p.name}",
                f"  HostName {p.lan_ip}",
            ])
        lines.extend([
            f"  User {p.user}",
            f"  Port {p.port}",
            f"  IdentityFile {identity_file}",
            "  StrictHostKeyChecking accept-new",
            "  ConnectTimeout 8",
        ])
    lines.append(END_MARK)
    return "\n".join(lines) + "\n"


def merge_ssh_config(existing: str, block: str) -> str:
    """Replace managed block idempotently; insert BEFORE the first `Host *` so global defaults don't override peers."""
    kept: list[str] = []
    inside = False
    for line in existing.splitlines():
        if line.strip().startswith("# workstation-net-kit begin"):
            inside = True
            continue
        if inside:
            if line.strip() == END_MARK:
                inside = False
            continue
        kept.append(line)

    wildcard_idx: int | None = None
    for idx, line in enumerate(kept):
        stripped = line.strip()
        if re.match(r"^Host\s+\*\s*$", stripped, re.IGNORECASE):
            wildcard_idx = idx
            break

    if wildcard_idx is not None:
        before = kept[:wildcard_idx]
        after = kept[wildcard_idx:]
        while before and not before[-1].strip():
            before.pop()
        parts: list[str] = []
        if before:
            parts.append("\n".join(before))
        parts.append(block.rstrip("\n"))
        parts.append("\n".join(after))
        return "\n\n".join(parts) + "\n"

    while kept and not kept[-1].strip():
        kept.pop()
    if kept:
        return "\n".join(kept) + "\n\n" + block
    return block


def atomic_write_text(path: Path, content: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(content, encoding="utf-8")
    if mode is not None and not WIN:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def _extract_key_fingerprint(line: str) -> str | None:
    """Extract `<key_type> <base64_blob>` even when OpenSSH key options precede the key type."""
    toks = line.strip().split()
    for i, tok in enumerate(toks):
        if tok in _SSH_KEY_TYPES and i + 1 < len(toks):
            return f"{tok} {toks[i + 1]}"
    return None


def sync_authorized_keys(keys_dir: Path, auth_file: Path) -> int:
    if not keys_dir.is_dir():
        return 0
    existing = auth_file.read_text(encoding="utf-8") if auth_file.is_file() else ""
    seen = {
        fp for ln in existing.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
        for fp in [_extract_key_fingerprint(ln)] if fp
    }
    to_add: list[str] = []
    for pub in sorted(keys_dir.glob("*.pub")):
        for raw_ln in pub.read_text(encoding="utf-8", errors="replace").splitlines():
            ln = raw_ln.strip()
            if not ln or ln.startswith("#"):
                continue
            fp = _extract_key_fingerprint(ln)
            if fp and fp not in seen:
                seen.add(fp)
                to_add.append(ln)
    if not to_add:
        return 0
    prefix = existing.rstrip("\n")
    new_text = (prefix + "\n" if prefix else "") + "\n".join(to_add) + "\n"
    atomic_write_text(auth_file, new_text, mode=0o600)
    return len(to_add)


def ensure_windows_admin_keys(keys_dir: Path) -> str:
    if not WIN:
        return "not-windows"
    aak = Path(r"C:\ProgramData\ssh\administrators_authorized_keys")
    if not aak.parent.is_dir():
        return "sshd-not-installed"
    r = subprocess.run(["net", "session"], capture_output=True)
    if r.returncode != 0:
        return "need-admin-for-administrators_authorized_keys"
    added = sync_authorized_keys(keys_dir, aak)
    if not aak.is_file():
        return "no-keys-to-sync"
    ic = subprocess.run(
        ["icacls", str(aak), "/inheritance:r", "/grant", "*S-1-5-32-544:F", "/grant", "*S-1-5-18:F"],
        capture_output=True, text=True,
    )
    if ic.returncode != 0:
        return f"acl-warning:{ic.stderr.strip()}"
    return f"ok(added={added})"


def cmd_init_key(args: argparse.Namespace) -> int:
    key_path = Path(args.key).expanduser()
    pub_path = key_path.with_suffix(key_path.suffix + ".pub")
    if key_path.exists() and pub_path.exists():
        print(f"SSH key already exists: {pub_path}")
        return 0
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if not WIN:
        os.chmod(key_path.parent, 0o700)
    r = subprocess.run(
        ["ssh-keygen", "-t", "ed25519", "-C", args.name, "-N", "", "-f", str(key_path)],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        print(f"ssh-keygen failed: {r.stderr.strip()}", file=sys.stderr)
        return 1
    print(f"Generated SSH keypair: {pub_path}")
    return 0


def cmd_apply(args: argparse.Namespace) -> int:
    peers_file = Path(args.peers).expanduser()
    if not peers_file.is_file():
        print(f"peers file not found: {peers_file}", file=sys.stderr)
        return 2
    peers = parse_peers(peers_file.read_text(encoding="utf-8-sig"))
    reach_cmd = resolve_reach_exec()
    if reach_cmd is None:
        print(
            "[WARN] Python or wnk-ssh-reach path has spaces or WindowsApps stub; "
            "falling back to LAN-only entries (install Python to a path without spaces like C:\\Python312 for auto Tailscale fallback).",
            file=sys.stderr,
        )
    block = render_ssh_block(
        peers,
        self_name=args.self_name,
        reach_cmd=reach_cmd,
        identity_file=args.identity,
    )
    ssh_cfg = Path(args.ssh_config).expanduser()
    existing = ssh_cfg.read_text(encoding="utf-8") if ssh_cfg.is_file() else ""
    merged = merge_ssh_config(existing, block)
    if args.dry_run:
        print(merged)
        return 0
    ssh_cfg.parent.mkdir(parents=True, exist_ok=True)
    if not WIN:
        os.chmod(ssh_cfg.parent, 0o700)
    atomic_write_text(ssh_cfg, merged, mode=0o600)
    print(f"[OK] Updated managed block in {ssh_cfg} ({len(peers)} peer entries)")
    if args.keys_dir:
        kdir = Path(args.keys_dir).expanduser()
        added = sync_authorized_keys(kdir, ssh_cfg.parent / "authorized_keys")
        print(f"[OK] authorized_keys synced (+{added} new keys)")
        if WIN:
            print(f"[INFO] Windows admin keys: {ensure_windows_admin_keys(kdir)}")
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    peers_file = Path(args.peers).expanduser()
    peers = parse_peers(peers_file.read_text(encoding="utf-8-sig"))
    ssh_cfg = Path(args.ssh_config).expanduser()
    cfg_args = ["-F", str(ssh_cfg)] if ssh_cfg.is_file() else []
    failures = 0
    for p in peers:
        if p.name == args.self_name:
            continue
        try:
            g = subprocess.run(["ssh", *cfg_args, "-G", p.name], capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            failures += 1
            print(f"  [FAIL] {p.name}: ssh -G timed out")
            continue
        resolved = p.lan_ip
        for ln in g.stdout.splitlines():
            if ln.lower().startswith("hostname "):
                resolved = ln.split(None, 1)[1].strip()
                break
        route = "LAN" if resolved == p.lan_ip else ("Tailscale" if resolved == p.ts_ip else resolved)
        try:
            r = subprocess.run(
                ["ssh", *cfg_args, "-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", p.name, "echo ok"],
                capture_output=True, text=True, timeout=15,
            )
        except subprocess.TimeoutExpired:
            failures += 1
            print(f"  [FAIL] {p.name} via {route} ({resolved}): ssh probe timed out")
            continue
        if r.returncode == 0:
            print(f"  [PASS] {p.name} via {route} ({resolved})")
        else:
            failures += 1
            err = (r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip() else f"rc={r.returncode}"
            print(f"  [FAIL] {p.name} via {route} ({resolved}): {err}")
    return 1 if failures else 0


def cmd_clear_cache(_args: argparse.Namespace) -> int:
    cache_dir = Path(os.environ.get("WNK_REACH_CACHE_DIR") or os.path.join(os.path.expanduser("~"), ".cache", "wnk-ssh-reach"))
    if cache_dir.is_dir():
        shutil.rmtree(cache_dir)
        print(f"[OK] Cleared reach cache: {cache_dir}")
    else:
        print(f"[OK] Cache already empty: {cache_dir}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    ap = argparse.ArgumentParser(description="Optional Layer 2 SSH mesh manager (LAN-first, Tailscale fallback).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_key = sub.add_parser("init-key", help="Generate ~/.ssh/id_ed25519 if absent")
    p_key.add_argument("--name", default=socket.gethostname().split(".")[0].lower())
    p_key.add_argument("--key", default="~/.ssh/id_ed25519")
    p_key.set_defaults(fn=cmd_init_key)

    p_app = sub.add_parser("apply", help="Update managed block in ~/.ssh/config")
    p_app.add_argument("--peers", required=True, help="Path to local peers.conf")
    p_app.add_argument("--self", dest="self_name", required=True, help="This machine's name in peers.conf")
    p_app.add_argument("--ssh-config", default="~/.ssh/config")
    p_app.add_argument("--identity", default="~/.ssh/id_ed25519")
    p_app.add_argument("--keys-dir", default="", help="Optional directory containing <peer>.pub files")
    p_app.add_argument("--dry-run", action="store_true")
    p_app.set_defaults(fn=cmd_apply)

    p_tst = sub.add_parser("test", help="Test SSH reachability to all peers")
    p_tst.add_argument("--peers", required=True)
    p_tst.add_argument("--self", dest="self_name", required=True)
    p_tst.add_argument("--ssh-config", default="~/.ssh/config")
    p_tst.set_defaults(fn=cmd_test)

    p_clr = sub.add_parser("clear-cache", help="Clear wnk-ssh-reach LAN probe cache after network change")
    p_clr.set_defaults(fn=cmd_clear_cache)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""wnk-privacy-lint.py — Static PII, secret, and real-IP guard for open-source publishing.

Usage:
  wnk-privacy-lint.py --all [--root DIR] [--extra-deny-file FILE] [--json]
  wnk-privacy-lint.py --staged [--root DIR] [--extra-deny-file FILE] [--json]
  wnk-privacy-lint.py PATH [PATH ...] [--extra-deny-file FILE] [--json]

If `<root>/.privacy-deny.local` exists (gitignored), it is loaded automatically in addition
to any `--extra-deny-file` / `PRIVACY_DENY_FILE`.

Exit codes:
  0  Clean (no findings)
  1  One or more privacy/secret findings detected
  2  Usage or runtime error
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable

ALLOWED_PUBLIC_V4_NETS = (
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
)
ALLOWED_LITERAL_IPS = frozenset({
    "0.0.0.0",
    "127.0.0.1",
    "127.0.0.53",
    "255.255.255.255",
    "1.1.1.1",
    "1.0.0.1",
    "8.8.8.8",
    "8.8.4.4",
    "9.9.9.9",
    "223.5.5.5",
    "223.6.6.6",
    "119.29.29.29",
    "114.114.114.114",
    "100.100.100.100",  # Official Tailscale MagicDNS IP (identical on every Tailscale host)
    "160.79.104.0",  # Documented public Anthropic CIDR prefix example
})
ALLOWED_TAILSCALE_EXAMPLE_NET = ipaddress.ip_network("100.64.0.0/24")
TAILSCALE_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
RFC1918_NETS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)
LINK_LOCAL_NET = ipaddress.ip_network("169.254.0.0/16")
BENCHMARK_NET = ipaddress.ip_network("198.18.0.0/15")

ALLOWED_PLACEHOLDER_USERS = frozenset({
    "alice", "bob", "dev", "user", "youruser", "your-user", "username",
    "example", "runner", "root", "admin", "ubuntu", "macuser", "winuser",
})
ALLOWED_TS_DOMAINS = frozenset({
    "example.ts.net", "tail-example.ts.net", "tail0000.ts.net",
})

SKIP_DIRS = frozenset({".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv"})
BINARY_EXTS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz",
    ".tar", ".tgz", ".xz", ".7z", ".exe", ".dll", ".so", ".dylib", ".bin",
})

PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
SSH_PUBKEY_RE = re.compile(
    r"\b(?:ssh-(?:ed25519|rsa|dss)|ecdsa-sha2-nistp(?:256|384|521)|sk-(?:ssh-ed25519|ecdsa-sha2-nistp256)@openssh\.com)\s+[A-Za-z0-9+/]{32,}={0,2}"
)
IPV4_RE = re.compile(r"(?<![0-9.])(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,2}))?(?![0-9.])")
TS_DOMAIN_RE = re.compile(r"\b((?:[a-z0-9-]+\.)*[a-z0-9-]+\.ts\.net)\b", re.IGNORECASE)
MAC_ADDR_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
HOME_PATH_RE = re.compile(
    r"(?:/Users/|/home/|C:\\Users\\|C:/Users/)([A-Za-z0-9._-]{2,40})(?=[/\\\"'\s`]|$)"
)
SECRET_ASSIGN_RE = re.compile(
    r"""(?i)\b(secret|password|passwd|api[_-]?key|auth[_-]?key|token|uuid)\b\s*[:=]\s*["']?([^\s"'#,;]{12,})"""
)
KNOWN_TOKEN_RE = re.compile(
    r"\b(?:tskey-(?:auth|api|client)-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,})\b"
)
PLACEHOLDER_SECRET_WORDS = (
    "replace", "changeme", "example", "your-", "your_", "<", "dummy", "placeholder",
    "xxxxxxxx", "00000000", "11111111", "sample", "test-", "test_", "fake",
)


def is_placeholder_secret(val: str) -> bool:
    low = val.lower()
    return any(w in low for w in PLACEHOLDER_SECRET_WORDS) or set(low) <= {"x", "*", ".", "-", "0"}


def check_ipv4(ip_str: str, prefix: str | None) -> str | None:
    if ip_str in ALLOWED_LITERAL_IPS:
        return None
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return None
    if addr.version != 4:
        return None
    if any(addr in net for net in ALLOWED_PUBLIC_V4_NETS):
        return None
    if any(addr in net for net in RFC1918_NETS) or addr in LINK_LOCAL_NET or addr in BENCHMARK_NET:
        return None
    if addr in TAILSCALE_CGNAT_NET:
        if prefix == "10" and ip_str == "100.64.0.0":
            return None
        if addr in ALLOWED_TAILSCALE_EXAMPLE_NET:
            return None
        return f"non-example Tailscale/CGNAT IP {ip_str} (use 100.64.0.x in examples)"
    if addr.is_loopback or addr.is_unspecified:
        return None
    return f"non-documentation public IPv4 {ip_str} (use RFC 5737 203.0.113.x / 198.51.100.x / 192.0.2.x)"


def load_extra_deny_terms(paths: list[str]) -> list[str]:
    terms: list[str] = []
    for path in paths:
        if not path:
            continue
        with open(path, encoding="utf-8-sig") as fh:
            for raw in fh:
                s = raw.strip()
                if s and not s.startswith("#") and s not in terms:
                    terms.append(s)
    return terms


def scan_text(rel_path: str, text: str, extra_terms: list[str]) -> list[dict]:
    findings: list[dict] = []
    is_self = Path(rel_path).name == "wnk-privacy-lint.py"
    is_lint_test = Path(rel_path).name == "test_privacy_lint.py"

    for lineno, line in enumerate(text.splitlines(), start=1):
        if is_lint_test and "privacy-lint:fixture" in line:
            continue

        if PRIVATE_KEY_RE.search(line) and not is_self:
            findings.append({"file": rel_path, "line": lineno, "rule": "private-key", "detail": "Private key header found"})

        if SSH_PUBKEY_RE.search(line) and not is_self:
            findings.append({"file": rel_path, "line": lineno, "rule": "ssh-pubkey", "detail": "Real SSH public key material found"})

        if KNOWN_TOKEN_RE.search(line) and not is_self:
            findings.append({"file": rel_path, "line": lineno, "rule": "token-prefix", "detail": "Known API/auth token prefix found"})

        for m in IPV4_RE.finditer(line):
            # Ignore obvious version numbers like vX.Y.Z.W
            start = m.start()
            if start > 0 and line[start - 1] in ("v", "V"):
                continue
            reason = check_ipv4(m.group(1), m.group(2))
            if reason:
                findings.append({"file": rel_path, "line": lineno, "rule": "real-ipv4", "detail": reason})

        for m in TS_DOMAIN_RE.finditer(line):
            dom = m.group(1).lower()
            parts = dom.split(".")
            tail = ".".join(parts[-3:]) if len(parts) >= 3 else dom
            if tail not in ALLOWED_TS_DOMAINS:
                findings.append({"file": rel_path, "line": lineno, "rule": "tailscale-domain", "detail": f"Real tailnet domain {dom}"})

        for m in MAC_ADDR_RE.finditer(line):
            mac = m.group(0).lower().replace("-", ":")
            if not mac.startswith(("02:00:00:", "00:00:00:", "ff:ff:ff:")):
                findings.append({"file": rel_path, "line": lineno, "rule": "mac-address", "detail": f"Hardware MAC address {m.group(0)} (use 02:00:00:xx:xx:xx)"})

        for m in HOME_PATH_RE.finditer(line):
            user = m.group(1)
            if user.lower() not in ALLOWED_PLACEHOLDER_USERS and not user.startswith(("<", "$", "{", "%")):
                findings.append({"file": rel_path, "line": lineno, "rule": "personal-home-path", "detail": f"Non-placeholder user path segment '{user}'"})

        for m in SECRET_ASSIGN_RE.finditer(line):
            key, val = m.group(1), m.group(2)
            if any(ch in val for ch in ("(", ")", "[", "]", "{", "}", "$", "%")):
                continue
            if not is_placeholder_secret(val) and not is_self:
                findings.append({"file": rel_path, "line": lineno, "rule": "hardcoded-secret", "detail": f"Suspicious literal assigned to '{key}'"})

        low_line = line.lower()
        for term in extra_terms:
            if term.lower() in low_line:
                findings.append({"file": rel_path, "line": lineno, "rule": "extra-deny", "detail": "Matched local deny-list entry"})

    return findings


def iter_all_files(root: Path) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            if fn == ".privacy-deny.local":
                continue
            p = Path(dirpath) / fn
            if p.suffix.lower() in BINARY_EXTS:
                continue
            yield p


def get_staged_relpaths(root: Path) -> list[str]:
    """Return staged relative paths using NUL-delimited output (handles CJK names, renames, and deleted-after-add)."""
    r = subprocess.run(
        ["git", "-C", str(root), "diff", "--cached", "-z", "--name-only", "--diff-filter=ACMR"],
        capture_output=True, check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(f"git diff --cached failed: {r.stderr.decode('utf-8', errors='replace').strip()}")
    out: list[str] = []
    for raw in r.stdout.split(b"\x00"):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="surrogateescape")
        if Path(rel).suffix.lower() in BINARY_EXTS:
            continue
        out.append(rel)
    return out


def read_staged_text(root: Path, rel: str) -> str | None:
    r = subprocess.run(
        ["git", "-C", str(root), "show", f":{rel}"],
        capture_output=True, check=False,
    )
    if r.returncode != 0 or b"\x00" in r.stdout:
        return None
    return r.stdout.decode("utf-8", errors="replace")


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None) -> int:
    _ensure_utf8_stdio()
    ap = argparse.ArgumentParser(description="Scan repository files for real IPs, keys, secrets, and personal paths.")
    ap.add_argument("--all", action="store_true", help="Scan all non-binary files under --root")
    ap.add_argument("--staged", action="store_true", help="Scan git staged blobs (for pre-commit hook)")
    ap.add_argument("--root", default=".", help="Repository root directory")
    ap.add_argument("--extra-deny-file", default=os.environ.get("PRIVACY_DENY_FILE") or None,
                    help="Optional local-only file with extra case-insensitive terms to forbid (one per line)")
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    ap.add_argument("paths", nargs="*", help="Explicit files to scan")
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    deny_paths: list[str] = []
    local_deny = root / ".privacy-deny.local"
    if local_deny.is_file():
        deny_paths.append(str(local_deny))
    if args.extra_deny_file:
        deny_paths.append(args.extra_deny_file)

    try:
        extra_terms = load_extra_deny_terms(deny_paths)
    except OSError as exc:
        print(f"error reading --extra-deny-file: {exc}", file=sys.stderr)
        return 2

    findings: list[dict] = []
    scanned = 0

    try:
        if args.staged:
            for rel in get_staged_relpaths(root):
                txt = read_staged_text(root, rel)
                if txt is None:
                    continue
                scanned += 1
                findings.extend(scan_text(rel, txt, extra_terms))
        elif args.all or not args.paths:
            for p in iter_all_files(root):
                try:
                    raw = p.read_bytes()
                except OSError:
                    continue
                if b"\x00" in raw:
                    continue
                scanned += 1
                rel = p.relative_to(root).as_posix()
                findings.extend(scan_text(rel, raw.decode("utf-8", errors="replace"), extra_terms))
        else:
            for raw_p in args.paths:
                p = Path(raw_p).resolve()
                if not p.is_file():
                    continue
                raw = p.read_bytes()
                if b"\x00" in raw:
                    continue
                scanned += 1
                try:
                    rel = p.relative_to(root).as_posix()
                except ValueError:
                    rel = str(p)
                findings.extend(scan_text(rel, raw.decode("utf-8", errors="replace"), extra_terms))
    except Exception as exc:
        print(f"privacy-lint error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({"ok": not findings, "scanned_files": scanned, "findings": findings}, ensure_ascii=False, indent=2))
    else:
        if findings:
            print(f"[FAIL] privacy-lint found {len(findings)} issue(s) across {scanned} file(s):")
            for f in findings:
                print(f"  {f['file']}:{f['line']} [{f['rule']}] {f['detail']}")
        else:
            print(f"[PASS] privacy-lint clean ({scanned} file(s) scanned)")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())

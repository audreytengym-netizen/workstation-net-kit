#!/usr/bin/env python3
"""wnk-cli.py — Cross-platform Python subcommand dispatcher for bin/wnk.cmd (stdlib only)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BIN_DIR = Path(__file__).resolve().parent

SCRIPT_MAP: dict[str, tuple[str, list[str]]] = {
    "render": ("wnk-render.py", []),
    "import-mihomo": ("wnk-import.py", []),
    "plan": ("wnk-safe-apply.py", ["plan"]),
    "apply": ("wnk-safe-apply.py", ["apply"]),
    "confirm": ("wnk-safe-apply.py", ["confirm"]),
    "rollback": ("wnk-safe-apply.py", ["rollback"]),
    "recover-if-expired": ("wnk-safe-apply.py", ["recover-if-expired"]),
    "chrome-policy": ("wnk-safe-apply.py", ["chrome-policy"]),
    "verify": ("wnk-verify.py", []),
    "doctor": ("wnk-env.py", ["doctor"]),
    "install": ("wnk-env.py", ["install"]),
    "fleet": ("wnk-fleet-probe.py", []),
    "widget": ("wnk-ui.py", []),
    "ui": ("wnk-ui.py", []),
    "app-guard": ("wnk-app-guard.py", []),
    "mesh": ("wnk-mesh.py", []),
    "lint": ("wnk-privacy-lint.py", []),
}


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0].lower() in ("-h", "--help", "help"):
        print("Usage: wnk <render|import-mihomo|plan|apply|confirm|rollback|recover-if-expired|chrome-policy|verify|doctor|install|fleet|widget|ui|app-guard|mesh|lint|lock-config|unlock-config> [args...]")
        return 0

    cmd = args[0].lower()
    rest = args[1:]

    if cmd in ("lock-config", "unlock-config"):
        if not rest:
            print(f"usage: wnk {cmd} <file>", file=sys.stderr)
            return 2
        target = os.path.expanduser(rest[0])
        if os.name == "nt":
            flag = "+R" if cmd == "lock-config" else "-R"
            rc = subprocess.call(["attrib", flag, target])
        elif sys.platform == "darwin":
            flag = "uchg" if cmd == "lock-config" else "nouchg"
            rc = subprocess.call(["chflags", flag, target])
        else:
            flag = "+i" if cmd == "lock-config" else "-i"
            rc = subprocess.call(["sudo", "chattr", flag, target])
        if rc == 0:
            action = "Locked" if cmd == "lock-config" else "Unlocked"
            print(f"[OK] {action}: {target}")
        return rc

    if cmd not in SCRIPT_MAP:
        print(f"error: unknown wnk subcommand: {cmd}", file=sys.stderr)
        return 2

    script_name, prefix = SCRIPT_MAP[cmd]
    script_path = BIN_DIR / script_name
    return subprocess.call([sys.executable, "-B", str(script_path), *prefix, *rest])


if __name__ == "__main__":
    raise SystemExit(main())

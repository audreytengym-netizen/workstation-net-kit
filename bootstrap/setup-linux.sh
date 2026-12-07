#!/usr/bin/env bash
# bootstrap/setup-linux.sh — Independent Linux (Ubuntu/Debian) workstation / server setup.
#
# Safe by default: checks eBPF/BTF/cgroup2 prerequisites for ProxyBridge, links CLI + privacy hook,
# initializes machine.json, and renders configs + Chrome managed policy WITHOUT modifying root files.
#
# Usage:
#   ./bootstrap/setup-linux.sh [--name workstation-linux] [--remote-desktop sunlogin|todesk|rustdesk|none] [--port 7897]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="$(hostname -s | tr '[:upper:]' '[:lower:]')"
REMOTE_DESKTOP="sunlogin"
PORT="7897"

while [ $# -gt 0 ]; do
  case "$1" in
    --name)           [ $# -ge 2 ] || { echo "Missing value for --name" >&2; exit 2; }; NAME="$2"; shift 2 ;;
    --remote-desktop) [ $# -ge 2 ] || { echo "Missing value for --remote-desktop" >&2; exit 2; }; REMOTE_DESKTOP="$2"; shift 2 ;;
    --port)           [ $# -ge 2 ] || { echo "Missing value for --port" >&2; exit 2; }; PORT="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

echo "== workstation-net-kit :: Linux standalone setup =="

# 1. Link CLI & install privacy pre-commit hook
mkdir -p "$HOME/.local/bin" "$HOME/.config/workstation-net-kit/rendered"
chmod +x "$REPO_ROOT/bin/wnk" "$REPO_ROOT"/bin/wnk-*.py "$REPO_ROOT/githooks/pre-commit"
ln -sfn "$REPO_ROOT/bin/wnk" "$HOME/.local/bin/wnk"
if [ -d "$REPO_ROOT/.git" ]; then
  git -C "$REPO_ROOT" config core.hooksPath githooks
  echo "[OK] Installed git privacy pre-commit hook (githooks/pre-commit)"
fi
echo "[OK] Linked CLI: $HOME/.local/bin/wnk"

# 2. Initialize machine.json & render previews
CFG="$HOME/.config/workstation-net-kit/machine.json"
OUT="$HOME/.config/workstation-net-kit/rendered"
"$REPO_ROOT/bin/wnk" init --name "$NAME" --os linux --router proxybridge --remote-desktop "$REMOTE_DESKTOP" --port "$PORT" --config "$CFG"
"$REPO_ROOT/bin/wnk" render --config "$CFG" --target all --os linux --out "$OUT"
"$REPO_ROOT/bin/wnk" chrome-policy --config "$CFG" > "$OUT/chrome-managed-policy.json"
echo "[RENDERED] $OUT/chrome-managed-policy.json"

# 3. Prerequisite checks (including ProxyBridge eBPF hard requirements)
echo
echo "== Prerequisite checks =="
KVER="$(uname -r)"
echo "  Kernel: $KVER"
if grep -qi microsoft /proc/version 2>/dev/null; then
  echo "  [WARN] WSL detected! Linux ProxyBridge eBPF does NOT work inside WSL1/WSL2; run ProxyBridge on Windows host instead."
else
  if [ -f /sys/kernel/btf/vmlinux ]; then
    echo "  [OK] Kernel BTF present (/sys/kernel/btf/vmlinux)"
  else
    echo "  [WARN] /sys/kernel/btf/vmlinux missing — ProxyBridge eBPF requires Kernel >= 5.11 with CONFIG_DEBUG_INFO_BTF=y"
  fi
  CG="$(stat -fc %T /sys/fs/cgroup 2>/dev/null || echo unknown)"
  if [ "$CG" = "cgroup2fs" ]; then
    echo "  [OK] cgroup v2 active (cgroup2fs)"
  else
    echo "  [WARN] /sys/fs/cgroup is '$CG' (ProxyBridge eBPF requires cgroup2fs)"
  fi
fi

MIHOMO_BIN="$(command -v verge-mihomo 2>/dev/null || command -v mihomo 2>/dev/null || true)"
if [ -n "$MIHOMO_BIN" ]; then
  echo "  [OK] mihomo core found: $MIHOMO_BIN"
else
  echo "  [TODO] Install mihomo / verge-mihomo binary (github.com/MetaCubeX/mihomo/releases)"
fi

if command -v tailscale >/dev/null 2>&1; then
  echo "  [OK] tailscale CLI found (remember: keep Exit Node OFF when local mihomo runs)"
else
  echo "  [INFO] tailscale not installed (https://tailscale.com/download/linux)"
fi

echo
echo "== Next steps =="
echo "  1. Fill your VPS nodes in ~/.config/workstation-net-kit/vps-nodes.yaml and re-render mihomo:"
echo "       wnk render --config \"$CFG\" --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml --target mihomo --out \"$OUT\""
echo "  2. Validate (note: use verge-mihomo if installed, and avoid \`sudo bash ~/...\` which expands to /root):"
echo "       mkdir -p ~/.config/mihomo-split && \"\${MIHOMO_BIN:-mihomo}\" -t -f \"$OUT/mihomo-config.yaml\" && cp \"$OUT/mihomo-config.yaml\" ~/.config/mihomo-split/config.yaml && wnk lock-config ~/.config/mihomo-split/config.yaml"
echo "  3. Deploy Chrome & Chromium managed WebRTC/DoH policy to BOTH directories (if installed):"
echo "       sudo install -Dm644 \"$OUT/chrome-managed-policy.json\" /etc/opt/chrome/policies/managed/wnk-hygiene.json"
echo "       sudo install -Dm644 \"$OUT/chrome-managed-policy.json\" /etc/chromium/policies/managed/wnk-hygiene.json"
echo "  4. For headless ProxyBridge fail-closed routing (default service waits for GUI unless --profile is passed):"
echo "       sudo ProxyBridge --profile \"$OUT/safe-failclosed.pbprofile\""
echo "  5. Source unconditional fail-closed env ($OUT/proxy-env.sh) in ~/.bashrc / ~/.profile / /etc/environment."
echo "  6. Run deterministic gate check:"
echo "       wnk verify --config \"$CFG\" --gate --pretty"

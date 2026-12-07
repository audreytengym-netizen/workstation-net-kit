#!/usr/bin/env bash
# bootstrap/setup-macos.sh — Independent macOS (14+ Sonoma/Sequoia) workstation setup.
#
# Safe by default: initializes config, renders templates, installs CLI + privacy pre-commit hook,
# and checks prerequisites WITHOUT mutating your live system proxy until you explicitly run `wnk apply`.
#
# Usage:
#   ./bootstrap/setup-macos.sh [--name macbook] [--remote-desktop sunlogin|todesk|rustdesk|none] [--port 7897]
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="$((scutil --get LocalHostName 2>/dev/null || hostname -s) | tr '[:upper:]' '[:lower:]')"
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

echo "== workstation-net-kit :: macOS standalone setup =="

# 1. Link CLI & install privacy pre-commit hook
mkdir -p "$HOME/.local/bin" "$HOME/.config/workstation-net-kit/rendered"
chmod +x "$REPO_ROOT/bin/wnk" "$REPO_ROOT"/bin/wnk-*.py "$REPO_ROOT/githooks/pre-commit"
ln -sfn "$REPO_ROOT/bin/wnk" "$HOME/.local/bin/wnk"
if [ -d "$REPO_ROOT/.git" ]; then
  git -C "$REPO_ROOT" config core.hooksPath githooks
  echo "[OK] Installed git privacy pre-commit hook (githooks/pre-commit)"
fi
echo "[OK] Linked CLI: $HOME/.local/bin/wnk"

# 2. Initialize machine.json (idempotent)
CFG="$HOME/.config/workstation-net-kit/machine.json"
"$REPO_ROOT/bin/wnk" init --name "$NAME" --os darwin --router antify --remote-desktop "$REMOTE_DESKTOP" --port "$PORT" --config "$CFG"

# 3. Render preview configs (mihomo, Antify blueprint, fail-closed shell env)
OUT="$HOME/.config/workstation-net-kit/rendered"
"$REPO_ROOT/bin/wnk" render --config "$CFG" --target all --os darwin --out "$OUT"

# 4. Non-intrusive prerequisite checks (NEVER invoke /Applications/Tailscale.app/Contents/MacOS/Tailscale!)
echo
echo "== Prerequisite checks =="
if [ -x /usr/bin/python3 ]; then
  echo "  [OK] System Python: $(/usr/bin/python3 --version) (used by wnk to avoid Homebrew SSL cert issues)"
else
  echo '  [WARN] /usr/bin/python3 missing; install Xcode Command Line Tools (`xcode-select --install`)'
fi

if command -v mihomo >/dev/null 2>&1; then
  echo "  [OK] mihomo found: $(command -v mihomo)"
else
  echo '  [TODO] Install mihomo (e.g. `brew install mihomo`) and place your real VPS nodes in ~/.config/mihomo-split/config.yaml'
fi

if [ -d /Applications/Antify.app ]; then
  if systemextensionsctl list 2>/dev/null | grep -i "antify" | grep -qi "activated enabled"; then
    echo "  [OK] Antify.app installed and Network Extension is activated enabled"
  else
    echo "  [TODO] Antify.app is installed; open it and approve Network Extension in System Settings -> Login Items & Extensions"
  fi
else
  echo "  [TODO] Optional per-app Kill Switch (macOS 14+): install Antify (closed-source):"
  echo "         brew tap cyberlesterr/antify"
  echo "         brew trust --cask cyberlesterr/antify/antify"
  echo "         brew install --cask antify"
fi

if [ -d /Applications/Tailscale.app ]; then
  echo "  [OK] Tailscale.app installed (note: wnk reads WidgetStatusData.json passively to avoid GUI restart loops)"
else
  echo "  [INFO] Tailscale.app not installed (install from App Store / tailscale.com if you want remote/mesh access)"
fi

echo
echo "== Next steps (manual review before going live) =="
echo "  1. Copy templates/vps-nodes.example.yaml to ~/.config/workstation-net-kit/vps-nodes.yaml and fill YOUR VPS nodes."
echo "  2. Re-render with your nodes:"
echo "       wnk render --config \"$CFG\" --nodes-file ~/.config/workstation-net-kit/vps-nodes.yaml --target mihomo --out \"$OUT\""
echo "  3. Validate mihomo config, copy to ~/.config/mihomo-split/config.yaml, start mihomo, then lock it:"
echo "       mkdir -p ~/.config/mihomo-split && mihomo -t -f \"$OUT/mihomo-config.yaml\" && cp \"$OUT/mihomo-config.yaml\" ~/.config/mihomo-split/config.yaml && wnk lock-config ~/.config/mihomo-split/config.yaml"
echo "  4. Add unconditional fail-closed shell env from $OUT/proxy-env.sh to ~/.zshenv (NEVER wrap in \`nc -z\`)."
echo "  5. Apply system proxy & browser hygiene safely with 60s rollback fuse:"
echo "       wnk plan --config \"$CFG\""
echo "       wnk apply --config \"$CFG\" --fuse 60"
echo "       # Open a NEW terminal window and run the printed \`confirm\` command!"
echo "  6. Verify everything:"
echo "       wnk verify --config \"$CFG\" --gate --pretty"

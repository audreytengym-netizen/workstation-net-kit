#!/usr/bin/env bash
set -euo pipefail

# Install native Linux GTK3+Cairo desktop pet widget (single-instance, zero pip deps)
# Usage:
#   ./widgets/linux/install-linux-widget.sh [--autostart] [--launch]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
TARGET_PY="${SCRIPT_DIR}/ward_widget.py"
BIN_DIR="${HOME}/.local/bin"
LAUNCHER="${BIN_DIR}/wnk-ward-widget"
AUTOSTART_DIR="${HOME}/.config/autostart"
DESKTOP_FILE="${AUTOSTART_DIR}/workstation-net-kit-ward.desktop"

AUTOSTART=0
LAUNCH=0
for arg in "$@"; do
  case "$arg" in
    --autostart) AUTOSTART=1 ;;
    --launch) LAUNCH=1 ;;
    -h|--help)
      echo "Usage: $0 [--autostart] [--launch]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

chmod +x "${TARGET_PY}"
mkdir -p "${BIN_DIR}"
cat > "${LAUNCHER}" <<EOF
#!/usr/bin/env bash
export WNK_REPO_DIR="${REPO_DIR}"
exec /usr/bin/python3 -B "${TARGET_PY}" "\$@"
EOF
chmod +x "${LAUNCHER}"
echo "[ok] Installed launcher: ${LAUNCHER}"

if [ "${AUTOSTART}" -eq 1 ]; then
  mkdir -p "${AUTOSTART_DIR}"
  cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Type=Application
Name=workstation-net-kit WardWidget
Comment=Floating desktop pet & split-proxy anti-leak monitor
Exec=${LAUNCHER}
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
  echo "[ok] Installed XDG autostart entry: ${DESKTOP_FILE}"
fi

if [ "${LAUNCH}" -eq 1 ]; then
  if [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; then
    nohup "${LAUNCHER}" >/dev/null 2>&1 &
    echo "[ok] Launched WardWidget (single-instance guarded)."
  else
    echo "[warn] No DISPLAY/WAYLAND_DISPLAY in current shell; launch skipped (autostart will start it on desktop login)."
  fi
fi

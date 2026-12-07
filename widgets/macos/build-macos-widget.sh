#!/usr/bin/env bash
# Build optional native macOS menu-bar & floating mini-widget (WardWidget.app).
# Does NOT auto-launch or install a LaunchAgent; prints an optional LaunchAgent snippet instead.
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "error: build-macos-widget.sh is for macOS only." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
OUT_DIR="${HOME}/Applications"
BUNDLE_ID="dev.workstation-net-kit.ward-widget"
APP_NAME="WardWidget"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --out) OUT_DIR="$2"; shift 2 ;;
    --bundle-id) BUNDLE_ID="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--out DIR] [--bundle-id ID]"
      exit 0
      ;;
    *) echo "Unknown flag: $1" >&2; exit 2 ;;
  esac
done

APP_BUNDLE="${OUT_DIR%/}/${APP_NAME}.app"
MACOS_DIR="${APP_BUNDLE}/Contents/MacOS"
mkdir -p "$MACOS_DIR"

echo "[1/3] Compiling ${APP_NAME}.swift (SwiftUI + AppKit, single-instance guarded)..."
swiftc -O -parse-as-library \
  -framework AppKit -framework SwiftUI \
  "${SCRIPT_DIR}/WardWidget.swift" \
  -o "${MACOS_DIR}/${APP_NAME}"

echo "[2/3] Writing Info.plist (LSUIElement=true, WNKRepoDir=${REPO_ROOT})..."
cat > "${APP_BUNDLE}/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>${APP_NAME}</string>
  <key>CFBundleIdentifier</key>
  <string>${BUNDLE_ID}</string>
  <key>CFBundleName</key>
  <string>${APP_NAME}</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0.0</string>
  <key>CFBundleVersion</key>
  <string>1</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>WNKRepoDir</key>
  <string>${REPO_ROOT}</string>
</dict>
</plist>
PLIST

echo "[3/3] Ad-hoc signing ${APP_BUNDLE}..."
codesign --force --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true

cat <<EOF

Built: ${APP_BUNDLE}
Launch manually (single-instance protected — running twice will not spawn duplicates):
  open "${APP_BUNDLE}"

Optional LaunchAgent (~/Library/LaunchAgents/${BUNDLE_ID}.plist):
  Use RunAtLoad=true and KeepAlive=false so macOS starts it once at login without
  fighting manual quits or spawning duplicate instances.
EOF

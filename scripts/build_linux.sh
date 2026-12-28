#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$ROOT_DIR"

UNAME_M="$(uname -m)"
case "$UNAME_M" in
  aarch64|arm64)
    ARCH_TAG="arm64"
    MULTIARCH="aarch64-linux-gnu"
    ;;
  x86_64|amd64)
    ARCH_TAG="x64"
    MULTIARCH="x86_64-linux-gnu"
    ;;
  *)
    ARCH_TAG="$UNAME_M"
    MULTIARCH="${UNAME_M}-linux-gnu"
    ;;
esac

echo "==> Building standalone Linux (${ARCH_TAG} / ${UNAME_M}) bundle with PyInstaller..."

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pyinstaller --noconfirm --clean packaging/chrome_multi_profile.spec

# Verify host-ABI-sensitive libs are NOT shadowed inside the bundle
if find dist/ChromeMultiProfile -maxdepth 4 \( -name 'libglib-2.0.so*' -o -name 'libmount.so*' -o -name 'libqgtk3.so' \) | grep -q .; then
  echo "ERROR: libglib-2.0, libmount, or libqgtk3 was unexpectedly bundled!"
  exit 1
fi
if [ -e "/lib/${MULTIARCH}/libxcb-cursor.so.0" ] || [ -e "/usr/lib/${MULTIARCH}/libxcb-cursor.so.0" ]; then
  if [ ! -e dist/ChromeMultiProfile/_internal/libxcb-cursor.so.0 ]; then
    echo "ERROR: libxcb-cursor.so.0 was not bundled into _internal/!"
    exit 1
  fi
fi

# Add double-click launcher (.desktop), icon, and Desktop/App-Menu shortcut installer for Ubuntu
cp -f src/cmp_app/assets/app_icon.png dist/ChromeMultiProfile/app_icon.png

cat > dist/ChromeMultiProfile/ChromeMultiProfile.desktop << 'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=Chrome Multi-Profile Manager
Comment=Quản lý nhiều Chrome Profile kèm Proxy & GitHub Extension
Exec=bash -c 'cd "$(dirname "%k")" && exec ./ChromeMultiProfile'
Icon=web-browser
Terminal=false
Categories=Network;WebBrowser;Utility;
StartupNotify=true
EOF
chmod +x dist/ChromeMultiProfile/ChromeMultiProfile.desktop

cat > dist/ChromeMultiProfile/create_desktop_shortcut.sh << 'EOF'
#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_BIN="$APP_DIR/ChromeMultiProfile"
APP_ICON="$APP_DIR/app_icon.png"

if [ ! -x "$APP_BIN" ]; then
  chmod +x "$APP_BIN" 2>/dev/null || true
fi

write_desktop_file() {
  local target="$1"
  mkdir -p "$(dirname "$target")"
  cat > "$target" << DESKTOP_EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=Chrome Multi-Profile Manager
Comment=Quản lý nhiều Chrome Profile kèm Proxy & GitHub Extension
Path=$APP_DIR
Exec="$APP_BIN"
Icon=$APP_ICON
Terminal=false
Categories=Network;WebBrowser;Utility;
StartupNotify=true
DESKTOP_EOF
  chmod +x "$target"
  if command -v gio >/dev/null 2>&1; then
    gio set "$target" metadata::trusted true 2>/dev/null || true
  fi
}

# Update local .desktop with absolute Exec & Icon paths
write_desktop_file "$APP_DIR/ChromeMultiProfile.desktop"

# Install into Ubuntu Application Menu
write_desktop_file "${HOME}/.local/share/applications/ChromeMultiProfile.desktop"

# Install onto Desktop if ~/Desktop exists
if [ -d "${HOME}/Desktop" ]; then
  write_desktop_file "${HOME}/Desktop/ChromeMultiProfile.desktop"
  echo "Da tao bieu tuong Desktop: ${HOME}/Desktop/ChromeMultiProfile.desktop"
fi

echo "Da cai dat shortcut vao Menu ung dung va thu muc hien tai."
echo "Ban co the nhap dup (double-click) vao 'Chrome Multi-Profile Manager' de chay!"
EOF
chmod +x dist/ChromeMultiProfile/create_desktop_shortcut.sh

echo ""
echo "Build complete: dist/ChromeMultiProfile/ChromeMultiProfile"

# Package into single .tar.gz for distribution
ARCHIVE_PATH="dist/ChromeMultiProfile-linux-${ARCH_TAG}.tar.gz"
tar -czf "$ARCHIVE_PATH" -C dist ChromeMultiProfile
echo "Archive created: ${ARCHIVE_PATH}"

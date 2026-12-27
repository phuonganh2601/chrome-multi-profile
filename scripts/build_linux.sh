#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$ROOT_DIR"

echo "==> Building standalone Linux bundle with PyInstaller..."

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
if [ -e /lib/x86_64-linux-gnu/libxcb-cursor.so.0 ] || [ -e /usr/lib/x86_64-linux-gnu/libxcb-cursor.so.0 ]; then
  if [ ! -e dist/ChromeMultiProfile/_internal/libxcb-cursor.so.0 ]; then
    echo "ERROR: libxcb-cursor.so.0 was not bundled into _internal/!"
    exit 1
  fi
fi

echo ""
echo "Build complete: dist/ChromeMultiProfile/ChromeMultiProfile"

# Optional: package into .tar.gz for distribution
tar -czf dist/ChromeMultiProfile-linux-x64.tar.gz -C dist ChromeMultiProfile
echo "Archive created: dist/ChromeMultiProfile-linux-x64.tar.gz"

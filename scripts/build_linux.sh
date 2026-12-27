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

echo ""
echo "Build complete: dist/ChromeMultiProfile/ChromeMultiProfile"

# Optional: package into .tar.gz for distribution
tar -czf dist/ChromeMultiProfile-linux-x64.tar.gz -C dist ChromeMultiProfile
echo "Archive created: dist/ChromeMultiProfile-linux-x64.tar.gz"

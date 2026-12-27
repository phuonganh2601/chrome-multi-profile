#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$ROOT_DIR"

echo "==> Setting up Chrome Multi-Profile Manager on Linux/Ubuntu..."

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: python3 not found. Install via: sudo apt install python3 python3-venv python3-pip"
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  echo "Warning: git not found. Install via: sudo apt install git (needed for GitHub extension sync)"
fi

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi

.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

echo ""
echo "Setup complete! Run the app with:"
echo "  .venv/bin/python main.py"

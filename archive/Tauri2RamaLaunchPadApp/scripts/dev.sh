#!/usr/bin/env bash
# Run the desktop app in development mode (Vite dev server + Tauri).
set -euo pipefail
cd "$(dirname "$0")/.."
pnpm install
cargo tauri dev

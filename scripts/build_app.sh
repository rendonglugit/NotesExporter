#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export PYINSTALLER_CONFIG_DIR="$(pwd)/.pyinstaller_cache"

uv run pyinstaller \
  --noconfirm \
  --clean \
  --windowed \
  --name "NotesExporter" \
  --osx-bundle-identifier "com.notes-exporter.app" \
  --add-data "src/notes_exporter/ui.html:notes_exporter" \
  --hidden-import "Vision" \
  --hidden-import "Foundation" \
  --paths "src" \
  scripts/app_entry.py

echo ""
echo "✅ 打包完成: $(pwd)/dist/NotesExporter.app"
echo "你可以直接双击运行，或将其拖入「应用程序 (/Applications)」文件夹。"

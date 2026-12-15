# NotesExporter — Apple Notes Dual-Format Exporter

English | [简体中文](README.zh-CN.md)

Export macOS **Apple Notes** into two complementary formats simultaneously:

1. **Human-Readable HTML Archive (`html/`)**
   - Self-contained `.html` files preserving rich text formatting, colors, checklists, tables, code blocks, and media.
   - Images are **automatically compressed to 75%-quality lossy WebP** and embedded as Base64 Data URIs, keeping every HTML file portable and compact.
   - Includes a searchable offline portal (`html/index.html`) with folder navigation and instant full-text filtering.
2. **AI-Ready Markdown Knowledge Base (`ai/`)**
   - Structured `.md` files with YAML frontmatter (`id`, `title`, `folder`, `tags`, `created_at`, `updated_at`, `attachments`).
   - Global `ai/INDEX.md` directory for Cursor, Claude, ChatGPT, and RAG pipelines.
   - Optional **100% offline Apple Vision OCR** & PDF text extraction via PyObjC (`Vision.VNRecognizeTextRequest`), appending extracted text directly below attachment links.

---

## Features

- **Read-Only & Non-Destructive**: Copies `NoteStore.sqlite` into a temporary snapshot before parsing—never modifies your live Apple Notes database.
- **Incremental Sync & Safe Archival**: Tracks modification timestamps in `.sync_state.json`; deleted notes are moved to `_archived/` instead of being permanently deleted.
- **Bilingual Desktop GUI (`NotesExporter.app`)**: Built-in English / 简体中文 switcher, guided Full Disk Access setup, folder checkboxes, live progress logs, and one-click buttons to open the HTML portal, AI folder, or export root.
- **CLI & Background Scheduling**: Full-featured CLI (`notes-export`) and `launchd` background auto-sync (`notes-export schedule install`).

---

## Quick Start (Desktop App)

1. Download `NotesExporter-v0.1.0-macOS-arm64.zip` from **Releases**, unzip it, and move `NotesExporter.app` to `/Applications`.
2. Right-click `NotesExporter.app` → **Open** (first launch only).
3. If prompted for permission, click **Open System Settings** in the app, enable **Full Disk Access** for `NotesExporter`, reopen the app, and click **Start Exporting Notes**.

---

## Developer Setup & CLI Usage

Requires macOS 13+ and Python 3.11+ (`uv` recommended):

```bash
# Install dependencies
uv sync --extra dev

# Launch the bilingual desktop GUI
uv run notes-export-gui

# Or run via CLI
uv run notes-export export --output ~/NotesExport --ocr

# Filter by folder or tag
uv run notes-export export -f Work -t idea

# Install hourly launchd background sync
uv run notes-export schedule install --interval 3600

# Build standalone macOS .app bundle
./scripts/build_app.sh
```

## License

MIT

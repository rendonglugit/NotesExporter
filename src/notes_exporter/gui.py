"""Desktop WebView GUI entrypoint for Apple Notes Exporter."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

import webview

from .db import DEFAULT_NOTES_GROUP_DIR, NotesAccessError, inspect_notes_access
from .sync import run_sync


class NotesExporterApi:
    """JS-to-Python bridge exposed to the WKWebView UI."""

    def __init__(self, notes_dir: Path = DEFAULT_NOTES_GROUP_DIR) -> None:
        self.notes_dir = notes_dir
        self._window: Optional[webview.Window] = None
        self._lock = threading.Lock()

    def attach_window(self, window: webview.Window) -> None:
        self._window = window

    def get_default_output_dir(self) -> str:
        return str((Path.home() / "NotesExport").resolve())

    def inspect_access(self) -> dict:
        return inspect_notes_access(notes_dir=self.notes_dir)

    def pick_output_folder(self) -> Optional[str]:
        if self._window is None:
            return None
        result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if result and len(result) > 0:
            return str(result[0])
        return None

    def open_full_disk_access_settings(self) -> None:
        subprocess.run(
            [
                "open",
                "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
            ],
            check=False,
        )

    def open_html_portal(self, output_dir: str) -> None:
        index_html = Path(output_dir).expanduser().resolve() / "html" / "index.html"
        if index_html.exists():
            subprocess.run(["open", str(index_html)], check=False)

    def open_ai_folder(self, output_dir: str) -> None:
        ai_dir = Path(output_dir).expanduser().resolve() / "ai"
        if ai_dir.exists():
            subprocess.run(["open", str(ai_dir)], check=False)

    def open_output_folder(self, output_dir: str) -> None:
        out_dir = Path(output_dir).expanduser().resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(out_dir)], check=False)

    def open_export_log(self, output_dir: str) -> None:
        log_file = Path(output_dir).expanduser().resolve() / ".logs" / "export.log"
        if log_file.exists():
            subprocess.run(["open", str(log_file)], check=False)

    def start_export(
        self,
        output_dir: str,
        folders: Optional[list[str]],
        enable_ocr: bool,
        force: bool,
    ) -> dict:
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "error": "已有导出任务正在进行中"}

        try:
            def on_progress(cur: int, total: int, title: str) -> None:
                if self._window is not None:
                    safe_title = json.dumps(title, ensure_ascii=False)
                    self._window.evaluate_js(f"updateProgress({cur}, {total}, {safe_title})")

            report = run_sync(
                output_dir=Path(output_dir),
                notes_dir=self.notes_dir,
                folders=folders,
                enable_ocr=enable_ocr,
                force=force,
                progress_cb=on_progress,
            )
            return {
                "ok": True,
                "report": {
                    "total_scanned": report.total_scanned,
                    "exported_new": report.exported_new,
                    "exported_updated": report.exported_updated,
                    "skipped_unchanged": report.skipped_unchanged,
                    "archived_deleted": report.archived_deleted,
                    "locked_notes": report.locked_notes,
                },
            }
        except NotesAccessError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._lock.release()


def _resolve_ui_path() -> Path:
    direct = Path(__file__).with_name("ui.html")
    if direct.exists():
        return direct
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "notes_exporter" / "ui.html"
        if bundled.exists():
            return bundled
    return direct


def main() -> None:
    ui_path = _resolve_ui_path()
    api = NotesExporterApi()
    window = webview.create_window(
        title="Mac 备忘录导出助手",
        url=ui_path.as_uri(),
        js_api=api,
        width=820,
        height=760,
        min_size=(680, 620),
    )
    api.attach_window(window)
    webview.start()


if __name__ == "__main__":
    main()

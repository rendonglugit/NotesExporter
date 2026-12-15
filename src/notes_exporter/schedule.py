"""macOS launchd background schedule helper."""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

PLIST_LABEL = "com.notes-exporter.autosync"
LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"


def get_plist_path() -> Path:
    return LAUNCH_AGENTS_DIR / f"{PLIST_LABEL}.plist"


def install_schedule(
    output_dir: Path,
    interval_seconds: int = 3600,
    enable_ocr: bool = False,
) -> Path:
    """Create and load a user LaunchAgent for periodic incremental sync."""
    LAUNCH_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    exe = shutil.which("notes-export")
    if exe:
        program_args = [exe, "export", "--output", str(output_dir.expanduser().resolve())]
    else:
        program_args = [
            sys.executable,
            "-m",
            "notes_exporter.cli",
            "export",
            "--output",
            str(output_dir.expanduser().resolve()),
        ]
    if enable_ocr:
        program_args.append("--ocr")

    log_dir = output_dir.expanduser().resolve() / ".logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    plist_data = {
        "Label": PLIST_LABEL,
        "ProgramArguments": program_args,
        "StartInterval": interval_seconds,
        "RunAtLoad": True,
        "StandardOutPath": str(log_dir / "sync.out.log"),
        "StandardErrorPath": str(log_dir / "sync.err.log"),
    }

    plist_path = get_plist_path()
    with plist_path.open("wb") as f:
        plistlib.dump(plist_data, f)

    subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True, check=False)
    subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, check=False)
    return plist_path


def uninstall_schedule() -> bool:
    """Unload and remove the LaunchAgent plist if present."""
    plist_path = get_plist_path()
    if not plist_path.exists():
        return False
    subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True, check=False)
    plist_path.unlink()
    return True

"""Typer CLI entrypoint for Apple Notes Exporter."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from .db import DEFAULT_NOTES_GROUP_DIR, NotesAccessError
from .schedule import get_plist_path, install_schedule, uninstall_schedule
from .sync import run_sync

app = typer.Typer(
    name="notes-export",
    help="将 Mac 备忘录导出为高还原 HTML 归档与 AI 结构化 Markdown 知识库。",
    no_args_is_help=True,
)
console = Console()


@app.command()
def export(
    output: Path = typer.Option(
        Path("~/NotesExport"),
        "--output",
        "-o",
        help="导出根目录（内部自动生成 html/、ai/、assets/ 与 _archived/）",
    ),
    folder: Optional[list[str]] = typer.Option(
        None,
        "--folder",
        "-f",
        help="按文件夹过滤（可多次指定，例如 -f 工作 -f 学习/AI）",
    ),
    tag: Optional[list[str]] = typer.Option(
        None,
        "--tag",
        "-t",
        help="按标签过滤（可多次指定，例如 -t 灵感）",
    ),
    ocr: bool = typer.Option(
        False,
        "--ocr",
        help="开启 macOS 本地离线 OCR（Vision 框架）与 PDF 文本抽取，增强 AI 版检索能力",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="忽略增量缓存，强制全量重新导出",
    ),
    include_deleted: bool = typer.Option(
        False,
        "--include-deleted",
        help="包含「最近删除」文件夹中的备忘录",
    ),
    no_heic_convert: bool = typer.Option(
        False,
        "--no-heic-convert",
        help="不将 HEIC 图片转换为 JPEG",
    ),
    notes_dir: Path = typer.Option(
        DEFAULT_NOTES_GROUP_DIR,
        "--notes-dir",
        hidden=True,
        help="自定义 Apple Notes Group Container 路径（用于测试）",
    ),
) -> None:
    """增量导出 Mac 备忘录为 HTML 归档与 AI Markdown 知识库。"""
    try:
        with console.status("[bold yellow]正在读取并同步 Apple Notes...[/bold yellow]"):
            report = run_sync(
                output_dir=output,
                notes_dir=notes_dir,
                folders=folder,
                tags=tag,
                enable_ocr=ocr,
                force=force,
                include_deleted=include_deleted,
                convert_heic=not no_heic_convert,
            )
    except NotesAccessError as exc:
        console.print(f"[bold red]访问失败:[/bold red]\n{exc}")
        raise typer.Exit(code=1)

    resolved_out = output.expanduser().resolve()
    table = Table(title="Apple Notes 导出报告")
    table.add_column("项目", style="cyan")
    table.add_column("数量", justify="right", style="bold green")
    table.add_row("扫描备忘录总数", str(report.total_scanned))
    table.add_row("新增导出", str(report.exported_new))
    table.add_row("增量更新", str(report.exported_updated))
    table.add_row("未变更跳过", str(report.skipped_unchanged))
    table.add_row("已删除移入归档 (_archived/)", str(report.archived_deleted))
    table.add_row("跳过加密笔记", str(len(report.locked_notes)))
    console.print(table)

    if report.locked_notes:
        console.print("\n[yellow]以下加密（已加锁）备忘录无法直接解密，已自动跳过：[/yellow]")
        for item in report.locked_notes:
            console.print(f"  • [{item['folder']}] {item['title']}")

    console.print(f"\n[bold green]完成！[/bold green]")
    console.print(f"  🌐 人读 HTML 门户: [link=file://{resolved_out}/html/index.html]{resolved_out}/html/index.html[/link]")
    console.print(f"  🤖 AI 知识库索引: {resolved_out}/ai/INDEX.md")


@app.command()
def gui() -> None:
    """启动图形化桌面界面（适合普通用户直接点击操作）。"""
    from .gui import main as gui_main

    gui_main()


@app.command()
def schedule(
    action: str = typer.Argument(
        "install",
        help="操作类型: install | uninstall | status",
    ),
    output: Path = typer.Option(
        Path("~/NotesExport"),
        "--output",
        "-o",
        help="同步目标目录",
    ),
    interval: int = typer.Option(
        3600,
        "--interval",
        "-i",
        help="自动同步间隔（秒），默认 3600 秒（1 小时）",
    ),
    ocr: bool = typer.Option(
        False,
        "--ocr",
        help="后台同步时是否开启本地 OCR",
    ),
) -> None:
    """配置或管理 macOS launchd 后台自动增量同步任务。"""
    if action == "install":
        plist_path = install_schedule(output_dir=output, interval_seconds=interval, enable_ocr=ocr)
        console.print(f"[green]已安装定时同步任务[/green]: {plist_path} (每 {interval} 秒执行一次)")
    elif action == "uninstall":
        if uninstall_schedule():
            console.print("[yellow]已卸载定时同步任务。[/yellow]")
        else:
            console.print("当前未安装定时同步任务。")
    elif action == "status":
        plist_path = get_plist_path()
        if plist_path.exists():
            console.print(f"[green]定时任务已启用[/green]: {plist_path}")
        else:
            console.print("当前未启用定时同步任务。")
    else:
        console.print(f"[red]未知操作: {action}[/red]，请使用 install / uninstall / status")
        raise typer.Exit(code=1)


if __name__ == "__main__":
    app()

# NotesExporter — Mac 备忘录双格式导出助手

[English](README.md) | 简体中文

一键将 macOS **备忘录（Apple Notes）** 增量导出为两种互补格式：

1. **可供人阅读的 HTML 网页归档（`html/`）**
   - 完整保留富文本排版、文字颜色、待办清单（Checklist）、表格、代码块与内嵌媒体。
   - 内嵌图片自动采用 **75% 质量 WebP 有损压缩** 并以 Base64 写入单文件 HTML，兼顾便携性与体积控制。
   - 附带离线可检索门户 `html/index.html`，双击即可在浏览器中按目录浏览和实时搜索。
2. **可供 AI 使用的 Markdown 知识库（`ai/`）**
   - 每篇笔记包含标准 YAML Frontmatter（`id`、`title`、`folder`、`tags`、`created_at`、`updated_at`、`attachments`）与全局索引 `ai/INDEX.md`，可直接喂给 Cursor、Claude、ChatGPT 或本地 RAG。
   - 可选开启 **纯本地离线 Apple Vision OCR** 与 PDF 文本抽取，自动将图片/扫描件中的文字追加在附件引用下方。

---

## 核心特性

- **只读快照，绝不损毁原库**：先将 `NoteStore.sqlite` 复制到临时目录再解析，安全无副作用。
- **增量同步与删除归档**：通过 `.sync_state.json` 仅更新变更笔记；原备忘录删除后自动移入 `_archived/`，不会误删历史资料。
- **中英文双语桌面图形界面（`NotesExporter.app`）**：支持一键切换中英文、引导授权「完全磁盘访问权限」、勾选文件夹、实时处理日志、以及一键打开 HTML 门户 / AI 目录 / 导出总目录。
- **命令行与定时后台同步**：支持 `notes-export` CLI 与 `launchd` 后台定时增量同步。

---

## 普通用户快速上手

1. 从 **Releases** 下载 `NotesExporter-v0.1.0-macOS-arm64.zip` 并解压，将 `NotesExporter.app` 拖入「应用程序」。
2. 首次打开请 **右键 -> 打开**。
3. 如提示未授权，点击界面上的 **「打开系统设置授权」**，在「完全磁盘访问权限」中勾选 `NotesExporter` 后重开应用，即可一键导出。

---

## 开发者本地运行与打包

需要 macOS 13+ 与 Python 3.11+（推荐使用 `uv`）：

```bash
# 安装依赖
uv sync --extra dev

# 启动桌面图形界面
uv run notes-export-gui

# 命令行导出（可加 --ocr 开启本地离线文字识别）
uv run notes-export export --output ~/NotesExport --ocr

# 按文件夹或标签过滤
uv run notes-export export -f 工作 -t 灵感

# 配置每小时后台自动同步（launchd）
uv run notes-export schedule install --interval 3600

# 打包独立的 Mac .app
./scripts/build_app.sh
```

## 开源协议

MIT

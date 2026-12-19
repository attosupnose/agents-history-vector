# Agents History Vector

[English](README.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

Codex 和 Claude Code 将会话保存在不同的目录中。上次解决问题的对话可能还留在笔记本电脑、虚拟机或 VPS 上。**Agents History Vector 将分散的对话汇集到一个本地 SQLite 文件** `data/agent-logs.db`。即使忘了当时用的是哪台设备或哪个助手，也能搜索全部历史记录。

程序增量读取新记录，保留原始日志。你可以按关键词查找，也可以使用本地向量搜索语义相近的讨论，再查看上下文确认方案是否有效。模型和 SSH 缓存单独存放。

```mermaid
flowchart LR
  A["本地目录和备份"] --> C["增量导入"]
  B["通过 SSH 连接虚拟机或 VPS"] --> C
  C --> D[("单个 SQLite 归档文件<br/>agent-logs.db")]
  D --> E["文本与向量搜索"]
  E --> F["Web · CLI · HTTP API · MCP"]
```

[数据源与 SSH](docs/SOURCES.md) · [备份与迁移](docs/OPERATIONS.md) · [API + MCP](docs/API-MCP.md)

![在示例对话中查找超时问题及后续反馈](docs/images/search-en.png)

## 为什么使用 Agents History Vector

- **还原决策过程。** 从搜索结果查看上下文和会话结尾，按项目、设备、智能体或日期筛选。
- **无需模型即可搜索。** 导入后即可按词或精确子串搜索。还可启用本地语义搜索，找到措辞不同的相关讨论。
- **共用一个索引。** 即使网页服务已关闭，命令行工具和只读 MCP 适配器仍能直接查询 SQLite。也可以通过 SSH 导入其他设备的记录。

## 在 Windows 上快速开始

请安装 Python 3.11 或更高版本，在项目目录打开 PowerShell。以下命令将创建虚拟环境、安装依赖、保留已有配置并打开网页。顶部的 EN 和 RU 按钮可切换英语和俄语，浏览器会记住选择。

```powershell
.\install.ps1
```

如需先检查 `config.json`，请添加 `-NoStart`。在 **Sync → Start sync** 中导入记录。使用示例配置时，未下载模型会跳过向量化。也可按下面的步骤手动安装。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts\requirements.txt
if (-not (Test-Path config.json)) { Copy-Item scripts\config.example.json config.json }
```

编辑 `config.json`，仅保留要索引的数据源，并检查路径。SSH 数据源默认关闭。

```powershell
.\.venv\Scripts\python.exe -m scripts index
.\.venv\Scripts\python.exe -m scripts serve
```

打开[网页界面](http://127.0.0.1:8765)，按 Ctrl+C 停止服务。有新对话时再次运行 `index`。在另一个终端中尝试以下命令，把查询词替换成对话中的短语。

```powershell
.\.venv\Scripts\python.exe -m scripts investigate "timeout" --limit 3
.\.venv\Scripts\python.exe -m scripts health
```

如果 JSONL 的最后一条记录没有以换行符结尾，导入程序会等待写入完成。写入换行符后，请再次运行 `index`。

## 可选的语义搜索

第一条命令下载多语言模型。重复运行第二条命令，逐步为更多消息建立向量索引。此时仍可使用文本搜索。

```powershell
.\.venv\Scripts\python.exe scripts\prepare_model.py
.\.venv\Scripts\python.exe -m scripts vectors --max-seconds 240
```

## 跨设备归档

每个助手的 `agents.<agent>.sources` 都可以配置多个来源，包括本地目录、挂载的备份、其他电脑、VPS 和虚拟机。以下示例可替换 `agents.codex.sources`。每个来源使用唯一的 `id`，每台设备使用固定的 `machine` 标识。

```json
[
  {"id":"desktop","type":"local","machine":"local","paths":["~/.codex/sessions","~/.codex/archived_sessions"]},
  {"id":"vps-codex","type":"ssh","machine":"vps","host":"my-vps","shell":"posix","python":"python3","paths":["~/.codex/sessions"]},
  {"id":"vm-codex","type":"ssh","machine":"dev-vm","host":"my-vm","shell":"cmd","python":"python","paths":["~/.codex/sessions"]}
]
```

远程主机需要安装 Python。请为索引账户配置无需交互的 SSH 密钥登录，并替换示例中的 SSH 别名。Windows 虚拟机可使用 `shell: "cmd"` 和 `python: "python"`。可选字段 `virtualbox_vm` 用于检查本地 VirtualBox 虚拟机状态。私钥应保存在项目外。远程日志会复制到本机。

## Windows 定时索引和网页自启动

打开 **Sync → Indexing schedule**，选择时间并点击 **Apply schedule**。默认时段为 **03:00–07:00 UTC**，也可选择服务器本地时间。每天运行一次，导入变更并建立向量索引，直到队列清空或时段结束。Windows 用户需要保持登录。点击 **Disable** 删除任务。

![示例数据的计划设置](docs/images/sync-en.png)

```json
{"schedule_window":{"timezone":"UTC","start_hour":3,"end_hour":7}}
```

也可编辑 `config.json` 后使用命令行（`timezone` 可选 `UTC` 或 `local`）。修改后再次运行 `install`。登录时自动启动网页服务是独立的可选功能。

```powershell
.\.venv\Scripts\python.exe -m scripts schedule install
.\.venv\Scripts\python.exe -m scripts schedule status
# .\.venv\Scripts\python.exe -m scripts schedule remove

.\scripts\autostart.ps1 install
.\scripts\autostart.ps1 status
# .\scripts\autostart.ps1 remove
```

## 隐私

本地 HTTP API 无需密钥，请仅允许本机访问。请勿公开数据库、日志和导出文件。自动脱敏可能遗漏敏感信息。MCP 客户端可能会将检索到的文本发送给模型服务商。

[API + MCP](docs/API-MCP.md) · [config.example.json](scripts/config.example.json) · [MIT 许可证](LICENSE)

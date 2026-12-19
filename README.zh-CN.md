# Agents Memory

[English](README.md) · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

上次在哪里修复了超时问题？修复生效了吗？一次搜索即可查找 Codex、Claude Code 和 Zcode 的对话。打开原始记录，查看用户在收到解决方案后的反馈。

```mermaid
flowchart LR
  A["Codex / Claude Code / Zcode"] --> B["增量导入"]
  B --> C[("SQLite")]
  C --> D["浏览器与 HTTP API"]
  C --> E["CLI"]
  C --> F["只读 MCP"]
```

## 为什么使用 Agents Memory

- **还原决策过程。** 从搜索结果查看上下文和会话结尾，按项目、设备、智能体或日期筛选。
- **无需模型即可搜索。** 导入后即可按词或精确子串搜索。还可启用本地语义搜索，找到措辞不同的相关讨论。
- **共用一个索引。** 即使网页服务已关闭，命令行工具和只读 MCP 适配器仍能直接查询 SQLite。也可以通过 SSH 导入其他设备的记录。

## 在 Windows 上快速开始

请安装 Python 3.11 或更高版本，在项目根目录打开 PowerShell。网页界面和命令行帮助使用俄语。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path config.json)) { Copy-Item config.example.json config.json }
```

编辑 `config.json`，仅保留要索引的数据源，并检查路径。SSH 数据源默认关闭。

```powershell
.\.venv\Scripts\python.exe -m agent_logs index
.\.venv\Scripts\python.exe -m agent_logs serve
```

打开[网页界面](http://127.0.0.1:8765)，按 Ctrl+C 停止服务。有新对话时再次运行 `index`。在另一个终端中尝试以下命令，把查询词替换成对话中的短语。

```powershell
.\.venv\Scripts\python.exe -m agent_logs investigate "timeout" --limit 3
.\.venv\Scripts\python.exe -m agent_logs health
```

如果 JSONL 的最后一条记录没有以换行符结尾，导入程序会等待写入完成。写入换行符后，请再次运行 `index`。

## 可选的语义搜索

第一条命令下载多语言模型。重复运行第二条命令，逐步为更多消息建立向量索引。此时仍可使用文本搜索。

```powershell
.\.venv\Scripts\python.exe verification\prepare_model.py
.\.venv\Scripts\python.exe -m agent_logs vectors --max-seconds 240
```

## 隐私

本地 HTTP API 无需密钥，请仅允许本机访问。请勿公开数据库、日志和导出文件。自动脱敏可能遗漏敏感信息。MCP 客户端可能会将检索到的文本发送给模型服务商。

[俄语 API 指南](API.md) · [config.example.json](config.example.json) · [MIT 许可证](LICENSE)

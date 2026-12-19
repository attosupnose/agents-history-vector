# Connecting computers and archives

[Overview](../README.md) · [Пример на русском](../README.ru.md) · [中文示例](../README.zh-CN.md) · [Operations](OPERATIONS.md)

Start with [the example](../scripts/config.example.json). Edit the private `config.json` in the repository root. Add each location to the corresponding agent's `sources` array. Use the same machine label across agents on one host. Give every source a unique ID.

| Location | Transport | What to configure |
| --- | --- | --- |
| Local PC | `local` | One or more log directories. Relative paths start at the config directory. |
| Mounted backup | `local` | A readable folder, for example `D:/Backups/codex`. Give an independent archive its own machine label. |
| Linux VPS | `ssh` | OpenSSH alias, `shell: "posix"`, remote `python3` and paths on the server. |
| Windows VM | `ssh` | Set `shell` to `cmd` or `powershell` to match the SSH server and provide the remote Python executable. |
| Local VirtualBox guest | `ssh` | Optionally set `virtualbox_vm` to the guest name. The host can check its state with VBoxManage before connecting. |

## Which files to read

| Agent | Typical source |
| --- | --- |
| Codex | `~/.codex/sessions` and `~/.codex/archived_sessions` |
| Claude Code | `~/.claude/projects` |
| Zcode | `database` points to `~/.zcode/cli/db/db.sqlite`, plus `paths` for `~/.zcode/cli/rollout` |

For SSH, the remote account must be able to read those files. The importer runs a Python reader over SSH and keeps a local mirror. The remote machine does not need to run the web UI. The scheduled job uses the Windows account that installed it.

## Bring one source online

1. Keep all other SSH examples disabled. Configure an SSH alias outside the repository. Confirm host identity and key access as the indexing user.
2. For a Linux host, check noninteractive access with `ssh -o BatchMode=yes my-vps python3 --version`. Change the alias and executable as needed.
3. Set `enabled` to `true` for this source. Keep `machine` stable across imports because it namespaces remote sessions. Restart the site after editing sources.
4. Run the following from the repository root. Check the source IDs and import errors, then look for a known phrase with that machine selected in the UI.

```powershell
.\.venv\Scripts\python.exe -m scripts index
.\.venv\Scripts\python.exe -m scripts health
.\.venv\Scripts\python.exe -m scripts investigate "timeout" --machine vps
```

If SSH works interactively but the scheduled import fails, check whether the key is available without a prompt under the scheduled account. For an empty result, check the last successful import, the remote home directory and the selected agent. An unfinished JSONL line is deferred until the writer appends a newline.

Treat mirrors, backups and the database as private. Never include a real log excerpt in a public issue without reviewing it.

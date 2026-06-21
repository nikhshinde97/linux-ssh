# linux-ssh MCP Server

SSH-based remote system management. Gives Claude 20+ tools to connect to Linux servers, run commands, read/write files, manage services, tail logs, and more — all over SSH. Connection profiles are saved locally so you only configure once.

## How it works

- Connection profiles are stored in `~/.linux_mcp_profiles.json`
- Multiple named connections can be active simultaneously
- Supports password auth, SSH key auth, and sudo escalation
- Uses `paramiko` for SSH and `uv` as the Python package manager/runner

## Prerequisites

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/getting-started/installation/) — fast Python package manager
- SSH access to target Linux servers

## Installation

```bash
# 1. Install uv (if not already installed)
# Windows (PowerShell):
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

# 2. Clone / download this folder to C:\linux-mcp-server (or any path)

# 3. uv handles dependencies automatically on first run via pyproject.toml
# Test it manually:
uv --native-tls --directory C:\path\to\linux-ssh run --active linux-mcp-server.py
```

## Claude Desktop Configuration

```json
"linux-ssh": {
  "command": "uv",
  "args": [
    "--native-tls",
    "--directory", "C:\\path\\to\\linux-ssh",
    "run",
    "--active",
    "linux-mcp-server.py"
  ],
  "env": {
    "PYTHONUTF8": "1",
    "PYTHONIOENCODING": "utf-8"
  }
}
```

## Connecting to a Server

Use the `ssh_connect` tool in Claude:

```
Connect to my server:
  host: 192.168.1.10
  username: admin
  password: (your password)
  name: my-server
```

The profile is saved — future sessions use `ssh_connect` with just the `name`.

## Available Tools

| Category | Tools |
|---|---|
| Connection | `ssh_connect`, `ssh_disconnect`, `ssh_list_connections`, `ssh_set_active` |
| Commands | `run_command`, `run_script`, `run_sudo` |
| Files | `file_read`, `file_write`, `file_edit`, `file_delete`, `file_copy`, `file_move`, `file_chmod`, `file_chown` |
| Directories | `dir_list`, `dir_create`, `dir_find` |
| Transfer | `upload_file`, `download_file` |
| Processes | `process_list`, `process_kill` |
| Services | `service_manage` |
| System | `system_info`, `disk_usage`, `env_vars`, `port_check` |
| Logs | `tail_log`, `grep_file` |
| Packages | `package_manage` |
| Cron | `cron_manage` |

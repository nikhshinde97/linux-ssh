#!/usr/bin/env python3
"""
Linux SSH MCP Server
Full-featured MCP server for remote Linux management via SSH.
Supports: command execution, file operations, process management, and more.
"""

import asyncio
import base64
import json
import os
import stat
import time
from io import StringIO
from pathlib import Path
from typing import Any

import paramiko
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

# ── Server instance ──────────────────────────────────────────────────────────
app = Server("linux-ssh-mcp")

# ── SSH connection pool ──────────────────────────────────────────────────────
_connections: dict[str, paramiko.SSHClient] = {}
_active_profile: str | None = None
_profiles: dict[str, dict] = {}


def _load_profiles() -> None:
    """Load saved SSH profiles from ~/.linux_mcp_profiles.json"""
    p = Path.home() / ".linux_mcp_profiles.json"
    if p.exists():
        _profiles.update(json.loads(p.read_text()))


def _save_profiles() -> None:
    p = Path.home() / ".linux_mcp_profiles.json"
    p.write_text(json.dumps(_profiles, indent=2))


_load_profiles()


def _get_client(profile: str | None = None) -> paramiko.SSHClient:
    name = profile or _active_profile
    if not name:
        raise ValueError("No active SSH connection. Use ssh_connect first.")
    if name not in _connections or not _connections[name].get_transport() or \
            not _connections[name].get_transport().is_active():
        if name in _profiles:
            _connect_from_profile(name)
        else:
            raise ValueError(f"Not connected to '{name}' and no profile saved.")
    return _connections[name]


def _connect_from_profile(name: str) -> paramiko.SSHClient:
    p = _profiles[name]
    return _do_connect(
        name=name,
        host=p["host"],
        port=p.get("port", 22),
        username=p["username"],
        password=p.get("password"),
        key_path=p.get("key_path"),
        key_passphrase=p.get("key_passphrase"),
    )


def _do_connect(name, host, port, username, password=None,
                key_path=None, key_passphrase=None) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs: dict[str, Any] = dict(hostname=host, port=port, username=username, timeout=15)
    if key_path:
        pkey = paramiko.RSAKey.from_private_key_file(key_path, password=key_passphrase)
        kwargs["pkey"] = pkey
    elif password:
        kwargs["password"] = password
    client.connect(**kwargs)
    _connections[name] = client
    return client


def _run(client: paramiko.SSHClient, cmd: str, timeout: int = 60) -> tuple[str, str, int]:
    stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode(errors="replace")
    err = stderr.read().decode(errors="replace")
    code = stdout.channel.recv_exit_status()
    return out, err, code


def _fmt(out: str, err: str, code: int) -> str:
    parts = [f"Exit code: {code}"]
    if out:
        parts.append(f"STDOUT:\n{out.rstrip()}")
    if err:
        parts.append(f"STDERR:\n{err.rstrip()}")
    return "\n".join(parts)


# ── Tool definitions ─────────────────────────────────────────────────────────
TOOLS = [
    Tool(
        name="ssh_connect",
        description="Connect to a Linux server via SSH. Saves profile for auto-reconnect.",
        inputSchema={
            "type": "object",
            "properties": {
                "name":       {"type": "string", "description": "Friendly name for this connection (e.g. 'prod', 'dev')"},
                "host":       {"type": "string", "description": "Hostname or IP address"},
                "port":       {"type": "integer", "description": "SSH port (default 22)", "default": 22},
                "username":   {"type": "string", "description": "SSH username"},
                "password":   {"type": "string", "description": "Password (optional if using key)"},
                "key_path":   {"type": "string", "description": "Path to private key file (optional)"},
                "key_passphrase": {"type": "string", "description": "Passphrase for private key (optional)"},
                "set_active": {"type": "boolean", "description": "Set as active connection (default true)", "default": True},
                "save_profile": {"type": "boolean", "description": "Save profile for future sessions (default true)", "default": True},
            },
            "required": ["name", "host", "username"],
        },
    ),
    Tool(
        name="ssh_disconnect",
        description="Disconnect from an SSH server.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Connection name (or 'all' to disconnect all)"}},
            "required": ["name"],
        },
    ),
    Tool(
        name="ssh_list_connections",
        description="List all SSH connections and saved profiles.",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="ssh_set_active",
        description="Switch the active SSH connection.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Connection name to make active"}},
            "required": ["name"],
        },
    ),
    Tool(
        name="run_command",
        description="Execute a shell command on the remote Linux server. Supports any bash command.",
        inputSchema={
            "type": "object",
            "properties": {
                "command":    {"type": "string", "description": "Shell command to execute"},
                "timeout":    {"type": "integer", "description": "Timeout in seconds (default 60)", "default": 60},
                "connection": {"type": "string", "description": "Connection name (uses active if omitted)"},
            },
            "required": ["command"],
        },
    ),
    Tool(
        name="run_script",
        description="Upload and execute a multi-line shell script on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "script":     {"type": "string", "description": "Shell script content"},
                "shell":      {"type": "string", "description": "Shell to use (default: /bin/bash)", "default": "/bin/bash"},
                "timeout":    {"type": "integer", "description": "Timeout in seconds (default 120)", "default": 120},
                "connection": {"type": "string", "description": "Connection name (uses active if omitted)"},
            },
            "required": ["script"],
        },
    ),
    Tool(
        name="run_sudo",
        description="Execute a command with sudo on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "command":    {"type": "string", "description": "Command to run with sudo"},
                "sudo_password": {"type": "string", "description": "Sudo password (if required)"},
                "timeout":    {"type": "integer", "description": "Timeout in seconds (default 60)", "default": 60},
                "connection": {"type": "string", "description": "Connection name (uses active if omitted)"},
            },
            "required": ["command"],
        },
    ),
    Tool(
        name="file_read",
        description="Read the contents of a file on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string", "description": "Full path to the file"},
                "encoding":   {"type": "string", "description": "File encoding (default: utf-8)", "default": "utf-8"},
                "tail_lines": {"type": "integer", "description": "If set, read only the last N lines"},
                "head_lines": {"type": "integer", "description": "If set, read only the first N lines"},
                "connection": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    Tool(
        name="file_write",
        description="Write content to a file on the remote server (creates or overwrites).",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string", "description": "Full path to the file"},
                "content":    {"type": "string", "description": "Content to write"},
                "append":     {"type": "boolean", "description": "Append instead of overwrite", "default": False},
                "permissions": {"type": "string", "description": "Octal permissions e.g. '644' or '755'"},
                "connection": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    ),
    Tool(
        name="file_edit",
        description="Edit a file by replacing specific text (find & replace). Safer than full overwrite.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string", "description": "Full path to the file"},
                "old_string": {"type": "string", "description": "Text to find and replace"},
                "new_string": {"type": "string", "description": "Replacement text"},
                "replace_all": {"type": "boolean", "description": "Replace all occurrences (default: first only)", "default": False},
                "connection": {"type": "string"},
            },
            "required": ["path", "old_string", "new_string"],
        },
    ),
    Tool(
        name="file_delete",
        description="Delete a file or directory on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string", "description": "Full path to delete"},
                "recursive":  {"type": "boolean", "description": "Recursively delete directory (default false)", "default": False},
                "connection": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    Tool(
        name="file_copy",
        description="Copy a file or directory on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "source":      {"type": "string", "description": "Source path"},
                "destination": {"type": "string", "description": "Destination path"},
                "recursive":   {"type": "boolean", "description": "Copy directories recursively", "default": False},
                "connection":  {"type": "string"},
            },
            "required": ["source", "destination"],
        },
    ),
    Tool(
        name="file_move",
        description="Move or rename a file or directory on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "source":      {"type": "string", "description": "Source path"},
                "destination": {"type": "string", "description": "Destination path"},
                "connection":  {"type": "string"},
            },
            "required": ["source", "destination"],
        },
    ),
    Tool(
        name="file_chmod",
        description="Change file permissions on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":        {"type": "string"},
                "permissions": {"type": "string", "description": "Octal permissions e.g. '755', '644'"},
                "recursive":   {"type": "boolean", "default": False},
                "connection":  {"type": "string"},
            },
            "required": ["path", "permissions"],
        },
    ),
    Tool(
        name="file_chown",
        description="Change file ownership on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string"},
                "owner":      {"type": "string", "description": "New owner (user:group or just user)"},
                "recursive":  {"type": "boolean", "default": False},
                "connection": {"type": "string"},
            },
            "required": ["path", "owner"],
        },
    ),
    Tool(
        name="dir_list",
        description="List files and directories on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string", "default": "."},
                "long":       {"type": "boolean", "default": True},
                "hidden":     {"type": "boolean", "default": False},
                "human":      {"type": "boolean", "default": True},
                "connection": {"type": "string"},
            },
        },
    ),
    Tool(
        name="dir_create",
        description="Create a directory (including parent directories) on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string"},
                "connection": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    Tool(
        name="dir_find",
        description="Find files on the remote server using the find command.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string"},
                "name":       {"type": "string", "description": "Filename pattern e.g. '*.log'"},
                "type":       {"type": "string", "description": "Type: 'f' (file), 'd' (dir), 'l' (link)"},
                "newer_than": {"type": "string"},
                "size":       {"type": "string", "description": "Size filter e.g. '+100M', '-1k'"},
                "max_depth":  {"type": "integer"},
                "extra_args": {"type": "string"},
                "connection": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    Tool(
        name="upload_file",
        description="Upload a local file to the remote Linux server via SFTP.",
        inputSchema={
            "type": "object",
            "properties": {
                "local_path":  {"type": "string"},
                "remote_path": {"type": "string"},
                "connection":  {"type": "string"},
            },
            "required": ["local_path", "remote_path"],
        },
    ),
    Tool(
        name="download_file",
        description="Download a file from the remote Linux server to local machine via SFTP.",
        inputSchema={
            "type": "object",
            "properties": {
                "remote_path": {"type": "string"},
                "local_path":  {"type": "string"},
                "connection":  {"type": "string"},
            },
            "required": ["remote_path", "local_path"],
        },
    ),
    Tool(
        name="process_list",
        description="List running processes on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "filter":     {"type": "string"},
                "full":       {"type": "boolean", "default": False},
                "connection": {"type": "string"},
            },
        },
    ),
    Tool(
        name="process_kill",
        description="Kill a process by PID or name on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "pid":        {"type": "integer"},
                "name":       {"type": "string"},
                "signal":     {"type": "string", "default": "TERM"},
                "connection": {"type": "string"},
            },
        },
    ),
    Tool(
        name="service_manage",
        description="Manage systemd services (start/stop/restart/status/enable/disable).",
        inputSchema={
            "type": "object",
            "properties": {
                "service":    {"type": "string"},
                "action":     {"type": "string", "enum": ["start","stop","restart","reload","status","enable","disable","is-active","is-enabled"]},
                "use_sudo":   {"type": "boolean", "default": True},
                "connection": {"type": "string"},
            },
            "required": ["service", "action"],
        },
    ),
    Tool(
        name="system_info",
        description="Get comprehensive system information: OS, CPU, memory, disk, network.",
        inputSchema={
            "type": "object",
            "properties": {
                "sections":   {"type": "array", "items": {"type": "string", "enum": ["os","cpu","memory","disk","network","uptime","users","all"]}, "default": ["all"]},
                "connection": {"type": "string"},
            },
        },
    ),
    Tool(
        name="tail_log",
        description="Tail a log file on the remote server (returns last N lines).",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string"},
                "lines":      {"type": "integer", "default": 100},
                "grep":       {"type": "string"},
                "connection": {"type": "string"},
            },
            "required": ["path"],
        },
    ),
    Tool(
        name="grep_file",
        description="Search for a pattern in files on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "pattern":    {"type": "string"},
                "path":       {"type": "string"},
                "recursive":  {"type": "boolean", "default": False},
                "ignore_case":{"type": "boolean", "default": False},
                "line_numbers":{"type": "boolean","default": True},
                "context":    {"type": "integer"},
                "connection": {"type": "string"},
            },
            "required": ["pattern", "path"],
        },
    ),
    Tool(
        name="disk_usage",
        description="Check disk usage on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "path":       {"type": "string", "default": "/"},
                "deep":       {"type": "boolean", "default": False},
                "depth":      {"type": "integer", "default": 1},
                "connection": {"type": "string"},
            },
        },
    ),
    Tool(
        name="port_check",
        description="Check open/listening ports or test connectivity on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "list_open":  {"type": "boolean", "default": True},
                "host":       {"type": "string"},
                "port":       {"type": "integer"},
                "connection": {"type": "string"},
            },
        },
    ),
    Tool(
        name="env_vars",
        description="Get or set environment variables on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "action":     {"type": "string", "enum": ["get","set","unset"], "default": "get"},
                "filter":     {"type": "string"},
                "name":       {"type": "string"},
                "value":      {"type": "string"},
                "persist":    {"type": "boolean", "default": False},
                "connection": {"type": "string"},
            },
        },
    ),
    Tool(
        name="package_manage",
        description="Manage packages on the remote server (apt/yum/dnf auto-detected).",
        inputSchema={
            "type": "object",
            "properties": {
                "action":     {"type": "string", "enum": ["install","remove","update","upgrade","search","list","info"]},
                "packages":   {"type": "array", "items": {"type": "string"}},
                "connection": {"type": "string"},
            },
            "required": ["action"],
        },
    ),
    Tool(
        name="cron_manage",
        description="Manage cron jobs on the remote server.",
        inputSchema={
            "type": "object",
            "properties": {
                "action":    {"type": "string", "enum": ["list","add","remove"]},
                "user":      {"type": "string"},
                "job":       {"type": "string"},
                "pattern":   {"type": "string"},
                "connection":{"type": "string"},
            },
            "required": ["action"],
        },
    ),
]


# ── Tool handler ─────────────────────────────────────────────────────────────
@app.list_tools()
async def list_tools() -> list[Tool]:
    return TOOLS


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    try:
        result = await _dispatch(name, arguments)
    except Exception as e:
        result = f"ERROR: {e}"
    return [TextContent(type="text", text=str(result))]


async def _dispatch(name: str, args: dict) -> str:
    global _active_profile

    if name == "ssh_connect":
        conn_name = args["name"]
        client = _do_connect(
            name=conn_name,
            host=args["host"],
            port=args.get("port", 22),
            username=args["username"],
            password=args.get("password"),
            key_path=args.get("key_path"),
            key_passphrase=args.get("key_passphrase"),
        )
        if args.get("set_active", True):
            _active_profile = conn_name
        if args.get("save_profile", True):
            _profiles[conn_name] = {"host": args["host"], "port": args.get("port", 22), "username": args["username"], "key_path": args.get("key_path")}
            _save_profiles()
        transport = client.get_transport()
        return (f"Connected to {args['host']} as {args['username']}\n"
                f"Server version: {transport.remote_version}\n"
                f"Active connection: {conn_name}")

    if name == "ssh_disconnect":
        target = args["name"]
        if target == "all":
            for c in _connections.values():
                c.close()
            _connections.clear()
            _active_profile = None
            return "All connections closed."
        if target in _connections:
            _connections[target].close()
            del _connections[target]
            if _active_profile == target:
                _active_profile = list(_connections.keys())[0] if _connections else None
            return f"Disconnected from '{target}'"
        return f"No active connection named '{target}'"

    if name == "ssh_list_connections":
        lines = [f"Active profile: {_active_profile or 'none'}\n", "=== Active Connections ==="]
        for k, v in _connections.items():
            t = v.get_transport()
            status = "connected" if t and t.is_active() else "disconnected"
            marker = " < ACTIVE" if k == _active_profile else ""
            lines.append(f"  {k}: {status}{marker}")
        lines.append("\n=== Saved Profiles ===")
        for k, p in _profiles.items():
            lines.append(f"  {k}: {p['username']}@{p['host']}:{p.get('port',22)}")
        return "\n".join(lines)

    if name == "ssh_set_active":
        target = args["name"]
        if target not in _connections and target not in _profiles:
            return f"Unknown connection '{target}'"
        if target not in _connections:
            _connect_from_profile(target)
        _active_profile = target
        return f"Active connection set to '{target}'"

    client = _get_client(args.get("connection"))

    if name == "run_command":
        out, err, code = _run(client, args["command"], args.get("timeout", 60))
        return _fmt(out, err, code)

    if name == "run_script":
        shell = args.get("shell", "/bin/bash")
        script = args["script"]
        tmp = f"/tmp/_mcp_script_{int(time.time())}.sh"
        setup_cmd = f"cat > {tmp} << 'MCPEOF'\n{script}\nMCPEOF\nchmod +x {tmp}"
        _run(client, setup_cmd)
        out, err, code = _run(client, f"{shell} {tmp}", args.get("timeout", 120))
        _run(client, f"rm -f {tmp}")
        return _fmt(out, err, code)

    if name == "run_sudo":
        cmd = args["command"]
        pwd = args.get("sudo_password", "")
        full_cmd = f"echo '{pwd}' | sudo -S {cmd}" if pwd else f"sudo {cmd}"
        out, err, code = _run(client, full_cmd, args.get("timeout", 60))
        return _fmt(out, err, code)

    if name == "file_read":
        path = args["path"]
        if args.get("tail_lines"):
            cmd = f"tail -n {args['tail_lines']} {path!r}"
        elif args.get("head_lines"):
            cmd = f"head -n {args['head_lines']} {path!r}"
        else:
            cmd = f"cat {path!r}"
        out, err, code = _run(client, cmd)
        return out if code == 0 else f"ERROR reading {path}: {err}"

    if name == "file_write":
        path = args["path"]
        content = args["content"]
        sftp = client.open_sftp()
        open_mode = "a" if args.get("append") else "w"
        with sftp.open(path, open_mode) as f:
            f.write(content)
        sftp.close()
        if args.get("permissions"):
            _run(client, f"chmod {args['permissions']} {path!r}")
        return f"Written to {path} ({len(content)} bytes)"

    if name == "file_edit":
        path = args["path"]
        out, err, code = _run(client, f"cat {path!r}")
        if code != 0:
            return f"ERROR reading {path}: {err}"
        old = args["old_string"]
        new = args["new_string"]
        if old not in out:
            return f"ERROR: Text not found in {path}:\n{old!r}"
        count = out.count(old)
        new_content = out.replace(old, new) if args.get("replace_all") else out.replace(old, new, 1)
        replacements = count if args.get("replace_all") else 1
        sftp = client.open_sftp()
        with sftp.open(path, "w") as f:
            f.write(new_content)
        sftp.close()
        return f"Replaced {replacements} occurrence(s) in {path}"

    if name == "file_delete":
        path = args["path"]
        flags = "-rf" if args.get("recursive") else "-f"
        out, err, code = _run(client, f"rm {flags} {path!r}")
        return _fmt(out, err, code) if code != 0 else f"Deleted {path}"

    if name == "file_copy":
        flags = "-r" if args.get("recursive") else ""
        cmd = f"cp {flags} {args['source']!r} {args['destination']!r}"
        out, err, code = _run(client, cmd)
        return _fmt(out, err, code) if code != 0 else f"Copied to {args['destination']}"

    if name == "file_move":
        cmd = f"mv {args['source']!r} {args['destination']!r}"
        out, err, code = _run(client, cmd)
        return _fmt(out, err, code) if code != 0 else f"Moved to {args['destination']}"

    if name == "file_chmod":
        flags = "-R" if args.get("recursive") else ""
        cmd = f"chmod {flags} {args['permissions']} {args['path']!r}"
        out, err, code = _run(client, cmd)
        return _fmt(out, err, code) if code != 0 else f"Permissions set to {args['permissions']}"

    if name == "file_chown":
        flags = "-R" if args.get("recursive") else ""
        cmd = f"chown {flags} {args['owner']} {args['path']!r}"
        out, err, code = _run(client, cmd)
        return _fmt(out, err, code) if code != 0 else f"Ownership changed to {args['owner']}"

    if name == "dir_list":
        path = args.get("path", ".")
        flags = "-l" if args.get("long", True) else ""
        if args.get("hidden", False):
            flags += "a"
        if args.get("human", True):
            flags += "h"
        cmd = f"ls {flags} {path!r}"
        out, err, code = _run(client, cmd)
        return out if code == 0 else _fmt(out, err, code)

    if name == "dir_create":
        out, err, code = _run(client, f"mkdir -p {args['path']!r}")
        return _fmt(out, err, code) if code != 0 else f"Created {args['path']}"

    if name == "dir_find":
        parts = [f"find {args['path']!r}"]
        if args.get("max_depth"):
            parts.append(f"-maxdepth {args['max_depth']}")
        if args.get("type"):
            parts.append(f"-type {args['type']}")
        if args.get("name"):
            parts.append(f"-name {args['name']!r}")
        if args.get("newer_than"):
            parts.append(f"-newer {args['newer_than']!r}")
        if args.get("size"):
            parts.append(f"-size {args['size']}")
        if args.get("extra_args"):
            parts.append(args["extra_args"])
        out, err, code = _run(client, " ".join(parts))
        return out if code == 0 else _fmt(out, err, code)

    if name == "upload_file":
        sftp = client.open_sftp()
        sftp.put(args["local_path"], args["remote_path"])
        sftp.close()
        size = os.path.getsize(args["local_path"])
        return f"Uploaded {args['local_path']} -> {args['remote_path']} ({size} bytes)"

    if name == "download_file":
        sftp = client.open_sftp()
        sftp.get(args["remote_path"], args["local_path"])
        sftp.close()
        size = os.path.getsize(args["local_path"])
        return f"Downloaded {args['remote_path']} -> {args['local_path']} ({size} bytes)"

    if name == "process_list":
        flags = "aux" if args.get("full") else "aux --no-headers"
        cmd = f"ps {flags}"
        if args.get("filter"):
            cmd += f" | grep -i {args['filter']!r} | grep -v grep"
        out, err, code = _run(client, cmd)
        return out

    if name == "process_kill":
        if args.get("pid"):
            cmd = f"kill -{args.get('signal','TERM')} {args['pid']}"
        elif args.get("name"):
            cmd = f"pkill -{args.get('signal','TERM')} {args['name']!r}"
        else:
            return "ERROR: Provide pid or name"
        out, err, code = _run(client, cmd)
        return _fmt(out, err, code) if code != 0 else "Process signaled"

    if name == "service_manage":
        prefix = "sudo " if args.get("use_sudo", True) else ""
        cmd = f"{prefix}systemctl {args['action']} {args['service']}"
        out, err, code = _run(client, cmd)
        return _fmt(out, err, code)

    if name == "system_info":
        sections = args.get("sections", ["all"])
        if "all" in sections:
            sections = ["os", "cpu", "memory", "disk", "network", "uptime", "users"]
        cmds = {
            "os":      "cat /etc/os-release && uname -a",
            "cpu":     "lscpu | head -30",
            "memory":  "free -h && echo '---' && cat /proc/meminfo | grep -E 'MemTotal|MemFree|MemAvailable|SwapTotal|SwapFree'",
            "disk":    "df -h",
            "network": "ip addr show && echo '---' && cat /etc/resolv.conf",
            "uptime":  "uptime && w",
            "users":   "who && echo '---' && last -10",
        }
        results = []
        for sec in sections:
            if sec in cmds:
                out, _, _ = _run(client, cmds[sec])
                results.append(f"=== {sec.upper()} ===\n{out}")
        return "\n".join(results)

    if name == "tail_log":
        path = args["path"]
        lines = args.get("lines", 100)
        cmd = f"tail -n {lines} {path!r}"
        if args.get("grep"):
            cmd += f" | grep -i {args['grep']!r}"
        out, err, code = _run(client, cmd)
        return out if code == 0 else _fmt(out, err, code)

    if name == "grep_file":
        flags = []
        if args.get("ignore_case"):    flags.append("-i")
        if args.get("line_numbers", True): flags.append("-n")
        if args.get("recursive"):      flags.append("-r")
        if args.get("context"):        flags.append(f"-C {args['context']}")
        flag_str = " ".join(flags)
        cmd = f"grep {flag_str} {args['pattern']!r} {args['path']!r}"
        out, err, code = _run(client, cmd)
        return out if out else ("No matches found." if code == 1 else _fmt(out, err, code))

    if name == "disk_usage":
        if args.get("deep"):
            cmd = f"du -h --max-depth={args.get('depth',1)} {args.get('path','/')!r} | sort -rh"
        else:
            cmd = "df -h"
        out, err, code = _run(client, cmd)
        return out if code == 0 else _fmt(out, err, code)

    if name == "port_check":
        if args.get("host") and args.get("port"):
            cmd = f"nc -zv -w3 {args['host']} {args['port']} 2>&1 || echo 'Port closed/unreachable'"
        else:
            cmd = "ss -tlnp 2>/dev/null || netstat -tlnp 2>/dev/null"
        out, err, code = _run(client, cmd)
        return out or err

    if name == "env_vars":
        action = args.get("action", "get")
        if action == "get":
            cmd = "env"
            if args.get("filter"):
                cmd += f" | grep -i {args['filter']!r}"
            out, _, _ = _run(client, cmd)
            return out
        elif action == "set":
            var = f"{args['name']}={args['value']}"
            if args.get("persist"):
                cmd = f"echo {var!r} | sudo tee -a /etc/environment"
                out, err, code = _run(client, cmd)
                return _fmt(out, err, code)
            return f"Variable set for session: export {var}"
        elif action == "unset":
            return f"Use run_command with 'unset {args['name']}' in your shell session."

    if name == "package_manage":
        action = args["action"]
        packages = " ".join(args.get("packages", []))
        detect = "command -v apt-get >/dev/null && echo apt || command -v dnf >/dev/null && echo dnf || command -v yum >/dev/null && echo yum || echo unknown"
        pm_out, _, _ = _run(client, detect)
        pm = pm_out.strip()
        cmd_map = {
            "apt":  {"install": f"apt-get install -y {packages}", "remove": f"apt-get remove -y {packages}", "update": "apt-get update", "upgrade": "apt-get upgrade -y", "search": f"apt-cache search {packages}", "list": "dpkg -l", "info": f"apt-cache show {packages}"},
            "dnf":  {"install": f"dnf install -y {packages}", "remove": f"dnf remove -y {packages}", "update": "dnf check-update", "upgrade": f"dnf upgrade -y {packages}", "search": f"dnf search {packages}", "list": "dnf list installed", "info": f"dnf info {packages}"},
            "yum":  {"install": f"yum install -y {packages}", "remove": f"yum remove -y {packages}", "update": "yum check-update", "upgrade": f"yum upgrade -y {packages}", "search": f"yum search {packages}", "list": "yum list installed", "info": f"yum info {packages}"},
        }
        if pm not in cmd_map:
            return f"Could not detect package manager. Raw output: {pm_out}"
        cmd = f"sudo {cmd_map[pm].get(action, f'echo Unknown action {action}')}"
        out, err, code = _run(client, cmd, timeout=300)
        return _fmt(out, err, code)

    if name == "cron_manage":
        action = args["action"]
        user_flag = f"-u {args['user']}" if args.get("user") else ""
        if action == "list":
            out, err, code = _run(client, f"crontab {user_flag} -l 2>/dev/null || echo 'No crontab'")
            return out
        elif action == "add":
            job = args.get("job", "")
            cmd = f'(crontab {user_flag} -l 2>/dev/null; echo "{job}") | crontab {user_flag} -'
            out, err, code = _run(client, cmd)
            return _fmt(out, err, code) if code != 0 else f"Cron job added: {job}"
        elif action == "remove":
            pattern = args.get("pattern", "")
            cmd = f"crontab {user_flag} -l 2>/dev/null | grep -v {pattern!r} | crontab {user_flag} -"
            out, err, code = _run(client, cmd)
            return _fmt(out, err, code) if code != 0 else f"Removed cron jobs matching: {pattern}"

    return f"Unknown tool: {name}"


# ── Entry point ───────────────────────────────────────────────────────────────
async def main():
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())

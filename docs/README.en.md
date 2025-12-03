# GDB MCP Server

Language: [English](README.en.md) | [中文](../README.md)

## Overview

A server that invokes GDB via MCP tools, providing session management, target/process control, breakpoints, execution control, stacks and variables, expression evaluation, memory read/write, and event polling.

## Requirements

- Ubuntu Linux with `gdb` (>= 9.0) installed.
- Python 3.10+.

## Configure `config.json`

- Location: project root `config.json`; auto-loaded at runtime. You can also specify `GDB_MCP_CONFIG=/path/to/config.json`.
- Key fields:
  - `log_dir`: logs directory, default `logs` (auto-created if missing).
  - `server_host`/`server_port`: TCP listen address/port (for `--listen` mode).
  - `allowed_root`: limit debuggable root directory (optional, improves security).
  - GDB needs no Python binding path config; just ensure `gdb` is installed.
  - `project_root`: absolute project root path (e.g., `$(pwd)`).
  - `src_path`: source path (usually `<project_root>/src`).
  - `client.target_bin`: default target executable for the example client; overridable via `TARGET_BIN` env.

- How to find paths:
  - `lldb -P` to get Python path (prefer this).
  - `which python3` or Xcode `.../usr/bin/python3` for `python_executable`.
  - `xcode-select -p` to get `${DEVROOT}`; add the two framework paths above to `framework_paths`.
  - Fill other fields with local paths accordingly.

## Security

- `GDB_MCP_ALLOW_LAUNCH=1` allow `launch`
- `GDB_MCP_ALLOW_ATTACH=1` allow `attach`
- `GDB_MCP_ALLOWED_ROOT=/path/to/dir` restrict debuggable root (optional)

## Run (Network Mode: TCP)

- Start server: `PYTHONPATH=src GDB_MCP_ALLOW_LAUNCH=1 GDB_MCP_ALLOWED_ROOT=$(pwd)/examples/client/c_test/hello PYTHONUNBUFFERED=1 python3 -u -m gdb_mcp_server.mcp.server --listen 127.0.0.1:8765`
- Examples:
  - Create session:
    `{"id":"1","method":"initialize","params":{}}`
  - Create target:
    `{"id":"2","method":"createTarget","params":{"sessionId":"<SID>","file":"/path/app"}}`
  - Launch process:
    `{"id":"3","method":"launch","params":{"sessionId":"<SID>","args":[]}}`
  - Poll events:
    `{"id":"4","method":"pollEvents","params":{"sessionId":"<SID>","limit":32}}`

## Events

- Retrieve a list via `pollEvents`. Example types:
  - `targetCreated`: target created
  - `processLaunched`/`processAttached`: process started or attached
  - `processStateChanged`: process state change (running/stopped/exited, etc.)
  - `breakpointSet`/`breakpointHit`: breakpoint set/hit (with thread/frame info)
  - `stdout`/`stderr`: captured process output

## Development & Verification (Network Only)

- Example client:
  - Entry: `MCP_HOST=127.0.0.1 MCP_PORT=8765 python3 examples/client/run_debug_flow.py`
  - Prepare: `cd examples/client/c_test/hello && cc -g -O0 -o hello hello.c` and set `TARGET_BIN=$(pwd)/hello`
- Ensure server is started beforehand: `PYTHONPATH=src GDB_MCP_ALLOW_LAUNCH=1 GDB_MCP_ALLOWED_ROOT=$(pwd)/examples/client/c_test/hello PYTHONUNBUFFERED=1 python3 -u -m gdb_mcp_server.mcp.server --listen 127.0.0.1:8765`
  - If `import lldb` fails, the server tries to augment the environment according to `config.json` (`lldb -P` and `xcode-select -p`); if it still fails, fix your `config.json` per the section above.

## One-Click Start (TCP)

- Build example target: `cd examples/client/c_test/hello && cc -g -O0 -Wall -Wextra -o hello hello.c`
- Start server: `PYTHONPATH=src GDB_MCP_ALLOW_LAUNCH=1 GDB_MCP_ALLOWED_ROOT=$(pwd)/examples/client/c_test/hello PYTHONUNBUFFERED=1 python3 -u -m gdb_mcp_server.mcp.server --listen 127.0.0.1:8765`
- Start client: `TARGET_BIN=$(pwd)/examples/client/c_test/hello/hello MCP_HOST=127.0.0.1 MCP_PORT=8765 python3 examples/client/run_debug_flow.py`

## FAQ

- `No module named gdb`: ensure the system has `gdb` installed. This project uses `pygdbmi` via the MI interface and does not require Python `import gdb` bindings.
- `ptrace permission denied` / `Could not trace the inferior`: in WSL/containers/restricted hosts, GDB may exit 127 at start.
  - Ubuntu/WSL: `sudo sysctl kernel.yama.ptrace_scope=0` (temporary) or persist with `/etc/sysctl.d` then `sudo sysctl --system`.
  - Docker: run with `--cap-add=SYS_PTRACE`; or relax `ptrace_scope` inside the container.
  - Restricted hosts: request admin to relax debugging permissions or run as root.

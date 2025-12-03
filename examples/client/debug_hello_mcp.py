import os
import sys
import time
from pathlib import Path

from mcp_client import MCPClient
from config import load_config


def build_hello():
    root = Path(__file__).parents[2]
    src = root / "examples" / "client" / "c_test" / "hello" / "hello.c"
    out = root / "examples" / "client" / "c_test" / "hello" / "hello"
    os.system(f"cc {src} -g -O0 -o {out}")
    return str(out)


def print_transcript(path):
    p = Path(path)
    if p.exists():
        sys.stdout.write(p.read_text(encoding="utf-8", errors="ignore"))


def main():
    cfg = load_config()
    target_bin = os.environ.get("TARGET_BIN") or build_hello()
    project_root = os.environ.get("LLDB_MCP_PROJECT_ROOT") or str(Path(__file__).parents[2])
    src_path = os.environ.get("LLDB_MCP_SRC") or str(Path(project_root) / "src")

    os.environ["PYTHONPATH"] = src_path + (os.pathsep + os.environ.get("PYTHONPATH", "")) if os.environ.get("PYTHONPATH") else src_path

    server_cmd = os.environ.get("LLDB_MCP_SERVER_CMD") or "python3 -u -m gdb_mcp_server.mcp.server --stdio"

    client = MCPClient(server_cmd=server_cmd, cwd=project_root, extra_env={"PYTHONPATH": src_path}, timeout=60, project_root=project_root, src_path=src_path)

    sid = client.init_session()

    def show(resp):
        if isinstance(resp, dict):
            t = resp.get("transcript") or resp.get("output") or resp
            if isinstance(t, str):
                print(t)
            else:
                print(resp)
        else:
            print(resp)

    show(client.command(sid, "set pagination off"))
    show(client.command(sid, f"file {target_bin}"))
    client.create_target(sid, target_bin)
    show(client.command(sid, "break main"))
    lr = client.launch(sid, [])
    show(lr)

    # 基本信息
    show(client.command(sid, "info breakpoints"))
    show(client.command(sid, "thread info"))
    show(client.command(sid, "backtrace"))
    show(client.command(sid, "print x"))
    show(client.command(sid, "info registers"))

    # 单步与继续
    show(client.command(sid, "next"))
    show(client.command(sid, "continue"))

    # 打印事件
    events = client.tools_call("gdb.pollEvents", {"sessionId": sid, "limit": 256})
    print(events)

    tp = client.transcript_path(sid)
    print("Transcript:", tp)
    print_transcript(tp)

    client.close()


if __name__ == "__main__":
    main()

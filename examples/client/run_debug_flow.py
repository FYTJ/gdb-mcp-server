import os
import re
import shlex
import time
from pathlib import Path
from mcp_client import MCPClient
from config import load_config

def main():
    cfg = load_config()
    target_bin = os.environ.get("TARGET_BIN") or (cfg.get("client") or {}).get("target_bin")
    if not target_bin:
        raise RuntimeError("Set TARGET_BIN or client.target_bin in config.json")
    host = os.environ.get("MCP_HOST") or cfg.get("server_host") or "127.0.0.1"
    port = os.environ.get("MCP_PORT") or cfg.get("server_port") or 8765
    unix_socket = os.environ.get("MCP_UNIX_SOCKET") or (cfg.get("client") or {}).get("unix_socket")
    project_root = os.environ.get("LLDB_MCP_PROJECT_ROOT") or cfg.get("project_root")
    src_path = os.environ.get("LLDB_MCP_SRC") or cfg.get("src_path")
    client = MCPClient(timeout=int(os.environ.get("GDB_MCP_TIMEOUT", str((cfg.get("client") or {}).get("timeout", 30)))), project_root=project_root, src_path=src_path, host=host, port=port, unix_socket=unix_socket)
    sid = client.init_session()
    client.create_target(sid, target_bin)
    client.command(sid, "break main")
    try:
        lr = client.launch(sid, [])
        launched = isinstance(lr, dict) and (lr.get("pid") is not None)
    except Exception as e:
        print("Launch error:", str(e))
        # 输出详细转录
        tr = client.command(sid, "show environment").get("transcript", "")
        print(tr)
        events = client.tools_call("gdb.pollEvents", {"sessionId": sid, "limit": 256})
        print(events)
        launched = False
    ok = False
    if launched:
        for _ in range(10):
            r = client.tools_call("gdb.threads", {"sessionId": sid})
            if r and r.get("threads"):
                ok = True
                break
            time.sleep(0.2)
    if launched and ok:
        t1 = client.command(sid, "print 1+1").get("transcript", "")
        print(t1)
        t2 = client.command(sid, "print &x").get("transcript", "")
        print(t2)
        m = re.search(r"0x[0-9a-fA-F]+", t2)
        if m:
            addr = int(m.group(0), 16)
            print(client.set_watchpoint(sid, addr, 4, True, True).get("watchpointId", 0))
            print(client.read_memory(sid, addr, 32).get("bytes", ""))
        rr = client.command(sid, "info registers").get("transcript", "")
        print(rr)
        pc = client.command(sid, "continue").get("transcript", "")
        print(pc)
    tp = client.transcript_path(sid)
    print("Transcript:", tp)
    p = Path(tp)
    if p.exists():
        print(p.read_text(encoding="utf-8", errors="ignore"))
    client.close()

if __name__ == "__main__":
    main()

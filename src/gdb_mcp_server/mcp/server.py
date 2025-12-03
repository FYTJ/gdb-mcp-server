import json
import logging
import os
import sys
import argparse
import socket
import threading
from pathlib import Path

from ..protocol.schema import make_error, make_response
from ..session.manager import SessionManager
from ..utils.config import config

manager = SessionManager()
_app_log = logging.getLogger("app.mcp")
if not _app_log.handlers:
    log_dir = config.log_dir or "logs"
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    fh = logging.FileHandler(os.path.join(log_dir, "app.log"))
    fh.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
    _app_log.addHandler(fh)
    _app_log.setLevel(logging.INFO)

def handle_tools_call(name: str, args: dict) -> dict:
    if name == "gdb.initialize":
        session_id = manager.create_session()
        return {"sessionId": session_id}
    if name == "gdb.terminate":
        session_id = args.get("sessionId")
        if not session_id:
            raise ValueError("Missing sessionId")
        manager.terminate_session(session_id)
        return {"ok": True}
    if name == "gdb.listSessions":
        return {"sessions": manager.list_sessions()}
    if name == "gdb.createTarget":
        return manager.create_target(args.get("sessionId"), args.get("file"), args.get("arch"), args.get("triple"), args.get("platform"))
    if name == "gdb.launch":
        if not config.allow_launch:
            return {"error": {"code": 7001, "message": "Launch not allowed"}}
        return manager.launch(args.get("sessionId"), args.get("args"), args.get("env"), args.get("cwd"), args.get("flags"))
    if name == "gdb.attach":
        if not config.allow_attach:
            return {"error": {"code": 7002, "message": "Attach not allowed"}}
        return manager.attach(args.get("sessionId"), args.get("pid"), args.get("name"))
    if name == "gdb.setBreakpoint":
        return manager.set_breakpoint(args.get("sessionId"), args.get("file"), args.get("line"), args.get("symbol"), args.get("address"))
    if name == "gdb.deleteBreakpoint":
        return manager.delete_breakpoint(args.get("sessionId"), args.get("breakpointId"))
    if name == "gdb.listBreakpoints":
        return manager.list_breakpoints(args.get("sessionId"))
    if name == "gdb.updateBreakpoint":
        return manager.update_breakpoint(args.get("sessionId"), args.get("breakpointId"), args.get("enabled"), args.get("ignoreCount"), args.get("condition"))
    if name == "gdb.continue":
        return manager.continue_process(args.get("sessionId"))
    if name == "gdb.pause":
        return manager.pause_process(args.get("sessionId"))
    if name == "gdb.stepIn":
        return manager.step_in(args.get("sessionId"))
    if name == "gdb.stepOver":
        return manager.step_over(args.get("sessionId"))
    if name == "gdb.stepOut":
        return manager.step_out(args.get("sessionId"))
    if name == "gdb.threads":
        return manager.threads(args.get("sessionId"))
    if name == "gdb.frames":
        return manager.frames(args.get("sessionId"), args.get("threadId"))
    if name == "gdb.stackTrace":
        return manager.stack_trace(args.get("sessionId"), args.get("threadId"))
    if name == "gdb.selectThread":
        return manager.select_thread(args.get("sessionId"), args.get("threadId"))
    if name == "gdb.selectFrame":
        return manager.select_frame(args.get("sessionId"), args.get("threadId"), args.get("frameIndex"))
    if name == "gdb.evaluate":
        return manager.evaluate(args.get("sessionId"), args.get("expr"), args.get("frameIndex"))
    if name == "gdb.readMemory":
        return manager.read_memory(args.get("sessionId"), args.get("addr"), args.get("size"))
    if name == "gdb.writeMemory":
        return manager.write_memory(args.get("sessionId"), args.get("addr"), args.get("bytes"))
    if name == "gdb.pollEvents":
        return manager.poll_events(args.get("sessionId"), args.get("limit") or 32)
    if name == "gdb.setWatchpoint":
        return manager.set_watchpoint(args.get("sessionId"), args.get("addr"), args.get("size"), args.get("read", True), args.get("write", True))
    if name == "gdb.deleteWatchpoint":
        return manager.delete_watchpoint(args.get("sessionId"), args.get("watchpointId"))
    if name == "gdb.listWatchpoints":
        return manager.list_watchpoints(args.get("sessionId"))
    if name == "gdb.disassemble":
        return manager.disassemble(args.get("sessionId"), args.get("addr"), args.get("count") or 64)
    if name == "gdb.signal":
        return manager.signal(args.get("sessionId"), args.get("sig"))
    if name == "gdb.restart":
        return manager.restart(args.get("sessionId"))
    if name == "gdb.command":
        return manager.command(args.get("sessionId"), args.get("command"))
    raise ValueError("Unknown tool")

def _process_message(line: str) -> str:
    line = line.strip()
    if not line:
        return ""
    try:
        req = json.loads(line)
    except Exception:
        return json.dumps({"error": {"code": 1001, "message": "Invalid JSON"}})
    req_id = str(req.get("id"))
    method = req.get("method")
    params = req.get("params") or {}
    try:
        if method == "tools.call":
            name = params.get("name")
            args = params.get("arguments") or {}
            _app_log.info("request %s", json.dumps({"name": name, "arguments": args}, ensure_ascii=False))
            result = handle_tools_call(name, args)
            resp = make_response(req_id, result)
        else:
            resp = make_error(req_id, 1001, "Unknown method", {"method": method})
    except Exception as e:
        code = getattr(e, "code", 9999)
        message = str(getattr(e, "message", str(e)))
        data = getattr(e, "data", None)
        resp = make_error(req_id, code, message, data)
    _app_log.info("response %s", json.dumps(resp, ensure_ascii=False))
    return json.dumps(resp)

def _serve_socket(host: str, port: int):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(16)
    _app_log.info("listening tcp %s:%d", host, port)

    def handle(conn: socket.socket, addr):
        try:
            rf = conn.makefile("r", encoding="utf-8")
            wf = conn.makefile("w", encoding="utf-8")
            for line in rf:
                out = _process_message(line)
                if out:
                    wf.write(out + "\n")
                    wf.flush()
            try:
                rf.close()
            except Exception:
                pass
            try:
                wf.close()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
        except Exception as e:
            _app_log.info("socket error %s", str(e))

    while True:
        c, a = srv.accept()
        t = threading.Thread(target=handle, args=(c, a), daemon=True)
        t.start()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", help="host:port to listen on")
    args = parser.parse_args()

    hp = (args.listen or f"{config.server_host or '127.0.0.1'}:{getattr(config, 'server_port', 8765) or 8765}").split(":")
    host = hp[0] or (config.server_host or "127.0.0.1")
    port = int(hp[1]) if len(hp) > 1 else int(getattr(config, "server_port", 8765) or 8765)
    _serve_socket(host, port)

if __name__ == "__main__":
    main()

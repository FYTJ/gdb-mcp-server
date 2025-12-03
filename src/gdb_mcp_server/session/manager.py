import threading
import uuid
import subprocess
from collections import deque
from pathlib import Path

from ..utils.config import config
from ..utils.errors import GDBError
from ..utils.logging import get_logger
from .types import Session

logger = get_logger("gdb.session")


class SessionManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._sessions: dict[str, Session] = {}

    def _gdb_bin(self) -> str:
        return "gdb"

    def create_session(self) -> str:
        with self._lock:
            session_id = str(uuid.uuid4())
            self._sessions[session_id] = Session(session_id=session_id)
            self._sessions[session_id].events = deque()
            logger.info("session.created %s", session_id)
            return session_id

    def terminate_session(self, session_id: str) -> None:
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            try:
                g = sess.gdb
                if g is not None:
                    try:
                        g.exit()
                    except Exception:
                        pass
            finally:
                self._sessions.pop(session_id, None)
                logger.info("session.terminated %s", session_id)

    def list_sessions(self) -> list[str]:
        with self._lock:
            return list(self._sessions.keys())

    def _ensure_gdb(self):
        try:
            subprocess.check_output([self._gdb_bin(), "--version"], text=True)
        except Exception as e:
            raise GDBError(2000, "GDB unavailable", {"error": str(e)})

    def _ensure_controller(self, sess: Session):
        if sess.gdb is None:
            self._ensure_gdb()
            from pygdbmi.gdbcontroller import GdbController
            sess.gdb = GdbController()

    def _mi(self, sess: Session, cmd: str):
        out = sess.gdb.write(cmd, read_response=True)
        return out

    def _write_transcript(self, session_id, command, output):
        from pathlib import Path
        Path(config.log_dir or "logs").mkdir(parents=True, exist_ok=True)
        path = Path(config.log_dir or "logs") / ("transcript_" + session_id + ".log")
        text = "(gdb) " + str(command) + "\n"
        if output:
            if isinstance(output, str):
                text += output
            else:
                try:
                    text += "\n".join([str(x.get("payload") or "") for x in output if x.get("type") in ("console","log","output")])
                except Exception:
                    pass
        try:
            with open(str(path), "a", encoding="utf-8", errors="ignore") as f:
                f.write(text)
                if not text.endswith("\n"):
                    f.write("\n")
        except Exception:
            pass
        sess = self._sessions.get(session_id)
        if sess and sess.events is not None:
            sess.events.append({"type": "transcript", "sessionId": session_id, "data": {"text": text}})

    def create_target(self, session_id, file, arch=None, triple=None, platform=None):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            if config.allowed_root:
                real = Path(file).resolve()
                root = Path(config.allowed_root).resolve()
                if root not in real.parents and real != root:
                    raise GDBError(7003, "Target outside allowed root", {"file": file, "allowed_root": config.allowed_root})
            self._ensure_controller(sess)
            sess.target_file = file
            r = self._mi(sess, f"-file-exec-and-symbols {file}")
            self._write_transcript(session_id, f"-file-exec-and-symbols {file}", r)
            return {"triple": "", "platform": platform or "", "transcript": "(gdb) -file-exec-and-symbols " + file}

    def launch(self, session_id, args=None, env=None, cwd=None, flags=None):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            if not config.allow_launch:
                raise GDBError(7001, "Launch not allowed")
            self._ensure_controller(sess)
            if not sess.target_file:
                raise GDBError(2001, "Target missing")
            if cwd:
                self._mi(sess, f"-environment-cd {cwd}")
            if env:
                for k, v in env.items():
                    self._mi(sess, f"-environment-set {k}={v}")
            sess.last_launch_args = args or []
            sess.last_launch_env = env or {}
            sess.last_launch_cwd = cwd
            sess.last_launch_flags = flags or {}
            if args:
                a = " ".join(str(x) for x in args)
                self._mi(sess, f"-exec-arguments {a}")
            r = self._mi(sess, "-exec-run")
            self._write_transcript(session_id, "-exec-run", r)
            txt = []
            try:
                for e in r:
                    if e.get("type") == "console" or e.get("type") == "log" or e.get("type") == "output":
                        v = str(e.get("payload") or "")
                        if v:
                            txt.append(v)
            except Exception:
                pass
            full = "\n".join(txt)
            if ("ptrace" in full) or ("Could not trace" in full) or ("exited with code 127" in full):
                if sess.events is not None:
                    sess.events.append({"type": "debuggerError", "sessionId": session_id, "data": {"message": full, "kind": "ptrace"}})
                raise GDBError(7004, "ptrace permission denied", {"transcript": full})
            pid = None
            try:
                for e in r:
                    if e.get("message") == "running":
                        pid = 0
                        break
            except Exception:
                pass
            return {"pid": pid or 0, "state": 0, "transcript": "(gdb) -exec-run"}

    def attach(self, session_id, pid=None, name=None):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            if not config.allow_attach:
                raise GDBError(7002, "Attach not allowed")
            self._ensure_controller(sess)
            if pid:
                r = self._mi(sess, f"-target-attach {int(pid)}")
                self._write_transcript(session_id, f"-target-attach {int(pid)}", r)
            elif name:
                r = self._mi(sess, f"-interpreter-exec console \"attach {name}\"")
                self._write_transcript(session_id, f"attach {name}", r)
            else:
                raise GDBError(1001, "Invalid params")
            return {"pid": int(pid or 0), "state": 0, "transcript": ""}

    def update_breakpoint(self, session_id, breakpoint_id, enabled=None, ignore_count=None, condition=None):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            if enabled is not None:
                cmd = "enable" if bool(enabled) else "disable"
                self._mi(sess, f"-interpreter-exec console \"{cmd} {int(breakpoint_id)}\"")
            if ignore_count is not None:
                self._mi(sess, f"-interpreter-exec console \"ignore {int(breakpoint_id)} {int(ignore_count)}\"")
            if condition is not None:
                self._mi(sess, f"-interpreter-exec console \"cond {int(breakpoint_id)} {condition}\"")
            return {"ok": True}

    def set_watchpoint(self, session_id, addr, size, read=True, write=True):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            sz = int(size or 4)
            if sz >= 8:
                ty = "long long"
            elif sz >= 4:
                ty = "int"
            elif sz >= 2:
                ty = "short"
            else:
                ty = "char"
            r = self._mi(sess, f"-interpreter-exec console \"watch *({ty}*){hex(int(addr))}\"")
            self._write_transcript(session_id, f"watch *({ty}*){hex(int(addr))}", r)
            wid = 0
            return {"watchpointId": wid}

    def delete_watchpoint(self, session_id, watchpoint_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            self._mi(sess, f"-interpreter-exec console \"delete watchpoints {int(watchpoint_id)}\"")
            return {"ok": True}

    def list_watchpoints(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, "-interpreter-exec console \"info breakpoints\"")
            items = []
            return {"watchpoints": items}

    def disassemble(self, session_id, addr=None, count=64):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            start = hex(int(addr)) if addr is not None else ""
            r = self._mi(sess, f"-interpreter-exec console \"disassemble {start} {int(count)}\"")
            self._write_transcript(session_id, f"disassemble {start} {int(count)}", r)
            return {"instructions": []}

    def signal(self, session_id, sig):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            self._mi(sess, f"-exec-signal {int(sig)}")
            return {"ok": True}

    def restart(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            if not sess.target_file:
                raise GDBError(2001, "Target missing")
            self._ensure_controller(sess)
            self._mi(sess, "-exec-abort")
            args = sess.last_launch_args or []
            env = sess.last_launch_env or {}
            cwd = sess.last_launch_cwd
            if cwd:
                self._mi(sess, f"-environment-cd {cwd}")
            if env:
                for k, v in env.items():
                    self._mi(sess, f"-environment-set {k}={v}")
            if args:
                a = " ".join(str(x) for x in args)
                self._mi(sess, f"-exec-arguments {a}")
            r = self._mi(sess, "-exec-run")
            self._write_transcript(session_id, "-exec-run", r)
            return {"pid": 0, "state": 0}

    def set_breakpoint(self, session_id, file=None, line=None, symbol=None, address=None):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            if file and line:
                r = self._mi(sess, f"-break-insert {file}:{int(line)}")
                self._write_transcript(session_id, f"-break-insert {file}:{int(line)}", r)
            elif symbol:
                r = self._mi(sess, f"-break-insert {symbol}")
                self._write_transcript(session_id, f"-break-insert {symbol}", r)
            elif address is not None:
                r = self._mi(sess, f"-interpreter-exec console \"break *{hex(int(address))}\"")
                self._write_transcript(session_id, f"break *{hex(int(address))}", r)
            else:
                raise GDBError(1001, "Invalid params")
            bpid = 0
            try:
                for e in r:
                    if e.get("message") == "breakpoint-created":
                        bpid = int(e.get("payload", {}).get("bkpt", {}).get("number", 0))
                        break
            except Exception:
                pass
            return {"breakpointId": bpid, "transcript": ""}

    def delete_breakpoint(self, session_id, breakpoint_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            self._mi(sess, f"-break-delete {int(breakpoint_id)}")
            return {"ok": True}

    def list_breakpoints(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, "-break-list")
            items = []
            try:
                for e in r:
                    if e.get("message") == "done":
                        bps = e.get("payload", {}).get("BreakpointTable", {}).get("body", [])
                        for b in bps:
                            items.append({"id": int(b.get("number", 0)), "enabled": b.get("enabled", "y") == "y", "hitCount": int(b.get("times", 0))})
                        break
            except Exception:
                pass
            return {"breakpoints": items}

    def continue_process(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, "-exec-continue")
            self._write_transcript(session_id, "-exec-continue", r)
            return {"ok": True, "transcript": "(gdb) -exec-continue"}

    def pause_process(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            try:
                sess.gdb.interrupt_gdb()
            except Exception:
                pass
            return {"ok": True}

    def step_in(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, "-exec-step")
            self._write_transcript(session_id, "-exec-step", r)
            return {"ok": True, "transcript": "(gdb) -exec-step"}

    def step_over(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, "-exec-next")
            self._write_transcript(session_id, "-exec-next", r)
            return {"ok": True, "transcript": "(gdb) -exec-next"}

    def step_out(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, "-exec-finish")
            self._write_transcript(session_id, "-exec-finish", r)
            return {"ok": True, "transcript": "(gdb) -exec-finish"}

    def threads(self, session_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, "-thread-info")
            items = []
            try:
                for e in r:
                    if e.get("message") == "done":
                        for t in e.get("payload", {}).get("threads", []):
                            items.append({"id": int(t.get("id", 0)), "state": 0})
                        break
            except Exception:
                pass
            return {"threads": items}

    def frames(self, session_id, thread_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            self._mi(sess, f"-thread-select {int(thread_id)}")
            r = self._mi(sess, "-stack-list-frames")
            frames = []
            try:
                for e in r:
                    if e.get("message") == "done":
                        for fr in e.get("payload", {}).get("stack", []):
                            f = fr.get("frame", {})
                            i = int(f.get("level", 0))
                            fn = f.get("func", "")
                            fl = f.get("file", "")
                            ln = int(f.get("line", 0) or 0)
                            addr = f.get("addr")
                            pc = int(addr, 16) if isinstance(addr, str) and addr.startswith("0x") else int(addr or 0)
                            frames.append({"index": i, "function": fn, "file": fl, "line": ln, "pc": pc})
                        break
            except Exception:
                pass
            return {"frames": frames}

    def stack_trace(self, session_id, thread_id=None):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            if thread_id:
                self._mi(sess, f"-thread-select {int(thread_id)}")
            r = self._mi(sess, "-stack-list-frames")
            frames = []
            try:
                for e in r:
                    if e.get("message") == "done":
                        for fr in e.get("payload", {}).get("stack", []):
                            f = fr.get("frame", {})
                            i = int(f.get("level", 0))
                            fn = f.get("func", "")
                            fl = f.get("file", "")
                            ln = int(f.get("line", 0) or 0)
                            addr = f.get("addr")
                            pc = int(addr, 16) if isinstance(addr, str) and addr.startswith("0x") else int(addr or 0)
                            frames.append({"index": i, "function": fn, "file": fl, "line": ln, "pc": pc})
                        break
            except Exception:
                pass
            return {"frames": frames}

    def select_thread(self, session_id, thread_id):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            self._mi(sess, f"-thread-select {int(thread_id)}")
            return {"ok": True}

    def select_frame(self, session_id, thread_id, frame_index):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            self._mi(sess, f"-thread-select {int(thread_id)}")
            self._mi(sess, f"-stack-select-frame {int(frame_index)}")
            return {"ok": True}

    def evaluate(self, session_id, expr, frame_index=None):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, f"-data-evaluate-expression {expr}")
            val = None
            try:
                for e in r:
                    if e.get("message") == "done":
                        val = e.get("payload", {}).get("value")
                        break
            except Exception:
                pass
            self._write_transcript(session_id, f"-data-evaluate-expression {expr}", r)
            return {"value": val, "transcript": ""}

    def command(self, session_id: str, command: str):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, f"-interpreter-exec console \"{command}\"")
            out = []
            err = []
            try:
                for e in r:
                    if e.get("type") == "console":
                        out.append(str(e.get("payload") or ""))
                    if e.get("type") == "log":
                        err.append(str(e.get("payload") or ""))
            except Exception:
                pass
            o = "\n".join(out)
            e = "\n".join(err)
            self._write_transcript(session_id, command, r)
            return {"ok": True, "output": o, "error": e, "transcript": o}

    def read_memory(self, session_id, addr, size):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            r = self._mi(sess, f"-interpreter-exec console \"x/{int(size)}xb {hex(int(addr))}\"")
            text = ""
            try:
                for e in r:
                    if e.get("type") == "console":
                        text += str(e.get("payload") or "")
            except Exception:
                pass
            bs = []
            for tok in text.split():
                if tok.startswith("0x"):
                    continue
                try:
                    n = int(tok, 16)
                    bs.append(n)
                except Exception:
                    pass
            return {"bytes": bytes(bs).hex()}

    def write_memory(self, session_id, addr, data_hex):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            self._ensure_controller(sess)
            b = bytes.fromhex(data_hex)
            a = int(addr)
            for i, v in enumerate(b):
                self._mi(sess, f"-interpreter-exec console \"set {{unsigned char}} {hex(a+i)} = {int(v)}\"")
            return {"written": len(b)}

    def poll_events(self, session_id, limit=32):
        with self._lock:
            sess = self._sessions.get(session_id)
            if not sess:
                raise GDBError(1002, "Session not found", {"sessionId": session_id})
            items = []
            if sess.events is not None:
                while limit > 0 and sess.events:
                    items.append(sess.events.popleft())
                    limit -= 1
            return {"events": items}

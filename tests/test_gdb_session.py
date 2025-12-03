import os
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from gdb_mcp_server.session.manager import SessionManager
from gdb_mcp_server.utils.config import config


def test_create_and_list_sessions():
    m = SessionManager()
    sid = m.create_session()
    assert isinstance(sid, str) and len(sid) > 0
    lst = m.list_sessions()
    assert sid in lst


def test_transcript_logging(tmp_path):
    os.environ["GDB_MCP_CONFIG"] = str(tmp_path / "config.json")
    (tmp_path / "config.json").write_text(json.dumps({"log_dir": str(tmp_path)}))
    config.log_dir = str(tmp_path)
    m = SessionManager()
    sid = m.create_session()
    try:
        m._write_transcript(sid, "echo", [{"type": "console", "payload": "hello"}])
        p = Path(os.environ["GDB_MCP_CONFIG"]).parent / f"transcript_{sid}.log"
        assert p.exists()
        t = p.read_text(encoding="utf-8")
        assert "hello" in t
    finally:
        m.terminate_session(sid)

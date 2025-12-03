from dataclasses import dataclass
from typing import Any


@dataclass
class Session:
    session_id: str
    gdb: Any = None
    target_file: Any = None
    last_launch_args: Any = None
    last_launch_env: Any = None
    last_launch_cwd: Any = None
    last_launch_flags: Any = None
    events: Any = None

"""Private, database-scoped storage for interactive command history."""

import fcntl
import json
import os
import re
import stat
from collections import deque
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from prompt_toolkit.history import History

# Do not persist obvious credential statements. Arbitrary literals can still be sensitive.
SENSITIVE = re.compile(r"\b(?:password|passwd|identified)\b|\w+://[^\s/@]+:[^\s/@]*@", re.IGNORECASE)


def history_path(scope: tuple[str, ...]) -> Path:
    state = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not state.is_absolute():
        state = Path.home() / ".local" / "state"
    digest = sha256(json.dumps(scope).encode()).hexdigest()
    return state / "sqlc" / "history" / f"{scope[0]}-{digest}.jsonl"


class DatabaseHistory(History):
    def __init__(self, path, warn):
        super().__init__()
        self.path = path
        self.warn = warn
        self.failed = False

    @contextmanager
    def _open(self, write):
        flags = os.O_NOFOLLOW | os.O_NONBLOCK
        if write:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            flags |= os.O_WRONLY | os.O_APPEND | os.O_CREAT
        fd = os.open(self.path, flags, 0o600)
        with os.fdopen(fd, "a" if write else "r", encoding="utf-8", errors="replace") as file:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("history path is not a regular file")
            os.fchmod(fd, 0o600)
            # Lock entire records, including multiline SQL, across concurrent clients.
            fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            yield file

    def _warn(self, exc):
        if not self.failed:
            self.warn(f"cannot access history: {exc}; using session history only")
            self.failed = True

    def load_history_strings(self):
        recent = deque(maxlen=2000)
        if not self.failed:
            try:
                with self._open(write=False) as file:
                    for line in file:
                        try:
                            value = json.loads(line)
                        except ValueError:
                            continue  # Ignore an incomplete record from a terminated process.
                        if isinstance(value, str):
                            recent.append(value)
            except FileNotFoundError:
                pass  # History is created on the first write.
            except OSError as exc:
                self._warn(exc)
        return reversed(recent)

    def store_string(self, string):
        if not self.failed:
            try:
                with self._open(write=True) as file:
                    print(json.dumps(string), file=file)
            except OSError as exc:
                self._warn(exc)

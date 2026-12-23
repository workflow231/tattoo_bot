"""One local SQLite owner; abandonment never relies on elapsed time."""

import fcntl
import os
import stat
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


class WriterFence:
    def __init__(self) -> None:
        self.generation = uuid4().hex
        self._fd: int | None = None
        self._path: Path | None = None

    @contextmanager
    def hold(self, database: Path):
        if self._fd is not None:
            raise RuntimeError("writer already held")
        path = database.with_name(f"{database.name}.writer.lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.generation = uuid4().hex
            self._fd, self._path = fd, path
            self.require_exclusive()
            yield self
        finally:
            self._fd, self._path = None, None
            os.close(fd)

    def require_exclusive(self) -> None:
        if self._fd is None or self._path is None:
            raise RuntimeError("writer ownership not established")
        held = os.fstat(self._fd)
        named = self._path.lstat()
        if (
            not stat.S_ISREG(held.st_mode)
            or stat.S_IMODE(held.st_mode) != 0o600
            or held.st_uid != os.geteuid()
            or held.st_nlink != 1
            or (held.st_dev, held.st_ino) != (named.st_dev, named.st_ino)
        ):
            raise RuntimeError("writer lock no longer trusted")

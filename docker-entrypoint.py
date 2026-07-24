import os
import pwd
import sys
from pathlib import Path

APP_USER = "bot"
WRITABLE_DIRS = (Path("/app/data"), Path("/app/logs"))


def main() -> None:
    user = pwd.getpwnam(APP_USER)

    for directory in WRITABLE_DIRS:
        directory.mkdir(parents=True, exist_ok=True)
        if os.geteuid() == 0:
            _chown_tree(directory, user.pw_uid, user.pw_gid)

    if os.geteuid() == 0:
        os.initgroups(APP_USER, user.pw_gid)
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)

    if len(sys.argv) < 2:
        raise SystemExit("No command provided")

    os.execvp(sys.argv[1], sys.argv[1:])


def _chown_tree(path: Path, uid: int, gid: int) -> None:
    os.chown(path, uid, gid)

    for root, dirs, files in os.walk(path):
        for name in dirs:
            os.chown(Path(root) / name, uid, gid)
        for name in files:
            os.chown(Path(root) / name, uid, gid)


if __name__ == "__main__":
    main()

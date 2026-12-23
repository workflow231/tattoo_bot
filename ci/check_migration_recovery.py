"""A real abrupt Alembic DDL interruption on an isolated synthetic SQLite copy."""

import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

BASE = "ab40e2aa712c"
HEAD = "f1b6d3097e4c"
CUT = "booking_notices visible before ix_booking_notice_state"
CRASH_EXIT = 79
SOURCE = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve()
CHECKED_TABLES = ("users", "appointments", "booking_operations", "processed_updates")


def require(ok, text):
    if not ok:
        raise RuntimeError(text)


def scratch_root():
    value = os.environ.get("TATTOO_CI_SCRATCH")
    require(bool(value), "migration probe requires authorized test scratch")
    root = Path(value)
    require(
        root.is_absolute()
        and root.is_dir()
        and root.resolve() == root
        and root.stat().st_uid == os.geteuid(),
        "unsafe migration scratch",
    )
    return root


def guarded(directory, path):
    root = scratch_root()
    require(
        directory.parent == root
        and directory.name.startswith("migration-")
        and directory.is_dir()
        and directory.resolve() == directory
        and directory.stat().st_uid == os.geteuid()
        and path.parent == directory
        and path.resolve() == path,
        "migration path outside owned disposable directory",
    )
    return path


def open_read(directory, path):
    guarded(directory, path)
    require(path.is_file() and not path.is_symlink(), "missing or unsafe SQLite input")
    return closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True))


def subprocess_env(directory, db):
    guarded(directory, db)
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "TMPDIR": os.environ["TMPDIR"],
        "TATTOO_CI_SCRATCH": str(scratch_root()),
        "DB_PATH": str(db),
        "BOT_TIMEZONE": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHON_DOTENV_DISABLED": "1",
    }


def invoke(directory, db, *args):
    return subprocess.run(
        [sys.executable, "-B", *args],
        cwd=SOURCE,
        env=subprocess_env(directory, db),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def upgrade(directory, db, target):
    proc = invoke(
        directory,
        db,
        "-m",
        "alembic",
        "-c",
        str(SOURCE / "alembic.ini"),
        "upgrade",
        target,
    )
    require(proc.returncode == 0, "offline Alembic upgrade failed")


def backup(directory, sources, destination):
    guarded(directory, destination)
    require(not destination.exists(), "will not overwrite SQLite evidence")
    with open_read(directory, sources) as source:
        with closing(sqlite3.connect(destination)) as output:
            source.backup(output)


def snapshot(directory, db, expected_revision):
    with open_read(directory, db) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        require(
            connection.execute("PRAGMA foreign_keys").fetchone() == (1,),
            "missing FK enforcement",
        )
        require(
            connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)],
            "bad integrity",
        )
        require(
            not connection.execute("PRAGMA foreign_key_check").fetchall(),
            "broken foreign key",
        )
        require(
            connection.execute("SELECT version_num FROM alembic_version").fetchall()
            == [(expected_revision,)],
            "unverified Alembic revision",
        )
        schema = connection.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
        ).fetchall()
        index = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name='ux_appointments_busy_slot'"
        ).fetchall()
        require(len(index) == 1 and index[0][0], "missing historical busy-slot index")
        rows = {
            table: connection.execute(
                f"SELECT * FROM {table} ORDER BY rowid"
            ).fetchall()
            for table in CHECKED_TABLES
        }
        notice_schema = [
            name
            for _, name, _, _ in schema
            if name
            in {
                "booking_notices",
                "ix_booking_notice_state",
            }
        ]
        if expected_revision == BASE:
            require(not notice_schema, "partial notice DDL survived interruption")
        else:
            require(len(notice_schema) == 2, "missing final notice schema")
            require(
                not connection.execute("SELECT * FROM booking_notices").fetchall(),
                "unexpected fabricated legacy notice",
            )
        return schema, index, rows


def interrupt(directory):
    db = guarded(directory, directory / "abrupt.sqlite3")
    marker = guarded(directory, directory / "cut.txt")
    require(os.environ.get("DB_PATH") == str(db), "child DB path mismatch")
    require(
        db.is_file() and not marker.exists() and not marker.is_symlink(),
        "wrong crash input",
    )
    snapshot(directory, db, BASE)

    from alembic import command, op
    from alembic.config import Config
    from sqlalchemy import text

    actual_index = op.create_index

    def stop_after_table(name, *args, **kwargs):
        if name != "ix_booking_notice_state":
            return actual_index(name, *args, **kwargs)
        bind = op.get_bind()
        require(
            bind.in_transaction(), "fault did not occur inside migration transaction"
        )
        require(
            bind.execute(
                text("SELECT name FROM sqlite_master WHERE name='booking_notices'")
            ).scalar_one()
            == "booking_notices",
            "fault checkpoint table missing",
        )
        require(
            bind.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE name='ix_booking_notice_state'"
                )
            ).scalar_one_or_none()
            is None,
            "fault checkpoint was after index creation",
        )
        with marker.open("x", encoding="ascii") as output:
            output.write(CUT + "\n")
            output.flush()
            os.fsync(output.fileno())
        os._exit(CRASH_EXIT)

    op.create_index = stop_after_table
    command.upgrade(Config(str(SOURCE / "alembic.ini")), "head")
    raise RuntimeError("actual process cut was not reached")


def verify_cut(directory, proc):
    marker = guarded(directory, directory / "cut.txt")
    require(proc.returncode == CRASH_EXIT, "unexpected interruption subprocess status")
    require(
        marker.is_file()
        and not marker.is_symlink()
        and marker.read_text(encoding="ascii") == CUT + "\n",
        "missing or incorrect DDL checkpoint",
    )


def synthetic_rows(directory, db):
    guarded(directory, db)
    with closing(sqlite3.connect(db)) as connection, connection:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute(
            "INSERT INTO users (id,telegram_id,is_admin) VALUES (9,901,0)"
        )
        connection.execute(
            "INSERT INTO appointments (id,user_id,appointment_date,appointment_time,"
            "status,reminder_sent,request_type) VALUES "
            "(4,9,'2027-01-03','10:00','confirmed',0,'no_sketch')"
        )
        connection.execute(
            "INSERT INTO booking_operations (bot_id,update_id,actor_id,action,"
            "fingerprint,generation,state,appointment_id) VALUES "
            "(270,808,902,'confirm','fixture','prior','confirmed',4)"
        )
        connection.execute("INSERT INTO processed_updates (update_id) VALUES (808)")


def verify_recovery():
    with tempfile.TemporaryDirectory(prefix="migration-", dir=scratch_root()) as value:
        directory = Path(value)
        db = guarded(directory, directory / "abrupt.sqlite3")
        require(not db.exists(), "refused existing migration database")
        upgrade(directory, db, BASE)
        synthetic_rows(directory, db)
        old_schema, old_index, old_rows = snapshot(directory, db, BASE)
        preserved = directory / "cold.backup.sqlite3"
        backup(directory, db, preserved)
        require(
            snapshot(directory, preserved, BASE) == (old_schema, old_index, old_rows),
            "pre-upgrade backup does not match the baseline",
        )

        child = invoke(directory, db, str(SCRIPT), "--interrupt", str(directory))
        verify_cut(directory, child)
        require(
            snapshot(directory, db, BASE) == (old_schema, old_index, old_rows),
            "abrupt migration changed committed legacy contents",
        )
        upgrade(directory, db, HEAD)
        schema, index, rows = snapshot(directory, db, HEAD)
        prior_schema = [
            row
            for row in schema
            if row[1] not in {"booking_notices", "ix_booking_notice_state"}
        ]
        require(
            (prior_schema, index, rows) == (old_schema, old_index, old_rows),
            "normal upgrade changed original table/index data",
        )
        recovered = directory / "cold.restored.sqlite3"
        backup(directory, preserved, recovered)
        require(
            snapshot(directory, recovered, BASE) == (old_schema, old_index, old_rows),
            "cold backup did not restore the legacy state",
        )
        require(
            snapshot(directory, db, HEAD)[2] == old_rows,
            "restoring backup changed the upgraded fixture",
        )
        print("T09 exit79 rollback, clean upgrade, and cold restore verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--interrupt", type=Path)
    arguments = parser.parse_args()
    if arguments.interrupt is None:
        verify_recovery()
    else:
        interrupt(arguments.interrupt)

import os
import sqlite3
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from scripts.migrate import (
    APPOINTMENT_REQUEST_TYPE_REVISION,
    BOOKING_NOTICES_REVISION,
    BUSY_SLOT_REVISION,
    CONFIRMED_SLOT_REVISION,
    INITIAL_REVISION,
    PROCESSED_UPDATES_REVISION,
    WEEKLY_DAY_OFFS_REVISION,
    WORKING_HOURS_REVISION,
    _detect_existing_revision,
    _get_indexes,
    _get_tables,
    baseline_legacy_sqlite_connection,
    ensure_sqlite_parent_dir,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_detects_initial_revision_for_legacy_base_schema():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)

    assert (
        _detect_existing_revision(connection, _get_tables(connection))
        == INITIAL_REVISION
    )


def test_detects_weekly_day_offs_revision():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)
    connection.execute("CREATE TABLE weekly_day_offs (id INTEGER PRIMARY KEY)")

    assert (
        _detect_existing_revision(connection, _get_tables(connection))
        == WEEKLY_DAY_OFFS_REVISION
    )


def test_detects_confirmed_slot_revision():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)
    connection.execute("""
        CREATE UNIQUE INDEX ux_appointments_confirmed_slot
        ON appointments (appointment_date, appointment_time)
        """)

    assert (
        _detect_existing_revision(connection, _get_tables(connection))
        == CONFIRMED_SLOT_REVISION
    )


def test_detects_working_hours_revision():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)
    connection.execute("CREATE TABLE weekly_working_hours (id INTEGER PRIMARY KEY)")
    connection.execute("CREATE TABLE temporary_working_hours (id INTEGER PRIMARY KEY)")

    assert (
        _detect_existing_revision(connection, _get_tables(connection))
        == WORKING_HOURS_REVISION
    )


def test_detects_busy_slot_revision():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)
    connection.execute("""
        CREATE UNIQUE INDEX ux_appointments_busy_slot
        ON appointments (appointment_date, appointment_time)
        WHERE status IN ('pending', 'confirmed')
        """)

    assert (
        _detect_existing_revision(connection, _get_tables(connection))
        == BUSY_SLOT_REVISION
    )


def test_detects_processed_updates_revision():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)
    _create_busy_index(connection)
    connection.execute("CREATE TABLE processed_updates (update_id INTEGER PRIMARY KEY)")

    assert (
        _detect_existing_revision(connection, _get_tables(connection))
        == PROCESSED_UPDATES_REVISION
    )


def test_detects_appointment_request_type_revision():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)
    _create_busy_index(connection)
    connection.execute("CREATE TABLE processed_updates (update_id INTEGER PRIMARY KEY)")
    connection.execute(
        "ALTER TABLE appointments ADD COLUMN request_type VARCHAR(30) "
        "NOT NULL DEFAULT 'catalog_sketch'"
    )
    connection.execute(
        "ALTER TABLE appointments ADD COLUMN client_sketch_photo_file_id VARCHAR(255)"
    )

    assert (
        _detect_existing_revision(connection, _get_tables(connection))
        == APPOINTMENT_REQUEST_TYPE_REVISION
    )


def test_request_type_columns_do_not_skip_processed_updates_revision():
    connection = sqlite3.connect(":memory:")
    _create_base_tables(connection)
    connection.execute("""
        CREATE UNIQUE INDEX ux_appointments_busy_slot
        ON appointments (appointment_date, appointment_time)
        WHERE status IN ('pending', 'confirmed')
        """)
    connection.execute(
        "ALTER TABLE appointments ADD COLUMN request_type VARCHAR(30) "
        "NOT NULL DEFAULT 'catalog_sketch'"
    )
    connection.execute(
        "ALTER TABLE appointments ADD COLUMN client_sketch_photo_file_id VARCHAR(255)"
    )

    with pytest.raises(RuntimeError, match="incomplete appointment request migration"):
        _detect_existing_revision(connection, _get_tables(connection))


def test_unknown_schema_is_not_stamped():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")

    assert _detect_existing_revision(connection, _get_tables(connection)) is None


def test_baseline_legacy_sqlite_connection_creates_alembic_version():
    engine = create_engine("sqlite:///:memory:")

    with engine.begin() as connection:
        _create_base_tables(connection.connection.driver_connection)

        baseline_legacy_sqlite_connection(connection)

        revision = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()

    assert revision == INITIAL_REVISION


def test_baseline_legacy_sqlite_connection_stamps_request_type_revision():
    engine = create_engine("sqlite:///:memory:")

    with engine.begin() as connection:
        raw_connection = connection.connection.driver_connection
        _create_base_tables(raw_connection)
        _create_busy_index(raw_connection)
        raw_connection.execute(
            "CREATE TABLE processed_updates (update_id INTEGER PRIMARY KEY)"
        )
        raw_connection.execute(
            "ALTER TABLE appointments ADD COLUMN request_type VARCHAR(30) "
            "NOT NULL DEFAULT 'catalog_sketch'"
        )
        raw_connection.execute(
            "ALTER TABLE appointments ADD COLUMN client_sketch_photo_file_id VARCHAR(255)"
        )

        baseline_legacy_sqlite_connection(connection)

        revision = connection.execute(
            text("SELECT version_num FROM alembic_version")
        ).scalar_one()

    assert revision == APPOINTMENT_REQUEST_TYPE_REVISION


def test_alembic_upgrade_handles_existing_legacy_tables(tmp_path):
    db_path = tmp_path / "legacy.db"
    connection = sqlite3.connect(db_path)
    _create_base_tables(connection)
    connection.commit()
    connection.close()

    env = {**os.environ, "DB_PATH": str(db_path)}
    subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )

    connection = sqlite3.connect(db_path)
    tables = _get_tables(connection)
    indexes = _get_indexes(connection)
    appointment_columns = {
        row[1]: row for row in connection.execute("PRAGMA table_info(appointments)")
    }
    revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[
        0
    ]
    connection.close()

    assert "processed_updates" in tables
    assert "ux_appointments_busy_slot" in indexes
    assert appointment_columns["sketch_id"][3] == 0
    assert appointment_columns["request_type"][3] == 1
    assert "client_sketch_photo_file_id" in appointment_columns
    assert "booking_operations" in tables
    assert revision == BOOKING_NOTICES_REVISION


def test_ensure_sqlite_parent_dir_creates_nested_directory(tmp_path):
    db_path = tmp_path / "nested" / "data" / "tattoo_bot.db"

    ensure_sqlite_parent_dir(db_path)

    assert db_path.parent.is_dir()
    assert not db_path.exists()


def test_alembic_upgrade_creates_missing_db_parent_directory(tmp_path):
    db_path = tmp_path / "missing" / "data" / "tattoo_bot.db"
    env = {**os.environ, "DB_PATH": str(db_path)}

    subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
    )

    assert db_path.exists()


def _create_base_tables(connection: sqlite3.Connection) -> None:
    connection.execute("CREATE TABLE schedule_exceptions (id INTEGER PRIMARY KEY)")
    connection.execute("CREATE TABLE styles (id INTEGER PRIMARY KEY)")
    connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
    connection.execute("CREATE TABLE sketches (id INTEGER PRIMARY KEY)")
    connection.execute("""
        CREATE TABLE appointments (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            sketch_id INTEGER,
            appointment_date DATE,
            appointment_time TIME,
            status VARCHAR(30),
            reminder_sent BOOLEAN
        )
        """)


def _create_busy_index(connection):
    connection.execute("""
        CREATE UNIQUE INDEX ux_appointments_busy_slot
        ON appointments (appointment_date, appointment_time)
        WHERE status IN ('pending', 'confirmed')
    """)


@pytest.mark.parametrize("index", ["missing", "corrupt", "uppercase", "space"])
def test_does_not_stamp_versionless_late_schema_without_exact_busy_index(index):
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        raw = connection.connection.driver_connection
        _create_base_tables(raw)
        raw.execute("CREATE TABLE processed_updates (update_id INTEGER PRIMARY KEY)")
        raw.execute("ALTER TABLE appointments ADD COLUMN request_type TEXT")
        raw.execute(
            "ALTER TABLE appointments ADD COLUMN client_sketch_photo_file_id TEXT"
        )
        if index == "corrupt":
            raw.execute("""
                CREATE INDEX ux_appointments_busy_slot
                ON appointments(appointment_date, appointment_time)
                WHERE status = 'pending'
            """)
        if index in {"uppercase", "space"}:
            predicate = {
                "uppercase": "status IN ('PENDING','CONFIRMED')",
                "space": "status IN ('pend ing','confirmed')",
            }[index]
            raw.execute(
                "CREATE UNIQUE INDEX ux_appointments_busy_slot "
                "ON appointments(appointment_date,appointment_time) WHERE " + predicate
            )
            # Independently confirm the fixture does not protect actual pending rows.
            for _ in range(2):
                raw.execute(
                    "INSERT INTO appointments(appointment_date,appointment_time,status)"
                    " VALUES ('2027-01-03','10:00','pending')"
                )
        with pytest.raises(RuntimeError, match="busy-slot index"):
            _detect_existing_revision(raw, _get_tables(raw))
        with pytest.raises(RuntimeError, match="busy-slot index"):
            baseline_legacy_sqlite_connection(connection)
        assert "alembic_version" not in _get_tables(raw)


def test_accepts_known_busy_index_sql_with_formatted_quoted_identifiers():
    with sqlite3.connect(":memory:") as connection:
        _create_base_tables(connection)
        connection.execute("""
            create   unique index "ux_appointments_busy_slot"
            on "Appointments"( "appointment_date" , appointment_time )
            WhErE "Status" In ('pending', 'confirmed');
        """)
        assert (
            _detect_existing_revision(connection, _get_tables(connection))
            == BUSY_SLOT_REVISION
        )

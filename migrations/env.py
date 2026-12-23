import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool, text

import db.models  # noqa: F401
from db.session import Base
from scripts.migrate import baseline_legacy_sqlite_connection, ensure_sqlite_parent_dir

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
PROJECT_ROOT = Path(__file__).resolve().parents[1]

load_dotenv(PROJECT_ROOT / ".env")

config = context.config


def get_db_path() -> Path:
    raw_path = os.getenv("DB_PATH")

    if not raw_path:
        return PROJECT_ROOT / "tattoo_bot.db"

    # Фикс, если случайно указал /D:/projects/...
    if raw_path.startswith("/") and len(raw_path) > 2 and raw_path[2] == ":":
        raw_path = raw_path[1:]

    db_path = Path(raw_path)

    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path

    return db_path.resolve()


DB_PATH = get_db_path()
ensure_sqlite_parent_dir(DB_PATH)
ALEMBIC_DB_URL = f"sqlite:///{DB_PATH.as_posix()}"

config.set_main_option("sqlalchemy.url", ALEMBIC_DB_URL)

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        connection.execute(text("PRAGMA foreign_keys=ON"))
        baseline_legacy_sqlite_connection(connection)
        connection.commit()
        # sqlite3 legacy mode otherwise autocommits DDL outside an actual BEGIN.
        # Keep schema, index and Alembic revision changes atomic on restart.
        with connection.begin():
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                transactional_ddl=True,
            )
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

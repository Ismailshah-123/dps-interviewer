
import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.core.config import settings
from app.db.base import Base

config = context.config


def _resolve_url() -> str:
    """Pick the database URL, letting a caller override the application settings.

    `settings` is an lru_cached singleton built at import time, so overwriting
    sqlalchemy.url from it unconditionally made migrations impossible to run against any
    other database -- which is why there were no migration tests. An explicit override
    now wins, in this order:

      1. `alembic -x db_url=...`
      2. a sqlalchemy.url set programmatically before invoking an alembic command
      3. the application settings (the normal path for every real deployment)
    """
    forced = context.get_x_argument(as_dictionary=True).get("db_url")
    if forced:
        return forced

    configured = config.get_main_option("sqlalchemy.url", None)
    # alembic.ini ships a placeholder; treat it as "not set" so deployments still follow
    # DATABASE_URL rather than silently migrating a stray local SQLite file.
    if configured and configured != _INI_PLACEHOLDER:
        return configured

    return settings.database_url


_INI_PLACEHOLDER = "sqlite:///./dps.db"

config.set_main_option("sqlalchemy.url", _resolve_url().replace("%", "%%"))

if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations():
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online():
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

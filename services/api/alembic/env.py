from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool, text

from workspace_api.config import resolve_secrets
from workspace_api.db import Base

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logging", True):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    url = config.attributes.get("database_url") or resolve_secrets(os.environ).get("DATABASE_URL")
    if not url:
        raise RuntimeError("Set DATABASE_URL to run migrations")
    return str(url)


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        # Two deployments starting together must not migrate at the same time.
        connection.execute(text("SELECT pg_advisory_lock(hashtext('workspace-migrations'))"))
        # Data migrations must see every tenant's rows (row-level security, ADR-0022).
        connection.execute(text("SELECT set_config('app.tenant_id', '*', false)"))
        # A migration that waits for a table makes every later query on it wait too. Give up instead:
        # the job tries again, and people can keep working in between.
        connection.execute(text("SELECT set_config('lock_timeout', '10s', false)"))
        connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

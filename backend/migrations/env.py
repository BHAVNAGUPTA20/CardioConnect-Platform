"""Alembic environment. Uses the synchronous psycopg2 driver for migrations."""

import os

from alembic import context
from sqlalchemy import create_engine, pool

from app import models  # noqa: F401  (registers tables)
from app.config import get_settings
from app.db import Base

target_metadata = Base.metadata

MODULE_TABLES = {"monitoring_plans", "monitoring_thresholds", "vital_readings", "diet_templates", "diet_plans"}


def include_object(obj, name, type_, reflected, compare_to):
    # Used only when generating the split core/module migrations.
    if os.environ.get("CC_MIGRATION_CORE_ONLY") == "1" and type_ == "table" and name in MODULE_TABLES:
        return False
    return True


def sync_url() -> str:
    return os.environ.get("CC_MIGRATION_URL") or get_settings().database_url.replace("+asyncpg", "+psycopg2")


def run_migrations_offline() -> None:
    context.configure(
        url=sync_url(), target_metadata=target_metadata, literal_binds=True, include_object=include_object
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(sync_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, include_object=include_object, compare_type=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

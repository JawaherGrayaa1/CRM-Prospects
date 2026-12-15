from alembic import context
from sqlalchemy import create_engine

from app.core.config import get_settings


def _sync_url() -> str:
    # Migrations use the sync psycopg driver (multi-statement DDL); runtime uses asyncpg.
    return get_settings().database_admin_url.replace("+asyncpg", "+psycopg")


def run_migrations_offline() -> None:
    context.configure(url=_sync_url(), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # Runs as the owner role; the API and worker connect as the non-owner app role.
    engine = create_engine(_sync_url())
    with engine.connect() as connection:
        context.configure(connection=connection, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

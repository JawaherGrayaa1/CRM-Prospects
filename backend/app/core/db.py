"""Database engine and tenant-scoped sessions.

Tenant isolation is enforced by Postgres row-level security, not by application code
remembering to add WHERE tenant_id = ... Every tenant-scoped transaction sets the
transaction-local GUC `app.tenant_id`; RLS policies compare against it. Because the
setting is transaction-local (set_config(..., true)) it can never leak to another request
through the connection pool.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: AsyncEngine | None = None
_admin_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        s = get_settings()
        _engine = create_async_engine(s.database_url, pool_size=s.db_pool_size, pool_pre_ping=True)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_admin_engine() -> AsyncEngine:
    global _admin_engine
    if _admin_engine is None:
        _admin_engine = create_async_engine(get_settings().database_admin_url, pool_pre_ping=True)
    return _admin_engine


def sessionmaker() -> async_sessionmaker[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None
    return _sessionmaker


async def set_tenant(session: AsyncSession, tenant_id: UUID) -> None:
    await session.execute(
        text("select set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)}
    )


@asynccontextmanager
async def tenant_session(tenant_id: UUID) -> AsyncIterator[AsyncSession]:
    """A session whose single transaction is bound to one tenant. Commits on success."""
    async with sessionmaker()() as session:
        async with session.begin():
            await set_tenant(session, tenant_id)
            yield session


@asynccontextmanager
async def system_session() -> AsyncIterator[AsyncSession]:
    """A session with no tenant set: RLS hides every tenant row. Used for global reference
    data (places, tenants lookup) and for the job-claim function."""
    async with sessionmaker()() as session:
        async with session.begin():
            yield session


async def dispose_engines() -> None:
    global _engine, _admin_engine, _sessionmaker
    for e in (_engine, _admin_engine):
        if e is not None:
            await e.dispose()
    _engine = _admin_engine = _sessionmaker = None

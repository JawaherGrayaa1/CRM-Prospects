from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import sessionmaker, set_tenant
from app.core.security import Principal, current_principal


async def tenant_db(
    principal: Annotated[Principal, Depends(current_principal)],
) -> AsyncIterator[AsyncSession]:
    """One transaction per request, scoped to the caller's tenant via RLS."""
    async with sessionmaker()() as session:
        async with session.begin():
            await set_tenant(session, principal.tenant_id)
            yield session


TenantDB = Annotated[AsyncSession, Depends(tenant_db)]

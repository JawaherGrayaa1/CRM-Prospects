from uuid import UUID

from sqlalchemy import text

from app.core.db import system_session


async def provision(erp_tenant_id: str, name: str) -> UUID:
    """Idempotent: the same ERP tenant id always maps to the same module tenant."""
    async with system_session() as s:
        res = await s.execute(
            text("SELECT provision_tenant(:e, :n)"), {"e": erp_tenant_id, "n": name}
        )
        return res.scalar_one()

from fastapi import APIRouter, HTTPException, status

from app.api.schemas import DevLoginIn, TokenOut
from app.core.config import get_settings
from app.core.security import CurrentPrincipal, issue_token
from app.modules.tenancy.service import provision

router = APIRouter(tags=["auth"])


@router.post("/auth/dev-login", response_model=TokenOut)
async def dev_login(body: DevLoginIn) -> TokenOut:
    """Development stand-in for the ERP's SSO: provisions the tenant (as the
    module.subscribed event will) and returns a token with the same claims the ERP's
    OIDC token will carry. Disabled when WP_DEV_LOGIN_ENABLED=false."""
    if not get_settings().dev_login_enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    tid = await provision(body.erp_tenant_id, body.tenant_name)
    token = issue_token(user_id=body.email, tenant_id=tid, email=body.email, roles=list(body.roles))
    return TokenOut(access_token=token, tenant_id=tid)


@router.get("/me")
async def me(p: CurrentPrincipal) -> dict:
    return {
        "user_id": p.user_id,
        "email": p.email,
        "tenant_id": str(p.tenant_id),
        "roles": list(p.roles),
    }

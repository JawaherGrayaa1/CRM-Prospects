from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import get_settings

ROLES = ("admin", "manager", "sdr", "viewer")
WRITE_ROLES = ("admin", "manager", "sdr")

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: UUID
    email: str
    roles: tuple[str, ...]

    def can_write(self) -> bool:
        return any(r in WRITE_ROLES for r in self.roles)


def issue_token(*, user_id: str, tenant_id: UUID, email: str, roles: list[str]) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    claims = {
        "sub": user_id,
        "tid": str(tenant_id),
        "email": email,
        "roles": roles,
        "iss": s.jwt_issuer,
        "aud": s.jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=s.jwt_ttl_minutes),
    }
    return jwt.encode(claims, s.jwt_secret.get_secret_value(), algorithm="HS256")


def decode_token(token: str) -> Principal:
    s = get_settings()
    try:
        c = jwt.decode(
            token,
            s.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            audience=s.jwt_audience,
            issuer=s.jwt_issuer,
        )
        return Principal(
            user_id=c["sub"],
            tenant_id=UUID(c["tid"]),
            email=c.get("email", ""),
            roles=tuple(r for r in c.get("roles", []) if r in ROLES),
        )
    except (jwt.PyJWTError, KeyError, ValueError) as e:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from e


def current_principal(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    return decode_token(creds.credentials)


def require_writer(p: Annotated[Principal, Depends(current_principal)]) -> Principal:
    if not p.can_write():
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Read-only role")
    return p


def require_manager(p: Annotated[Principal, Depends(current_principal)]) -> Principal:
    if not {"admin", "manager"} & set(p.roles):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only a manager or admin can change this")
    return p


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
Writer = Annotated[Principal, Depends(require_writer)]
Manager = Annotated[Principal, Depends(require_manager)]

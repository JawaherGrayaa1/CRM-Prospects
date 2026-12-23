"""The sender profile: who writes, what they sell and in what tone (EF-01, EF-05).
Stored in tenants.settings["messaging"], one per tenant."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import HtmlSignatureRow, Tenant

Language = Literal["fr", "en", "ar"]
Tone = Literal["professional", "friendly", "direct"]

SETTINGS_KEY = "messaging"
REQUIRED = ("company_name", "offer", "signature", "postal_address")


class SenderProfile(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    company_name: str = Field(default="", max_length=120)
    offer: str = Field(default="", max_length=600)
    value_proposition: str = Field(default="", max_length=600)
    call_to_action: str = Field(default="", max_length=200)
    tone: Tone = "professional"
    default_language: Language = "fr"
    signature: str = Field(default="", max_length=400)
    website: str = Field(default="", max_length=200)  # the logo links to it
    accent_color: str = Field(default="#315b91", pattern=r"^#[0-9a-fA-F]{6}$")
    postal_address: str = Field(default="", max_length=300)
    source_notice: str = Field(default="", max_length=300)  # empty = standard text
    forbidden_words: list[str] = Field(default_factory=list, max_length=50)
    max_words: int = Field(default=150, ge=50, le=400)

    # Text of the signature uploaded as an HTML file, which then replaces `signature` and the
    # logo. Read from its own table: never stored here, and ignored when a client sends it.
    html_signature_text: str | None = None

    @field_validator("forbidden_words")
    @classmethod
    def _clean(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(w.strip()[:60] for w in v if w.strip()))

    @field_validator("website")
    @classmethod
    def _website(cls, v: str) -> str:
        if v and not v.lower().startswith(("http://", "https://")):
            v = f"https://{v}"
        if v and not re.fullmatch(r"https?://[^\s\"'<>]+", v, re.I):
            raise ValueError("not a web address")
        return v

    def missing(self) -> list[str]:
        given = {"signature"} if self.html_signature_text is not None else set()
        return [f for f in REQUIRED if f not in given and not getattr(self, f)]

    def signature_text(self) -> str:
        return self.signature if self.html_signature_text is None else self.html_signature_text


async def load_profile(s: AsyncSession) -> SenderProfile:
    # RLS shows the current tenant's row only.
    settings = (await s.execute(select(Tenant.settings))).scalar_one()
    profile = SenderProfile.model_validate(settings.get(SETTINGS_KEY) or {})
    return await with_html_signature(s, profile)


async def with_html_signature(s: AsyncSession, profile: SenderProfile) -> SenderProfile:
    text = (await s.execute(select(HtmlSignatureRow.plain))).scalar_one_or_none()
    return profile.model_copy(update={"html_signature_text": text})


async def save_profile(s: AsyncSession, profile: SenderProfile) -> None:
    stored = profile.model_dump(exclude={"html_signature_text"})
    # `||` replaces this key only, so other settings are never overwritten.
    await s.execute(
        update(Tenant)
        .where(Tenant.id == func.current_tenant())
        .values(settings=Tenant.settings.op("||")({SETTINGS_KEY: stored}))
    )

"""The general dashboard: is prospecting producing anything (screen E02, EF-80)?"""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter

from app.api.deps import TenantDB
from app.api.routes_campaigns import _campaigns
from app.api.schemas import (
    DashboardCampaign,
    DashboardEvent,
    DashboardFigures,
    DashboardOut,
    DashboardWeek,
)
from app.core.security import CurrentPrincipal
from app.models import Campaign
from app.modules.dashboard import service

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("", response_model=DashboardOut)
async def dashboard(
    db: TenantDB, _: CurrentPrincipal, days: Literal["7", "30", "90", "365"] = "30"
):
    now = datetime.now(UTC)
    kind = await service.shown_kind(db)
    current, previous = service.periods(now, int(days))
    tz = await service.timezone(db)
    weeks = await service.replies_by_week(db, kind, now, tz)
    running = [
        c
        for c in await _campaigns(db, Campaign.status.in_(("active", "paused")))
        if c.status != "finished"
    ]
    contacted = await service.contacted_by_campaign(db, [c.id for c in running])
    return DashboardOut(
        days=int(days),
        test=kind == "test",
        current=DashboardFigures(**asdict(await service.figures(db, kind, *current))),
        previous=DashboardFigures(**asdict(await service.figures(db, kind, *previous))),
        weeks=[DashboardWeek(start=d, number=d.isocalendar().week, replies=n) for d, n in weeks],
        activity=[DashboardEvent(**asdict(e)) for e in await service.activity(db, kind, tz)],
        campaigns=[
            DashboardCampaign(
                id=c.id,
                name=c.name,
                test=c.kind == "test",
                status=c.status,
                contacted=contacted.get(c.id, 0),
                replied=c.counts.get("replied", 0),
            )
            for c in running
        ],
    )

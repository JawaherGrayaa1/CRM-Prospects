from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import TenantDB
from app.models import Place
from app.modules.places.geo import GOVERNORATES
from app.modules.places.sectors import SECTORS

router = APIRouter(prefix="/reference", tags=["reference"])


@router.get("/sectors")
async def sectors() -> list[dict]:
    return [
        {"key": s.key, "label_fr": s.label_fr, "label_en": s.label_en} for s in SECTORS.values()
    ]


@router.get("/governorates")
async def governorates() -> list[dict]:
    return [{"code": c, "name_fr": fr, "name_ar": ar} for c, (fr, ar) in GOVERNORATES.items()]


@router.get("/categories")
async def categories(db: TenantDB, source: str = "overture", limit: int = 300) -> list[dict]:
    rows = await db.execute(
        select(Place.category, func.count())
        .where(Place.source == source, Place.category.is_not(None))
        .group_by(Place.category)
        .order_by(func.count().desc())
        .limit(min(limit, 1000))
    )
    return [{"category": c, "count": n} for c, n in rows.all()]


@router.get("/stats")
async def stats(db: TenantDB) -> list[dict]:
    rows = await db.execute(
        select(
            Place.source,
            func.max(Place.source_release),
            func.count(),
            func.count().filter(func.cardinality(Place.phones) > 0),
            func.count().filter(func.cardinality(Place.emails) > 0),
            func.count().filter(Place.domain.is_not(None)),
        ).group_by(Place.source)
    )
    return [
        {
            "source": s,
            "release": r,
            "places": n,
            "with_phone": ph,
            "with_email": em,
            "with_website": web,
        }
        for s, r, n, ph, em, web in rows.all()
    ]

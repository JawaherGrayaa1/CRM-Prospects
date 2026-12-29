"""Load reference places (Overture extract, OSM shapefiles) into the `places` table.

Each load is idempotent: rows are upserted on (source, source_id) and rows of the same
source that were not seen in this run are deleted, so a monthly refresh converges to the
new release. Loading runs as the owner role (places is read-only for the app role).
"""

from __future__ import annotations

import io
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from app.core.config import get_settings
from app.core.logging import get_logger
from app.modules.places.geo import AdminLookup
from app.modules.places.sectors import is_prospectable, sectors_for
from app.modules.places.text import (
    domain_of,
    normalize_email,
    normalize_name,
    normalize_phone,
    normalize_url,
)

log = get_logger(__name__)

COLUMNS = [
    "source",
    "source_id",
    "source_release",
    "name",
    "name_norm",
    "category",
    "category_path",
    "sectors",
    "lat",
    "lon",
    "governorate_code",
    "delegation",
    "locality",
    "address",
    "postcode",
    "websites",
    "domain",
    "phones",
    "emails",
    "socials",
    "source_confidence",
    "operating_status",
]


@dataclass
class PlaceRow:
    source: str
    source_id: str
    name: str
    lat: float | None
    lon: float | None
    source_release: str | None = None
    category: str | None = None
    category_path: list[str] = field(default_factory=list)
    locality: str | None = None
    address: str | None = None
    postcode: str | None = None
    websites: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    socials: list[str] = field(default_factory=list)
    source_confidence: float | None = None
    operating_status: str | None = None
    # Set by a source that maps its own categories; otherwise worked out from `category`.
    sectors: list[str] | None = None
    # Only used for a place without coordinates; otherwise they decide.
    governorate_code: str | None = None


@dataclass
class LoadStats:
    source: str
    read: int = 0
    skipped_not_prospect: int = 0
    skipped_outside: int = 0
    skipped_no_name: int = 0
    loaded: int = 0
    deleted_stale: int = 0
    seconds: float = 0.0


def _pg_array(values: Iterable[str]) -> str:
    items = []
    for v in values:
        v = v.replace("\\", "\\\\").replace('"', '\\"')
        items.append(f'"{v}"')
    return "{" + ",".join(items) + "}"


def _copy_escape(v) -> str:
    if v is None:
        return r"\N"
    s = str(v)
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def _finalize(row: PlaceRow, admin: AdminLookup, stats: LoadStats) -> list | None:
    if not row.name or not row.name.strip():
        stats.skipped_no_name += 1
        return None
    if not is_prospectable(row.source, row.category):
        stats.skipped_not_prospect += 1
        return None
    gov = deleg = None
    if row.lat is not None and row.lon is not None:
        gov, deleg = admin.lookup(row.lon, row.lat)
    else:  # no coordinates: trust the governorate the source states
        gov = row.governorate_code
    if gov is None:  # outside Tunisia (the bbox includes parts of Algeria/Libya)
        stats.skipped_outside += 1
        return None
    websites = [u for u in (normalize_url(w) for w in row.websites) if u]
    domain = next((d for d in (domain_of(w) for w in websites) if d), None)
    phones = []
    for p in row.phones:
        n = normalize_phone(p)
        if n and n[0] not in phones:
            phones.append(n[0])
    emails = []
    for e in row.emails:
        n = normalize_email(e)
        if n and n not in emails:
            emails.append(n)
    return [
        row.source,
        row.source_id,
        row.source_release,
        row.name.strip(),
        normalize_name(row.name),
        row.category,
        _pg_array(row.category_path),
        _pg_array(
            sectors_for(row.source, row.category, row.category_path)
            if row.sectors is None
            else row.sectors
        ),
        row.lat,
        row.lon,
        gov,
        deleg,
        row.locality,
        row.address,
        row.postcode,
        _pg_array(websites),
        domain,
        _pg_array(phones),
        _pg_array(emails),
        _pg_array(row.socials),
        row.source_confidence,
        row.operating_status,
    ]


def load_rows(source: str, rows: Iterator[PlaceRow], admin: AdminLookup) -> LoadStats:
    stats = LoadStats(source=source)
    t0 = time.monotonic()
    url = get_settings().database_admin_url.replace("postgresql+asyncpg", "postgresql")
    buf = io.StringIO()
    for r in rows:
        stats.read += 1
        vals = _finalize(r, admin, stats)
        if vals is None:
            continue
        buf.write("\t".join(_copy_escape(v) for v in vals) + "\n")
        stats.loaded += 1
    buf.seek(0)

    cols = ", ".join(COLUMNS)
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS[2:])
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE places_stage (LIKE places INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        with cur.copy(f"COPY places_stage ({cols}) FROM STDIN") as cp:
            while chunk := buf.read(1 << 20):
                cp.write(chunk)
        cur.execute("SELECT now()")
        run_started = cur.fetchone()[0]
        cur.execute(
            f"""INSERT INTO places ({cols}, loaded_at)
                SELECT DISTINCT ON (source, source_id) {cols}, now() FROM places_stage
                ON CONFLICT (source, source_id) DO UPDATE SET {updates}, loaded_at = now()"""
        )
        cur.execute(
            "DELETE FROM places WHERE source = %s AND loaded_at < %s", (source, run_started)
        )
        stats.deleted_stale = cur.rowcount
        conn.commit()
    stats.seconds = round(time.monotonic() - t0, 1)
    log.info("places.loaded", **stats.__dict__)
    return stats


# ------------------------------------------------------------------------- Overture
def iter_overture(path: Path) -> Iterator[PlaceRow]:
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(path)
    meta = pf.schema_arrow.metadata or {}
    release = meta.get(b"overture_release", b"").decode() or None
    for batch in pf.iter_batches(batch_size=5000):
        for r in batch.to_pylist():
            if r.get("operating_status") in ("permanently_closed", "temporarily_closed"):
                continue
            bbox = r["bbox"]
            names = r.get("names") or {}
            tax = r.get("taxonomy") or {}
            addr = (r.get("addresses") or [None])[0] or {}
            yield PlaceRow(
                source="overture",
                source_id=r["id"],
                source_release=release,
                name=names.get("primary") or "",
                lat=(bbox["ymin"] + bbox["ymax"]) / 2,
                lon=(bbox["xmin"] + bbox["xmax"]) / 2,
                category=r.get("basic_category") or tax.get("primary"),
                category_path=list(tax.get("hierarchy") or []),
                locality=addr.get("locality"),
                address=addr.get("freeform"),
                postcode=addr.get("postcode"),
                websites=list(r.get("websites") or []),
                phones=list(r.get("phones") or []),
                emails=list(r.get("emails") or []),
                socials=list(r.get("socials") or []),
                source_confidence=r.get("confidence"),
                operating_status=r.get("operating_status"),
            )


# ------------------------------------------------------------------------- OSM
def iter_osm(shp_dir: Path, release: str | None = None) -> Iterator[PlaceRow]:
    """Geofabrik free shapefiles: POI points and POI polygons (centroid)."""
    import shapefile
    from shapely.geometry import shape

    layers = [("gis_osm_pois_free_1", "n"), ("gis_osm_pois_a_free_1", "a")]
    for layer, prefix in layers:
        p = shp_dir / layer
        if not p.with_suffix(".shp").exists():
            continue
        with shapefile.Reader(str(p), encoding="utf-8") as r:
            for sr in r.iterShapeRecords():
                rec = sr.record.as_dict()
                if prefix == "n":
                    lon, lat = sr.shape.points[0]
                else:
                    pt = shape(sr.shape.__geo_interface__).representative_point()
                    lon, lat = pt.x, pt.y
                yield PlaceRow(
                    source="osm",
                    source_id=f"{prefix}{rec['osm_id']}",
                    source_release=release,
                    name=rec.get("name") or "",
                    lat=lat,
                    lon=lon,
                    category=rec.get("fclass"),
                )

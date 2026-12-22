"""Extract Overture Maps places for a bounding box into a local GeoParquet-like file.

Overture publishes monthly releases on a public S3 bucket. We read only the row groups
whose bbox statistics intersect the requested area (predicate pushdown), so a country
extract reads a small fraction of the ~12 GB global places theme.

This is an offline, repeatable step: `extract` downloads to a parquet file, and
`places.loader` loads that file into Postgres. Keeping them separate means the
expensive network step is cached and the load is idempotent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.dataset as ds
import pyarrow.fs as pafs
import pyarrow.parquet as pq

log = logging.getLogger(__name__)

BUCKET = "overturemaps-us-west-2"
REGION = "us-west-2"

# Tunisia, with a small margin. Points outside the country are dropped later by the
# governorate point-in-polygon lookup.
TUNISIA_BBOX = (7.4, 30.1, 11.7, 37.6)

COLUMNS = [
    "id",
    "names",
    "categories",
    "basic_category",
    "taxonomy",
    "confidence",
    "websites",
    "socials",
    "emails",
    "phones",
    "addresses",
    "operating_status",
    "bbox",
]


@dataclass(frozen=True)
class ExtractResult:
    release: str
    rows: int
    path: Path


def _fs() -> pafs.S3FileSystem:
    return pafs.S3FileSystem(anonymous=True, region=REGION)


def latest_release(fs: pafs.FileSystem | None = None) -> str:
    fs = fs or _fs()
    infos = fs.get_file_info(pafs.FileSelector(f"{BUCKET}/release/"))
    releases = sorted(i.base_name for i in infos if i.type == pafs.FileType.Directory)
    if not releases:
        raise RuntimeError("No Overture releases found")
    return releases[-1]


def extract(
    out: Path,
    bbox: tuple[float, float, float, float] = TUNISIA_BBOX,
    release: str | None = None,
) -> ExtractResult:
    fs = _fs()
    release = release or latest_release(fs)
    path = f"{BUCKET}/release/{release}/theme=places/type=place/"
    dataset = ds.dataset(path, filesystem=fs, format="parquet")
    available = set(dataset.schema.names)
    columns = [c for c in COLUMNS if c in available]

    xmin, ymin, xmax, ymax = bbox
    flt = (
        (pc.field("bbox", "xmin") >= xmin)
        & (pc.field("bbox", "xmax") <= xmax)
        & (pc.field("bbox", "ymin") >= ymin)
        & (pc.field("bbox", "ymax") <= ymax)
    )
    log.info("Extracting Overture places release=%s bbox=%s", release, bbox)
    table: pa.Table = dataset.to_table(columns=columns, filter=flt)
    out.parent.mkdir(parents=True, exist_ok=True)
    table = table.replace_schema_metadata({b"overture_release": release.encode()})
    pq.write_table(table, out, compression="zstd")
    return ExtractResult(release=release, rows=table.num_rows, path=out)


def extract_divisions(out: Path, country: str = "TN", release: str | None = None) -> ExtractResult:
    """Download the country's governorate (`region`) and delegation (`county`) land
    polygons from Overture's divisions theme. They carry ISO 3166-2 codes, so places can
    be assigned to governorates without the Geofabrik OSM shapefiles."""
    fs = _fs()
    release = release or latest_release(fs)
    path = f"{BUCKET}/release/{release}/theme=divisions/type=division_area/"
    dataset = ds.dataset(path, filesystem=fs, format="parquet")
    flt = (
        (pc.field("country") == country)
        & pc.field("subtype").isin(["region", "county"])
        & (pc.field("class") == "land")
    )
    log.info("Extracting Overture divisions release=%s country=%s", release, country)
    table: pa.Table = dataset.to_table(
        columns=["id", "subtype", "region", "names", "geometry"], filter=flt
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    table = table.replace_schema_metadata({b"overture_release": release.encode()})
    pq.write_table(table, out, compression="zstd")
    return ExtractResult(release=release, rows=table.num_rows, path=out)

"""Operational commands: `python -m app.cli --help`."""

from pathlib import Path

import typer

from app.core.config import get_settings
from app.core.logging import configure_logging

cli = typer.Typer(no_args_is_help=True, add_completion=False)


@cli.callback()
def _setup() -> None:
    s = get_settings()
    configure_logging(s.log_level, json=s.env == "prod")


@cli.command("extract-overture")
def extract_overture(
    out: Path = typer.Option(Path("data/overture_tn_places.parquet")),
    release: str = typer.Option(None, help="Overture release, e.g. 2026-11-18.0. Default: latest"),
) -> None:
    """Download Overture places for Tunisia from the public S3 bucket."""
    from app.modules.places.overture_extract import extract

    r = extract(out, release=release)
    typer.echo(f"Extracted {r.rows} places from release {r.release} to {r.path}")


@cli.command("load-places")
def load_places(
    admin_areas: Path = typer.Option(
        Path("data/osm/gis_osm_adminareas_a_free_1"),
        help="OSM admin areas shapefile (without extension), used to assign governorates",
    ),
    overture: Path = typer.Option(None, help="Overture extract parquet"),
    osm_dir: Path = typer.Option(None, help="Directory with Geofabrik OSM shapefiles"),
    osm_release: str = typer.Option(None, help="OSM extract date, e.g. 2026-12-09"),
) -> None:
    """Load reference places into Postgres (idempotent upsert per source)."""
    from app.modules.places.geo import AdminLookup
    from app.modules.places.loader import iter_osm, iter_overture, load_rows

    admin = AdminLookup.from_shapefile(admin_areas)
    if overture:
        s = load_rows("overture", iter_overture(overture), admin)
        typer.echo(s)
    if osm_dir:
        s = load_rows("osm", iter_osm(osm_dir, osm_release), admin)
        typer.echo(s)


@cli.command("provision-tenant")
def provision_tenant(erp_tenant_id: str, name: str) -> None:
    """Create a tenant (what the ERP's module.subscribed event will trigger)."""
    import asyncio

    from app.modules.tenancy.service import provision

    tid = asyncio.run(provision(erp_tenant_id, name))
    typer.echo(str(tid))


if __name__ == "__main__":
    cli()

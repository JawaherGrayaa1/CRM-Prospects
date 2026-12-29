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
    divisions: Path = typer.Option(
        None,
        help="Overture divisions parquet (from extract-overture-divisions); used instead "
        "of --admin-areas to assign governorates",
    ),
    overture: Path = typer.Option(None, help="Overture extract parquet"),
    osm_dir: Path = typer.Option(None, help="Directory with Geofabrik OSM shapefiles"),
    osm_release: str = typer.Option(None, help="OSM extract date, e.g. 2026-12-09"),
    annu_pro: Path = typer.Option(None, help="Annu-Pro CSV export (annu-pro-companies.csv)"),
) -> None:
    """Load reference places into Postgres (idempotent upsert per source)."""
    from app.modules.places.geo import AdminLookup

    if osm_dir and not _has_osm_pois(osm_dir):
        raise typer.BadParameter(
            f"No gis_osm_pois_free_1.shp or gis_osm_pois_a_free_1.shp in {osm_dir}.",
            param_hint="--osm-dir",
        )
    if divisions:
        admin = AdminLookup.from_overture_divisions(divisions)
    elif admin_areas.with_suffix(".shp").exists():
        admin = AdminLookup.from_shapefile(admin_areas)
    else:
        raise typer.BadParameter(
            f"{admin_areas}.shp not found. Unzip the Geofabrik Tunisia shapefiles "
            "(tunisia-latest-free.shp.zip) into data/osm/ first, or pass --divisions.",
            param_hint="--admin-areas",
        )
    if _load(admin, overture, osm_dir, osm_release, annu_pro) == 0:
        typer.echo("No places loaded: searches will return 0 prospects.", err=True)
        raise typer.Exit(1)


@cli.command("extract-overture-divisions")
def extract_overture_divisions(
    out: Path = typer.Option(Path("data/overture_tn_divisions.parquet")),
    release: str = typer.Option(None, help="Overture release. Default: latest"),
) -> None:
    """Download Tunisia's governorate and delegation boundaries from Overture."""
    from app.modules.places.overture_extract import extract_divisions

    r = extract_divisions(out, release=release)
    typer.echo(f"Extracted {r.rows} boundaries from release {r.release} to {r.path}")


@cli.command("ensure-places")
def ensure_places(
    data_dir: Path = typer.Option(Path("data"), help="Where downloads are cached"),
    osm_dir: Path = typer.Option(
        Path("data/osm"), help="Geofabrik OSM shapefiles, loaded too when present"
    ),
    annu_pro: Path = typer.Option(
        Path("data/annu-pro/annu-pro-companies.csv"),
        help="Annu-Pro CSV export, loaded too when present",
    ),
    force: bool = typer.Option(False, help="Reload even if places are already loaded"),
) -> None:
    """Load the reference places if the table is empty: download Overture places and
    boundaries for Tunisia, then load them (and OSM POIs when the shapefiles are there).
    The Annu-Pro export is loaded as soon as its file is there, even if the rest already is.
    Run at startup by Docker Compose, so a fresh install can search without manual steps."""
    from app.modules.places.geo import AdminLookup
    from app.modules.places.overture_extract import extract, extract_divisions

    annu_pro_file = annu_pro if annu_pro.exists() else None
    loaded = 0 if force else _count_places()
    add_annu_pro = bool(loaded and annu_pro_file and not _count_places("annupro"))
    if loaded and not add_annu_pro:
        typer.echo(f"{loaded} places already loaded; nothing to do (use --force to reload).")
        return
    places_file = data_dir / "overture_tn_places.parquet"
    divisions_file = data_dir / "overture_tn_divisions.parquet"
    if force or not divisions_file.exists():
        typer.echo("Downloading Tunisia boundaries from Overture...")
        typer.echo(str(extract_divisions(divisions_file)))
    if add_annu_pro:
        typer.echo(f"{loaded} places already loaded; adding the Annu-Pro companies.")
        _load(AdminLookup.from_overture_divisions(divisions_file), None, None, None, annu_pro_file)
        return
    if force or not places_file.exists():
        typer.echo("Downloading Tunisia places from Overture (a few minutes)...")
        typer.echo(str(extract(places_file)))
    admin = AdminLookup.from_overture_divisions(divisions_file)
    osm = osm_dir if _has_osm_pois(osm_dir) else None
    if osm is None:
        typer.echo(f"No OSM shapefiles in {osm_dir}; loading Overture only.")
    if annu_pro_file is None:
        typer.echo(f"No Annu-Pro export at {annu_pro}; loading without it.")
    if _load(admin, places_file, osm, None, annu_pro_file) == 0:
        typer.echo("No places loaded: searches will return 0 prospects.", err=True)
        raise typer.Exit(1)


def _has_osm_pois(osm_dir: Path) -> bool:
    return any(
        (osm_dir / f"{layer}.shp").exists()
        for layer in ("gis_osm_pois_free_1", "gis_osm_pois_a_free_1")
    )


def _count_places(source: str | None = None) -> int:
    import psycopg

    url = get_settings().database_admin_url.replace("postgresql+asyncpg", "postgresql")
    with psycopg.connect(url) as conn:
        return conn.execute(
            "SELECT count(*) FROM places WHERE %(s)s::text IS NULL OR source = %(s)s",
            {"s": source},
        ).fetchone()[0]


def _load(
    admin,
    overture: Path | None,
    osm_dir: Path | None,
    osm_release: str | None,
    annu_pro: Path | None = None,
) -> int:
    from app.modules.places.annu_pro import iter_annu_pro
    from app.modules.places.loader import iter_osm, iter_overture, load_rows

    loaded = 0
    if overture:
        s = load_rows("overture", iter_overture(overture), admin)
        typer.echo(s)
        loaded += s.loaded
    if osm_dir:
        s = load_rows("osm", iter_osm(osm_dir, osm_release), admin)
        typer.echo(s)
        loaded += s.loaded
    if annu_pro:
        s = load_rows("annupro", iter_annu_pro(annu_pro), admin)
        typer.echo(s)
        loaded += s.loaded
    return loaded


@cli.command("check-erp")
def check_erp(
    tenant: str = typer.Option(None, help="ERP tenant number. Default: WP_ERP_DEV_TENANT_ID"),
) -> None:
    """Read the client list from the ERP and count what searches can recognise. Changes nothing."""
    import asyncio

    from app.modules.erp.client import ErpError, RestErpClient, customer_keys

    s = get_settings()
    if not tenant and not s.erp_all_tenants:
        tenant = s.erp_dev_tenant_id
    if not s.erp_base_url or not (tenant or s.erp_all_tenants):
        typer.echo(
            "Set WP_ERP_BASE_URL, and WP_ERP_DEV_TENANT_ID or WP_ERP_ALL_TENANTS, first.", err=True
        )
        raise typer.Exit(1)
    try:
        clients = asyncio.run(RestErpClient(s).fetch_clients(tenant))
    except ErpError as e:
        typer.echo(f"ERP: {e}", err=True)
        raise typer.Exit(1) from e
    k = customer_keys(clients)
    whose = f"tenant {tenant}" if tenant else "all tenants"
    typer.echo(
        f"{len(clients)} clients of {whose}: {len(k.names)} names, "
        f"{len(k.phones)} phone numbers, {len(k.domains)} website or email domains."
    )


@cli.command("provision-tenant")
def provision_tenant(erp_tenant_id: str, name: str) -> None:
    """Create a tenant (what the ERP's module.subscribed event will trigger)."""
    import asyncio

    from app.modules.tenancy.service import provision

    tid = asyncio.run(provision(erp_tenant_id, name))
    typer.echo(str(tid))


if __name__ == "__main__":
    cli()

"""Test setup: a dedicated database migrated with Alembic, the API driven in-process via
ASGI, and a small fixture of reference places. Requires a Postgres with the wind_owner /
wind_app roles (see deploy/postgres/init-roles.sh); override with WP_TEST_* env vars."""

import os

os.environ.setdefault("WP_ENV", "test")
os.environ["WP_DATABASE_URL"] = os.environ.get(
    "WP_TEST_DATABASE_URL", "postgresql+asyncpg://wind_app:wind_app@localhost:5432/wind_test"
)
os.environ["WP_DATABASE_ADMIN_URL"] = os.environ.get(
    "WP_TEST_DATABASE_ADMIN_URL",
    "postgresql+asyncpg://wind_owner:wind_owner@localhost:5432/wind_test",
)
os.environ["WP_LLM_PROVIDER"] = "none"
os.environ.setdefault("WP_CRAWLER_JS_RENDER", "false")

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import dispose_engines  # noqa: E402
from app.modules.places.text import normalize_name  # noqa: E402

HERE = os.path.dirname(__file__)


def _admin_sync_url() -> str:
    return get_settings().database_admin_url.replace("+asyncpg", "+psycopg")


PLACES = [
    # source, source_id, name, category, sectors, lat, lon, gov, locality, websites, domain,
    # phones, emails, confidence
    (
        "overture",
        "ov-1",
        "Hotel Marhaba Sousse",
        "hotel",
        ["hotels"],
        35.8400,
        10.6300,
        "TN-51",
        "Sousse",
        ["https://marhaba.example.tn"],
        "marhaba.example.tn",
        ["+21673000001"],
        ["contact@marhaba.example.tn"],
        0.95,
    ),
    (
        "osm",
        "n100",
        "Hôtel Marhaba",
        "hotel",
        ["hotels"],
        35.8401,
        10.6301,
        "TN-51",
        None,
        [],
        None,
        [],
        [],
        None,
    ),
    (
        "overture",
        "ov-2",
        "Residence El Kantaoui",
        "hotel",
        ["hotels"],
        35.8900,
        10.6000,
        "TN-51",
        "Hammam Sousse",
        ["https://kantaoui.example.tn"],
        "kantaoui.example.tn",
        ["+21698000002"],
        [],
        0.8,
    ),
    (
        "overture",
        "ov-3",
        "Monastir Beach Hotel",
        "hotel",
        ["hotels"],
        35.7700,
        10.8300,
        "TN-52",
        "Monastir",
        [],
        None,
        [],
        ["monastir.beach@gmail.com"],
        0.6,
    ),
    (
        "overture",
        "ov-4",
        "Cafe Sousse",
        "cafe",
        ["cafes"],
        35.8300,
        10.6400,
        "TN-51",
        "Sousse",
        [],
        None,
        ["+21673000004"],
        [],
        0.9,
    ),
    (
        "overture",
        "ov-5",
        "Hotel Tunis Centre",
        "hotel",
        ["hotels"],
        36.8000,
        10.1800,
        "TN-11",
        "Tunis",
        [],
        None,
        ["+21671000005"],
        [],
        0.9,
    ),
    (
        "osm",
        "n200",
        "Hotel Without Contact",
        "hotel",
        ["hotels"],
        35.8000,
        10.6000,
        "TN-51",
        None,
        [],
        None,
        [],
        [],
        None,
    ),
]


@pytest.fixture(scope="session", autouse=True)
def database():
    cfg = Config(os.path.join(HERE, "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(HERE, "..", "migrations"))
    eng = create_engine(_admin_sync_url())
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        c.execute(text("GRANT USAGE ON SCHEMA public TO wind_app"))
    command.upgrade(cfg, "heads")
    with eng.begin() as c:
        for p in PLACES:
            c.execute(
                text(
                    "INSERT INTO places (source, source_id, name, name_norm, category, sectors,"
                    " lat, lon, governorate_code, locality, websites, domain, phones, emails,"
                    " source_confidence) VALUES (:s,:sid,:n,:nn,:cat,:sec,:lat,:lon,:g,:loc,"
                    ":web,:dom,:ph,:em,:conf)"
                ),
                dict(
                    s=p[0],
                    sid=p[1],
                    n=p[2],
                    nn=normalize_name(p[2]),
                    cat=p[3],
                    sec=p[4],
                    lat=p[5],
                    lon=p[6],
                    g=p[7],
                    loc=p[8],
                    web=p[9],
                    dom=p[10],
                    ph=p[11],
                    em=p[12],
                    conf=p[13],
                ),
            )
    eng.dispose()
    yield


@pytest_asyncio.fixture(autouse=True)
async def _dispose():
    yield
    await dispose_engines()


@pytest_asyncio.fixture
async def client():
    from app.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


async def login(client, erp_id: str, roles=("manager",)) -> dict:
    r = await client.post(
        "/api/v1/auth/dev-login",
        json={
            "erp_tenant_id": erp_id,
            "tenant_name": erp_id.title(),
            "email": f"u@{erp_id}.tn",
            "roles": list(roles),
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    return {
        "headers": {"Authorization": f"Bearer {body['access_token']}"},
        "tenant_id": body["tenant_id"],
    }

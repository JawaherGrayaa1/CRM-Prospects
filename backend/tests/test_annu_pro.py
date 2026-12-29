"""Annu-Pro directory: CSV export -> places -> found by a search."""

import csv

import psycopg
import pytest
from shapely.geometry import box

from app import cli
from app.core.config import get_settings
from app.modules.places.annu_pro import iter_annu_pro, sectors_of
from app.modules.places.geo import AdminLookup, _Area
from app.modules.places.loader import load_rows
from app.modules.places.sectors import SECTORS
from tests.conftest import login

COLUMNS = (
    "id name name_ar activities sector company_size governorate locality address phone "
    "other_phones fax email other_emails email_to_check website latitude longitude source_url"
).split()
ROWS = [
    {
        "id": "1",
        "name": "Dattes du Sud",
        "activities": "Dattes; Exportateurs",
        "sector": "Agriculture",
        "governorate": "Mednine",
        "phone": "+216 75 600 001",
        "other_phones": "+216 98 600 001; +216 75 600 001",
        "email": "contact@dattes-test.tn",
        "other_emails": "export@dattes-test.tn",
        "website": "https://www.dattes-test.tn",
    },
    {
        "id": "2",
        "name": "Tribunal de Test",
        "activities": "Tribunaux et Juridictions",
        "governorate": "Tunis",
        "phone": "+216 71 600 002",
    },
    {
        "id": "3",
        "name": "Hôtel du Lac Test",
        "activities": "Hotels",
        "sector": "Tourisme",
        "governorate": "Sousse",  # the pin is in Tunis
        "email_to_check": "hotel@planettn",
        "latitude": "36.8",
        "longitude": "10.2",
    },
]


@pytest.fixture
def export(tmp_path):
    p = tmp_path / "annu-pro-companies.csv"
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLUMNS, restval="")
        w.writeheader()
        w.writerows(ROWS)
    return p


@pytest.fixture
def admin():
    g = box(10.0, 36.7, 10.3, 36.9)
    return AdminLookup([_Area("TN-11", "Tunis", g, g.bounds)], [])


@pytest.fixture
def places():
    """Rows loaded from the export, removed again so other tests see only their fixture."""
    url = get_settings().database_admin_url.replace("postgresql+asyncpg", "postgresql")
    with psycopg.connect(url, autocommit=True) as conn:

        def read():
            cur = conn.execute(
                "SELECT source_id, category, sectors, lat, governorate_code, phones, emails, domain"
                " FROM places WHERE source = 'annupro' ORDER BY source_id"
            )
            return {r[0]: r[1:] for r in cur.fetchall()}

        yield read
        conn.execute("DELETE FROM places WHERE source = 'annupro'")


def test_load(export, admin, places):
    stats = load_rows("annupro", iter_annu_pro(export), admin)
    assert (stats.read, stats.loaded, stats.skipped_not_prospect) == (3, 2, 1)
    got = places()
    # No pin: kept, in the governorate the directory states (spelled its own way)
    assert got["1"] == (
        "Dattes",
        ["agriculture_food_industry", "industry_manufacturing"],
        None,
        "TN-82",
        ["+21675600001", "+21698600001"],
        ["contact@dattes-test.tn", "export@dattes-test.tn"],
        "dattes-test.tn",
    )
    # The pin decides, as for map places; the address to check is not used
    assert got["3"] == ("Hotels", ["hotels"], 36.8, "TN-11", [], [], None)
    # A second load changes nothing
    assert load_rows("annupro", iter_annu_pro(export), admin).deleted_stale == 0
    assert places() == got


def test_not_the_export(tmp_path):
    p = tmp_path / "other.csv"
    p.write_text("id,nom\n1,x\n")
    with pytest.raises(ValueError, match="not the Annu-Pro export"):
        list(iter_annu_pro(p))


@pytest.mark.parametrize(
    ("activities", "sector", "expected"),
    [
        (["Location de Voitures"], "", {"automotive"}),
        (["Hôpitaux et Cliniques"], "", {"health_clinics"}),
        (["Commisionnaire en Douane"], "", {"logistics_transport"}),
        (["Habillement de Securite"], "", {"industry_manufacturing"}),
        (["Environnement"], "Banques Assurances et Services", {"professional_services"}),
        (["Articles Divers"], "", set()),
    ],
)
def test_sectors_of(activities, sector, expected):
    found = sectors_of(activities, sector)
    assert set(found) == expected and set(found) <= SECTORS.keys()


def test_added_once_when_places_are_already_loaded(export, admin, places, tmp_path, monkeypatch):
    (tmp_path / "overture_tn_divisions.parquet").touch()
    monkeypatch.setattr(AdminLookup, "from_overture_divisions", lambda path: admin)
    run = lambda: cli.ensure_places(tmp_path, tmp_path / "osm", export, force=False)  # noqa: E731
    run()
    assert places().keys() == {"1", "3"}
    monkeypatch.setattr(cli, "_load", lambda *a: pytest.fail("already loaded"))
    run()


async def test_search_finds_directory_companies(client, export, admin, places):
    load_rows("annupro", iter_annu_pro(export), admin)
    auth = await login(client, "annupro")
    body = {
        "name": "Dattes",
        "sectors": ["agriculture_food_industry"],
        "governorates": ["TN-82"],
        "sources": ["annupro"],
    }
    r = await client.post("/api/v1/icps/preview", json=body, headers=auth["headers"])
    assert r.status_code == 200, r.text
    assert r.json()["candidates_by_source"] == {"annupro": 1}

"""Governorate lookup from Overture division boundaries (no OSM shapefiles needed)."""

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from shapely import wkb
from shapely.geometry import box

from app.modules.places.geo import AdminLookup


def _write(path, rows):
    pq.write_table(
        pa.Table.from_pylist(
            [
                {
                    "id": f"d{i}",
                    "subtype": sub,
                    "region": region,
                    "names": {"primary": name},
                    "geometry": wkb.dumps(geom),
                }
                for i, (sub, region, name, geom) in enumerate(rows)
            ]
        ),
        path,
    )


def test_from_overture_divisions(tmp_path):
    p = tmp_path / "div.parquet"
    _write(
        p,
        [
            ("region", "TN-61", "ولاية صفاقس", box(10.0, 34.0, 11.0, 35.0)),
            ("region", "TN-11", "ولاية تونس", box(10.0, 36.7, 10.3, 36.9)),
            ("county", "TN-61", "معتمدية صفاقس المدينة", box(10.7, 34.7, 10.8, 34.8)),
            ("region", "DZ-01", "Not Tunisia", box(0.0, 0.0, 1.0, 1.0)),
        ],
    )
    admin = AdminLookup.from_overture_divisions(p)
    assert admin.lookup(10.75, 34.75) == ("TN-61", "معتمدية صفاقس المدينة")
    assert admin.lookup(10.2, 36.8) == ("TN-11", None)
    assert admin.lookup(0.5, 0.5) == (None, None)


def test_from_overture_divisions_rejects_no_governorate(tmp_path):
    p = tmp_path / "div.parquet"
    _write(p, [("county", None, "x", box(0, 0, 1, 1))])
    with pytest.raises(ValueError, match="No Tunisian governorate"):
        AdminLookup.from_overture_divisions(p)

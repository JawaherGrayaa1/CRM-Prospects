"""Tunisian administrative reference data and point-in-polygon lookup.

Governorates are identified by their ISO 3166-2:TN code so that ICPs, places and
companies agree regardless of the language a name was written in.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from app.modules.places.text import normalize_text

GOVERNORATES: dict[str, tuple[str, str]] = {
    # code: (French name, Arabic name)
    "TN-11": ("Tunis", "تونس"),
    "TN-12": ("Ariana", "أريانة"),
    "TN-13": ("Ben Arous", "بن عروس"),
    "TN-14": ("Manouba", "منوبة"),
    "TN-21": ("Nabeul", "نابل"),
    "TN-22": ("Zaghouan", "زغوان"),
    "TN-23": ("Bizerte", "بنزرت"),
    "TN-31": ("Béja", "باجة"),
    "TN-32": ("Jendouba", "جندوبة"),
    "TN-33": ("Le Kef", "الكاف"),
    "TN-34": ("Siliana", "سليانة"),
    "TN-41": ("Kairouan", "القيروان"),
    "TN-42": ("Kasserine", "القصرين"),
    "TN-43": ("Sidi Bouzid", "سيدي بوزيد"),
    "TN-51": ("Sousse", "سوسة"),
    "TN-52": ("Monastir", "المنستير"),
    "TN-53": ("Mahdia", "المهدية"),
    "TN-61": ("Sfax", "صفاقس"),
    "TN-71": ("Gafsa", "قفصة"),
    "TN-72": ("Tozeur", "توزر"),
    "TN-73": ("Kébili", "قبلي"),
    "TN-81": ("Gabès", "قابس"),
    "TN-82": ("Médenine", "مدنين"),
    "TN-83": ("Tataouine", "تطاوين"),
}

_AR_TO_CODE = {ar: code for code, (_, ar) in GOVERNORATES.items()}
_FR_TO_CODE = {normalize_text(fr): code for code, (fr, _) in GOVERNORATES.items()}


def governorate_code_from_name(name: str | None) -> str | None:
    """Resolve 'ولاية صفاقس', 'Sfax', 'sfax' or 'TN-61' to 'TN-61'."""
    if not name:
        return None
    n = name.strip()
    if n.upper() in GOVERNORATES:
        return n.upper()
    n = n.removeprefix("ولاية").strip()
    if n in _AR_TO_CODE:
        return _AR_TO_CODE[n]
    return _FR_TO_CODE.get(normalize_text(n))


@dataclass
class _Area:
    code: str
    name: str
    polygon: object  # shapely geometry (prepared)
    bounds: tuple[float, float, float, float]


class AdminLookup:
    """Point -> (governorate code, delegation name), using OSM admin boundaries.

    Built once per load run from the Geofabrik `gis_osm_adminareas_a_free_1` layer
    (admin_level4 = governorate, admin_level5 = delegation).
    """

    def __init__(self, governorates: list[_Area], delegations: list[_Area]):
        self._gov = governorates
        self._del = delegations

    @classmethod
    def from_shapefile(cls, path: Path) -> AdminLookup:
        import shapefile
        from shapely.geometry import shape
        from shapely.prepared import prep

        govs: list[_Area] = []
        dels: list[_Area] = []
        with shapefile.Reader(str(path)) as r:
            for sr in r.iterShapeRecords():
                rec = sr.record.as_dict()
                fclass = rec.get("fclass")
                if fclass not in ("admin_level4", "admin_level5"):
                    continue
                geom = shape(sr.shape.__geo_interface__)
                area = _Area(
                    code="", name=rec.get("name") or "", polygon=prep(geom), bounds=geom.bounds
                )
                if fclass == "admin_level4":
                    code = governorate_code_from_name(area.name)
                    if code:
                        area.code = code
                        govs.append(area)
                else:
                    dels.append(area)
        if not govs:
            raise ValueError(
                f"No Tunisian governorate (admin_level4) found in {path}.shp. Every place "
                "would be skipped as outside Tunisia. Check that this is the Geofabrik "
                "'gis_osm_adminareas_a_free_1' layer of the Tunisia extract."
            )
        return cls(govs, dels)

    @classmethod
    def from_overture_divisions(cls, path: Path) -> AdminLookup:
        """From `overture_extract.extract_divisions` output: `region` areas are
        governorates (keyed by their ISO code), `county` areas are delegations."""
        import pyarrow.parquet as pq
        from shapely import wkb
        from shapely.prepared import prep

        govs: list[_Area] = []
        dels: list[_Area] = []
        for r in pq.read_table(path).to_pylist():
            geom = wkb.loads(r["geometry"])
            name = (r.get("names") or {}).get("primary") or ""
            area = _Area(code="", name=name, polygon=prep(geom), bounds=geom.bounds)
            if r["subtype"] == "region":
                code = (r.get("region") or "").upper()
                if code in GOVERNORATES:
                    area.code = code
                    govs.append(area)
            elif r["subtype"] == "county":
                dels.append(area)
        if not govs:
            raise ValueError(f"No Tunisian governorate found in {path}.")
        return cls(govs, dels)

    @staticmethod
    def _find(areas: list[_Area], lon: float, lat: float) -> _Area | None:
        from shapely.geometry import Point

        pt = None
        for a in areas:
            x0, y0, x1, y1 = a.bounds
            if x0 <= lon <= x1 and y0 <= lat <= y1:
                pt = pt or Point(lon, lat)
                if a.polygon.contains(pt):
                    return a
        return None

    def lookup(self, lon: float, lat: float) -> tuple[str | None, str | None]:
        g = self._find(self._gov, lon, lat)
        if g is None:
            return None, None
        d = self._find(self._del, lon, lat)
        return g.code, (d.name if d else None)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))

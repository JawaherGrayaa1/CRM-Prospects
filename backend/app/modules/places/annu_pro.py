"""Annu-Pro (annu-pro.tn), the Tunisian business directory, from its CSV export.

The directory describes a company by its activities (about 390 labels, in French, with
spelling variants). They are mapped onto our sectors here, by the words they contain.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from pathlib import Path

from app.modules.places.geo import governorate_code_from_name
from app.modules.places.loader import PlaceRow
from app.modules.places.text import normalize_text

SOURCE = "annupro"
REQUIRED_COLUMNS = {"id", "name", "activities", "sector", "governorate", "phone", "email"}

# Spellings used by the directory that our governorate list does not know.
_GOVERNORATE_ALIASES = {"mednine": "TN-82"}

# Public bodies: never prospects, like town halls and courts in the map sources.
_PUBLIC = re.compile(
    r"^(municipalites|tribunaux|organismes publics|commissariats? regiona|"
    r"enseignement superieur public|universites|offices agricoles)"
)

# Sector -> words an activity contains, on accent-free lower-case text. Each one matches
# from the start of a word, so "assurance" also covers "assurances".
_ACTIVITY_WORDS: dict[str, tuple[str, ...]] = {
    "restaurants": ("restaurant",),
    "hotels": ("hotels", "station balneaire"),
    "travel": ("agences de voyages", "promotion touristique", "station balneaire"),
    "health_clinics": ("hopitaux", "assistance medicale"),
    "labs_imaging": ("laboratoire",),
    "beauty_wellness": ("parfums et cosmetiques", "thermalisme"),
    "education": ("enseignement", "formation conseils"),
    "fashion_retail": ("commerce pret a porter",),
    "retail_general": (
        "librairie",
        "articles de cadeaux",
        "colis cadeaux",
        "commerce divers",
        "equipement de bureaux",
        "fournitures de bureaux",
        "articles scolaires",
        "articles de sport",
        "optique",
        "horlogerie",
        "commerce (de|du) papier",
    ),
    "food_retail": ("alimentation generale", "commerce fruits", "commerce de viande", "patisserie"),
    "electronics_it_retail": (
        "informatique ordinateurs",
        "commerce electro menager",
        "materiel electronique",
        "materiel de telecommunications",
        "appareils radio",
    ),
    "home_construction": (
        "batiment",
        "construction metallique",
        "commerce materiaux de construction",
        "commerce de bois",
        "menuiserie",
        "etancheite",
        "climatisation",
        "travaux electriques",
        "installation electrique",
        "quincailleri",
        "marbrerie",
        "carrelage",
        "ceramique",
        "piscines",
        "ascenseurs",
        "salles de bain",
        "isolation",
        "ciment",
        "briques",
        "agglomeres",
        "cloisons",
        "amenagement de",
        "ferronnerie",
        "verre plat",
        "meubles",
        "mobilier",
        "cheminees",
        "store et rideaux",
        "forage sondage",
        "geotechnique",
    ),
    "real_estate": ("promotion immobiliere", "agences immobilieres"),
    "automotive": (
        "location de voitures",
        "commerce pieces de rechange",
        "reparation mecanique",
        "representations vehicules",
        "pneumatiques",
        "agences automobiles",
        "equipement de garage",
        "accessoires pour automobiles",
        "montage vehicules",
    ),
    "professional_services": (
        "experts comptables",
        "commissaires? aux? comptes?",
        "audit",
        "conseils",
        "bureaux d etudes",
        "etudes topographie",
        "agences? de publicite",
        "agences? de communication",
        "agences de presse",
        "imprimerie",
        "impression",
        "serigraphie",
        "edition",
        "cinema audio",
        "controle et assistance technique",
        "expertises",
        "recouvrement",
        "services? interim",
        "telemarketing",
        "gardiennage",
        "^securite",
        "assainissement et nettoyage",
        "hygiene",
        "creation et domiciliation",
        "espaces de coworking",
        "services divers",
        "archivage",
        "ateliers d art graphique",
        "enseignes",
    ),
    "finance_insurance": (
        "banques",
        "assurances",
        "intermediaires? en",
        "intermediare en",
        "ets financiers",
        "societes de leasing",
        "references sicav",
        "stes de factoring",
        "mutuelle",
    ),
    "it_tech": (
        "informatique",
        "reseaux informatiques",
        "services web",
        "services internet",
        "fournisseurs de service web",
        "installations integration et services telecoms",
        "installations radiotelephone",
        "etudes et homologation telecoms",
        "localisation par gps",
        "traceur gps",
        "gestion de flotte",
        "tracabilite",
        "automation",
        "supervision",
        "fibre optique",
    ),
    "logistics_transport": (
        "transports?",
        "transitaires",
        "comm?iss?ionnaires? (en douane|de transport)",
        "agences maritimes",
        "logistique",
        "demenagement",
        "entrepots",
        "representation et services aeriens",
        "ravitaillement de navires",
    ),
    "agriculture_food_industry": (
        "equipement agricole",
        "materiel agricole",
        "entreprises? agricoles?",
        "developpement agricole",
        "mutuelle agricole",
        "produits phytosanitaires",
        "conditionnement fruits",
        "industries alimentaires",
        "industrie laitiere",
        "dattes",
        "huilerie",
        "huiles et essences",
        "corps gras",
        "aviculture",
        "aquaculture",
        "elevage",
        "peche",
        "confiserie",
        "chocolaterie",
        "biscuiterie",
        "patisserie",
        "alimentation pour betail",
        "meunerie",
        "pates alimentaires",
        "conserves",
        "boissons",
        "eaux minerales",
        "torrefaction",
        "sucrerie",
        "levure",
        "glace",
        "epices",
        "additifs alimentaires",
        "produits de (la )?mer",
        "congelation",
        "pomme de terre",
        "agro alimentaire",
    ),
    "events": ("organisation de congres", "foires et salons"),
    "industry_manufacturing": (
        "transformation",
        "equipement industriel",
        "equipement medical",
        "equipement hotelier",
        "equipement petrolier",
        "equipement forage",
        "equipement frigorifique",
        "equipement agro",
        "equipement aeronautique",
        "importateurs",
        "exportateurs",
        "negoce international",
        "representation commerciale",
        "commerce en gros",
        "grossistes",
        "fabrication",
        "fabr",
        "construction metallique",
        "construction navale",
        "pieces mecaniques",
        "pieces detachees",
        "produits chimiques",
        "produits de pharmacie",
        "insecticides",
        "peintures vernis",
        "engrais",
        "colle",
        "matieres premieres",
        "plasturgie",
        "pvc",
        "caoutchouc",
        "emballage",
        "caisses en plastiques?",
        "futs en",
        "tuyaux",
        "confections?",
        "chemiserie",
        "habillement",
        "vetements",
        "sous vetements",
        "tricotage",
        "filature",
        "fils et",
        "tissus",
        "articles en jean",
        "articles? de menage",
        "broderie",
        "bas collants",
        "corseterie",
        "linge de maison",
        "tapis",
        "mercerie",
        "maroquinerie",
        "chaussures",
        "tannerie",
        "fonderie",
        "metaux",
        "premiere transformation",
        "boulonnerie",
        "outillage",
        "extraction",
        "machine",
        "materiel (electrique|de travaux|du travaux|d alarme|d eclairage|frigorifique)",
        "transformateurs",
        "accumulateurs",
        "appareils de precision",
        "maintenance industrielle",
        "traitement des",
        "recherche et exploitation petroliere",
        "energie",
        "gaz",
        "explosif",
        "distribution petroliere",
        "froid industriel",
        "levage",
        "rayonnages",
        "verre creux",
        "mousse",
        "jouets",
        "artisanat",
        "tabac",
    ),
}
_ACTIVITY_RULES = {
    key: re.compile(r"\b(?:" + "|".join(words) + ")") for key, words in _ACTIVITY_WORDS.items()
}

# When no activity is recognised, the directory's own sector (13 of them) gives a hint.
_FALLBACK = {
    "agriculture": "agriculture_food_industry",
    "produits alimentaires": "agriculture_food_industry",
    "energie": "industry_manufacturing",
    "transport": "logistics_transport",
    "chimie": "industry_manufacturing",
    "industries": "industry_manufacturing",
    "textile": "industry_manufacturing",
    "materiaux de construction": "home_construction",
    "banques assurances et services": "professional_services",
}


def is_public_body(activity: str | None) -> bool:
    return bool(_PUBLIC.match(normalize_text(activity)))


def sectors_of(activities: list[str], directory_sector: str | None = None) -> list[str]:
    texts = [normalize_text(a) for a in activities]
    found = [k for k, rule in _ACTIVITY_RULES.items() if any(rule.search(t) for t in texts)]
    if not found:
        sector = normalize_text(directory_sector)
        found = [key for prefix, key in _FALLBACK.items() if sector.startswith(prefix)]
    return found


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(";") if v.strip()]


def _number(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


def iter_annu_pro(path: Path) -> Iterator[PlaceRow]:
    """Rows of the CSV export. Broken emails sit in its `email_to_check` column, which is
    deliberately not read."""
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if missing := REQUIRED_COLUMNS - set(reader.fieldnames or ()):
            raise ValueError(
                f"{path.name} is not the Annu-Pro export: no column {', '.join(sorted(missing))}."
            )
        for r in reader:
            activities = _split(r["activities"])
            # A company with any private activity is a prospect, so that one comes first.
            category = next((a for a in activities if not is_public_body(a)), None)
            lat, lon = _number(r.get("latitude")), _number(r.get("longitude"))
            located = lat is not None and lon is not None
            gov = governorate_code_from_name(r["governorate"]) or _GOVERNORATE_ALIASES.get(
                normalize_text(r["governorate"])
            )
            yield PlaceRow(
                source=SOURCE,
                source_id=r["id"],
                name=r["name"],
                lat=lat if located else None,
                lon=lon if located else None,
                category=category or (activities[0] if activities else None),
                category_path=activities,
                sectors=sectors_of(activities, r["sector"]),
                governorate_code=gov,
                locality=r.get("locality") or None,
                address=r.get("address") or None,
                websites=_split(r.get("website")),
                phones=[r["phone"], *_split(r.get("other_phones"))],
                emails=[r["email"], *_split(r.get("other_emails"))],
            )

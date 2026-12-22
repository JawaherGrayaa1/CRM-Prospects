from app.modules.sourcing.base import SourceConnector
from app.modules.sourcing.places_connector import PlacesTableConnector

# Default reliability of each source's values (used for contact confidence, EF-SRC-12).
_CONNECTORS: dict[str, SourceConnector] = {
    "overture": PlacesTableConnector("overture", reliability=0.65),
    "osm": PlacesTableConnector("osm", reliability=0.55),
}

# Searched on the Internet at run time (modules/websearch), so not a table connector:
# it needs no transaction and its volume cannot be counted in advance.
WEB_SOURCE = "web"

# Values read on the company's own website.
WEBSITE_RELIABILITY = 0.75


def get_connector(key: str) -> SourceConnector:
    try:
        return _CONNECTORS[key]
    except KeyError as e:
        raise ValueError(f"Unknown source: {key}") from e


def available_sources() -> list[str]:
    return [*_CONNECTORS, WEB_SOURCE]


def register(connector: SourceConnector) -> None:
    _CONNECTORS[connector.key] = connector

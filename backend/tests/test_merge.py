from app.modules.leads.pipeline import contact_confidence
from app.modules.sourcing.base import CandidateRecord
from app.modules.sourcing.merge import merge_records


def rec(source, sid, name, lat=35.84, lon=10.63, **kw):
    return CandidateRecord(
        source=source, source_id=sid, name=name, name_norm=name.lower(), lat=lat, lon=lon, **kw
    )


def test_merges_same_name_nearby_across_sources():
    out = merge_records(
        [
            rec("overture", "1", "hotel marhaba sousse"),
            rec("osm", "n1", "hotel marhaba", lat=35.8401, lon=10.6301),
        ]
    )
    assert len(out) == 1
    assert out[0].sources == {"overture", "osm"}
    assert out[0].name == "hotel marhaba sousse"  # overture preferred


def test_does_not_merge_same_name_far_apart():
    out = merge_records(
        [
            rec("overture", "1", "pharmacie centrale"),
            rec("overture", "2", "pharmacie centrale", lat=36.80, lon=10.18),
        ]
    )
    assert len(out) == 2


def test_merges_on_shared_domain_or_phone():
    out = merge_records(
        [
            rec("overture", "1", "acme sfax", lat=34.7, lon=10.7, domain="acme.tn"),
            rec("overture", "2", "acme tunis", lat=36.8, lon=10.1, domain="acme.tn"),
            rec("overture", "3", "beta", lat=33.0, lon=10.0, phones=["+21671000000"]),
            rec("osm", "4", "beta shop", lat=35.0, lon=10.0, phones=["+21671000000"]),
        ]
    )
    assert len(out) == 2


def test_contacts_keep_every_source():
    out = merge_records(
        [
            rec("overture", "1", "x", phones=["+21673000001"]),
            rec("osm", "2", "x", phones=["+21673000001"]),
        ]
    )
    (c,) = [c for c in out[0].contacts if c.kind == "phone"]
    assert {s["source"] for s in c.sources} == {"overture", "osm"}


def test_confidence_grows_with_corroboration():
    one = contact_confidence("phone", "fixed", [{"source": "overture"}])
    two = contact_confidence("phone", "fixed", [{"source": "overture"}, {"source": "website"}])
    personal = contact_confidence("email", "personal", [{"source": "overture"}])
    assert two > one > personal
    assert two <= 95


def test_different_websites_block_phone_and_name_merges():
    out = merge_records(
        [
            rec("overture", "1", "clinique medina", domain="medina.tn", phones=["+21674000000"]),
            rec(
                "overture",
                "2",
                "clinique medina sfax",
                domain="essalama.tn",
                phones=["+21674000000"],
            ),
        ]
    )
    assert len(out) == 2

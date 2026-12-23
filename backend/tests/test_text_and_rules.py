from app.modules.places.geo import governorate_code_from_name
from app.modules.places.text import (
    classify_email,
    domain_of,
    normalize_email,
    normalize_name,
    normalize_phone,
)
from app.modules.scoring import rules
from app.modules.scoring.ai import combine


def test_phone_normalisation_tunisia():
    assert normalize_phone("73 226 139") == ("+21673226139", "fixed")
    assert normalize_phone("+216 98 123 456")[1] == "mobile"
    assert normalize_phone("00216 22 123 456")[0] == "+21622123456"
    assert normalize_phone("12") is None
    assert normalize_phone("not a phone") is None


def test_email_rules():
    assert normalize_email("MAILTO:Contact@Acme.TN?subject=x") == "contact@acme.tn"
    assert normalize_email("logo@2x.png") is None
    assert normalize_email("john@example.com") is None
    assert classify_email("contact@acme.tn") == "generic"
    assert classify_email("sami.benali@acme.tn") == "nominative"
    assert classify_email("acme.sfax@gmail.com") == "personal"


def test_domains_skip_social_and_hosting():
    assert domain_of("https://www.Acme.tn/contact") == "acme.tn"
    assert domain_of("facebook.com/acme") is None
    assert domain_of("https://acme.business.site") is None
    assert domain_of("") is None
    for mail in ("http://gmail.com/", "www.yahoo.fr", "https://us-mg5.mail.yahoo.com/neo"):
        assert domain_of(mail) is None
    assert domain_of("doremail.com") == "doremail.com"


def test_name_normalisation_drops_legal_forms():
    assert normalize_name("Sté ACME SARL") == "acme"
    assert normalize_name("Société Générale de Tunisie") == "generale"


def test_governorate_lookup_any_language():
    assert governorate_code_from_name("ولاية صفاقس") == "TN-61"
    assert governorate_code_from_name("Béja") == "TN-31"
    assert governorate_code_from_name("beja") == "TN-31"
    assert governorate_code_from_name("tn-51") == "TN-51"
    assert governorate_code_from_name("Paris") is None


def _company(**kw):
    base = dict(
        name_norm="hotel marhaba",
        category="hotel",
        sectors=frozenset({"hotels"}),
        governorate_code="TN-51",
        locality_text="sousse",
        email_labels=("generic",),
        phone_labels=("fixed",),
        has_website=True,
        has_social=False,
        sources=frozenset({"overture"}),
        best_source_confidence=0.9,
    )
    base.update(kw)
    return rules.CompanyFeatures(**base)


def test_rules_reward_fit_location_and_contacts():
    icp = rules.IcpCriteria(sectors=frozenset({"hotels"}), governorates=frozenset({"TN-51"}))
    good = rules.score(icp, _company())
    wrong_place = rules.score(icp, _company(governorate_code="TN-11"))
    no_contact = rules.score(icp, _company(email_labels=(), phone_labels=(), has_website=False))
    wrong_sector = rules.score(icp, _company(sectors=frozenset({"cafes"}), category="cafe"))
    assert good.score > no_contact.score
    assert good.score > wrong_place.score
    assert good.score > wrong_sector.score
    assert 0 <= wrong_sector.score <= 100
    assert "sector match: hotels" in good.reasons


def test_rules_custom_weights_are_normalised():
    icp = rules.IcpCriteria(
        sectors=frozenset({"hotels"}),
        weights=rules.normalize_weights(
            {"contactability": 0, "fit": 100, "location": 0, "data_quality": 0}
        ),
    )
    s = rules.score(icp, _company(email_labels=(), phone_labels=(), has_website=False))
    assert s.score == 100  # only fit counts
    assert abs(sum(rules.normalize_weights({"fit": 1}).values()) - 100) < 1e-6


def test_combine():
    assert combine(80, None) == 80
    assert combine(80, 30) == 60

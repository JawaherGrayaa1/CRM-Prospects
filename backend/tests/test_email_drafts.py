"""Email drafting: validated leads -> drafts -> guardrails -> review, through the public API
and the real worker, with the LLM and websites faked."""

import json
import uuid

import httpx
import pytest
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.db import tenant_session
from app.modules.drafting import guardrails, service
from app.modules.drafting.profile import SenderProfile
from app.modules.drafting.writer import write_with_ai
from app.modules.leads.pipeline import Deps, build_lead_list
from app.modules.scoring.llm import LLMError, LLMResult, OllamaProvider, OpenAIProvider
from app.worker import Worker
from tests.conftest import login
from tests.test_lead_list_e2e import FakeLLM, FakeReader, _make_list

PROFILE = {
    "company_name": "Wind Consulting",
    "offer": "Un logiciel de réservation pour les hôtels",
    "value_proposition": "Les réservations directes sont gérées dans votre outil.",
    "signature": "Amine Ben Salah\nWind Consulting",
    "postal_address": "12 rue de Marseille, Tunis",
    "forbidden_words": ["garanti"],
}
GOOD_BODY = (
    "Bonjour,\n\nVotre hôtel accueille des clients dans la région et nous proposons un logiciel "
    "de réservation pour les hôtels.\n\nSeriez-vous disponible pour un échange ?"
)


class DraftLLM:
    """Answers with the given emails in turn (the last one repeats)."""

    name = "fake"

    def __init__(self, *bodies):
        self.bodies = list(bodies) or [GOOD_BODY]
        self.prompts: list[tuple[str, str]] = []

    async def complete_json(self, system, user, schema, schema_name):
        self.prompts.append((system, user))
        body = self.bodies.pop(0) if len(self.bodies) > 1 else self.bodies[0]
        if isinstance(body, Exception):
            raise body
        data = {"subject": "Vos réservations", "body": body, "facts_used": ["hotel"]}
        return LLMResult(data, "fake-1", 100, 50)


async def _run_jobs():
    while await Worker("w").run_once():
        pass


async def _drain_with(monkeypatch, llm):
    monkeypatch.setattr(service, "Deps", lambda: Deps(llm=llm, reader_factory=FakeReader))
    await _run_jobs()


async def _validated_list(client, name, *, profile=PROFILE):
    """A finished list of 4 hotels, 3 with an email, all validated."""
    auth = await login(client, name)
    if profile:
        r = await client.put("/api/v1/settings/messaging", json=profile, headers=auth["headers"])
        assert r.status_code == 200 and r.json()["missing_fields"] == []
    ll = await _make_list(client, auth)
    await build_lead_list(
        uuid.UUID(auth["tenant_id"]),
        uuid.UUID(ll["id"]),
        deps=Deps(llm=FakeLLM(), reader_factory=FakeReader),
    )
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        await s.execute(text("UPDATE jobs SET status = 'succeeded'"))
    await client.post(
        f"/api/v1/lead-lists/{ll['id']}/leads/bulk-status",
        json={"status": "validated", "min_score": 0},
        headers=auth["headers"],
    )
    return auth, ll["id"]


async def _start(client, auth, list_id, **body):
    return await client.post(
        f"/api/v1/lead-lists/{list_id}/drafts", json=body, headers=auth["headers"]
    )


async def _drafts(client, auth, list_id):
    r = await client.get(f"/api/v1/lead-lists/{list_id}/drafts", headers=auth["headers"])
    assert r.status_code == 200, r.text
    return r.json()


async def _review(client, auth, draft, decision="approved"):
    return await client.post(
        f"/api/v1/drafts/{draft['id']}/review",
        json={"decision": decision, "version": draft["version"]},
        headers=auth["headers"],
    )


async def test_draft_edit_approve_flow(client, monkeypatch):
    auth, list_id = await _validated_list(client, "drafts-flow")
    r = await _start(client, auth, list_id)
    assert r.status_code == 202, r.text
    assert (r.json()["queued"], r.json()["without_email"]) == (3, 1)
    assert (await _drafts(client, auth, list_id))["counts"] == {"pending": 3}

    FakeReader.calls = []
    llm = DraftLLM()
    await _drain_with(monkeypatch, llm)
    page = await _drafts(client, auth, list_id)
    assert page["counts"] == {"draft": 3} and page["total"] == 3
    # Marhaba had an email, so the search never read its site; drafting does, once.
    assert FakeReader.calls == ["https://marhaba.example.tn"]
    for _, user in llm.prompts:  # EF-55: no address ever reaches the model
        assert "@" not in user and "+216" not in user

    d = next(x for x in page["items"] if "Marhaba" in x["company_name"])
    assert d["origin"] == "ai" and d["issues"] == [] and d["selection_reasons"]
    assert d["footer"]["postal_address"] == PROFILE["postal_address"]
    assert "Overture Maps" in d["footer"]["source_notice"]
    beach = next(x for x in page["items"] if "Beach" in x["company_name"])
    assert [i["code"] for i in beach["issues"]] == ["personal_mailbox"]  # gmail: a warning

    # calling again queues nothing
    again = (await _start(client, auth, list_id)).json()
    assert again["queued"] == 0 and again["already_drafted"] == 3

    # approve, then edit: it goes back to review
    ok = await _review(client, auth, d)
    assert ok.json()["status"] == "approved" and ok.json()["reviewed_by"]
    url = f"/api/v1/drafts/{d['id']}"
    r = await client.patch(
        url,
        json={"version": d["version"], "body": GOOD_BODY + " Résultat garanti !"},
        headers=auth["headers"],
    )
    edited = r.json()
    assert edited["status"] == "draft" and edited["reviewed_by"] is None and edited["edited_by"]
    assert [i["code"] for i in edited["issues"]] == ["forbidden_word"]
    assert (await _review(client, auth, d)).status_code == 409  # stale screen
    blocked = await _review(client, auth, edited)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "guardrails"

    r = await client.patch(
        url,
        json={"version": edited["version"], "to_email": "someone@else.tn"},
        headers=auth["headers"],
    )
    assert r.status_code == 422
    assert (await _review(client, auth, edited, "rejected")).json()["status"] == "rejected"

    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        q = "SELECT count(*), sum(credits) FROM usage_events WHERE action = 'ai_draft'"
        assert tuple((await s.execute(text(q))).one()) == (3, 3)


async def test_template_without_llm_and_languages(client):
    auth, list_id = await _validated_list(client, "drafts-template")
    await _start(client, auth, list_id, language="ar")
    await _run_jobs()  # real worker, WP_LLM_PROVIDER=none
    page = await _drafts(client, auth, list_id)
    assert page["counts"] == {"draft": 3}
    assert all(d["origin"] == "template" and d["model"] is None for d in page["items"])
    assert all(d["body"].startswith("تحية") for d in page["items"])
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        q = "SELECT count(*) FROM usage_events WHERE action = 'ai_draft'"
        assert (await s.execute(text(q))).scalar_one() == 0  # no AI, no credit


async def test_regenerate_supersedes_and_failure_is_reported(client, monkeypatch):
    auth, list_id = await _validated_list(client, "drafts-regen")
    await _start(client, auth, list_id)
    await _drain_with(monkeypatch, DraftLLM())
    d = (await _drafts(client, auth, list_id))["items"][0]
    url = f"/api/v1/drafts/{d['id']}/regenerate"
    r = await client.post(url, json={"instructions": "Parle du SPA"}, headers=auth["headers"])
    assert r.status_code == 202 and r.json()["status"] == "pending"
    r = await client.post(
        url, json={"instructions": "Plus court", "language": "en"}, headers=auth["headers"]
    )
    llm = DraftLLM()
    await _drain_with(monkeypatch, llm)
    assert llm.prompts and all("Plus court" in user for _, user in llm.prompts)
    assert "entirely in English" in llm.prompts[0][0]

    await client.post(url, json={}, headers=auth["headers"])
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        await s.execute(text("UPDATE jobs SET max_attempts = 1 WHERE status = 'queued'"))
    await _drain_with(monkeypatch, DraftLLM(LLMError("OpenAI HTTP 401")))
    got = (await client.get(f"/api/v1/drafts/{d['id']}", headers=auth["headers"])).json()
    assert got["status"] == "failed" and "401" in got["error"]
    assert (await _review(client, auth, got)).status_code == 409


async def test_only_validated_leads_and_one_draft_per_company(client, monkeypatch):
    auth, list_id = await _validated_list(client, "drafts-rules")
    await _start(client, auth, list_id)
    d = (await _drafts(client, auth, list_id))["items"][0]
    await client.patch(
        f"/api/v1/leads/{d['lead_id']}", json={"status": "rejected"}, headers=auth["headers"]
    )
    await _drain_with(monkeypatch, DraftLLM())
    got = (await client.get(f"/api/v1/drafts/{d['id']}", headers=auth["headers"])).json()
    assert got["status"] == "failed" and got["error"] == "lead_not_validated"

    # the same companies found by a second search are not written to twice
    _, other = await _validated_list(client, "drafts-rules")
    r = (await _start(client, auth, other)).json()
    assert r["queued"] == 0 and r["drafted_in_other_list"] == 3


async def test_profile_required_and_permissions(client):
    auth, list_id = await _validated_list(client, "drafts-perm", profile=None)
    r = await _start(client, auth, list_id)
    assert r.status_code == 409 and "offer" in r.json()["detail"]["missing"]

    sdr = await login(client, "drafts-perm", roles=("sdr",))
    r = await client.put("/api/v1/settings/messaging", json=PROFILE, headers=sdr["headers"])
    assert r.status_code == 403
    await client.put("/api/v1/settings/messaging", json=PROFILE, headers=auth["headers"])
    viewer = await login(client, "drafts-perm", roles=("viewer",))
    assert (await _start(client, viewer, list_id)).status_code == 403
    assert (await _start(client, sdr, list_id)).status_code == 202

    d = (await _drafts(client, auth, list_id))["items"][0]
    other = await login(client, "drafts-other")
    h = other["headers"]
    assert (await client.get(f"/api/v1/drafts/{d['id']}", headers=h)).status_code == 404
    assert (await _review(client, other, d)).status_code == 404
    assert (await client.get("/api/v1/settings/messaging", headers=h)).json()["offer"] == ""
    async with tenant_session(uuid.UUID(other["tenant_id"])) as s:
        assert (await s.execute(text("SELECT count(*) FROM email_drafts"))).scalar_one() == 0
    async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
        await s.execute(text("UPDATE jobs SET status = 'cancelled' WHERE status = 'queued'"))


# ---------------------------------------------------------------------- guardrails
COMPANY = {"name": "Hotel Marhaba", "website": "marhaba.tn", "website_text": "120 chambres"}


def _codes(body, subject="Vos réservations", language="fr", instructions=""):
    issues = guardrails.check(
        subject,
        body,
        language=language,
        profile=SenderProfile(**PROFILE),
        company=COMPANY,
        instructions=instructions,
    )
    return {i.code: i.severity for i in issues}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (GOOD_BODY, {}),
        (GOOD_BODY + " Vos 120 chambres.", {}),
        (GOOD_BODY + " +35 % de ventes.", {"unverified_number": "warn"}),
        (GOOD_BODY + " Voir https://evil.example/x", {"unverified_link": "warn"}),
        (GOOD_BODY + " Sur votre site marhaba.tn.", {}),
        (GOOD_BODY + " Cordialement, [Votre nom]", {"placeholder": "block"}),
        (GOOD_BODY + " Bonjour {{prenom}}", {"placeholder": "block"}),
        (GOOD_BODY + " C'est GARANTI.", {"forbidden_word": "block"}),
        ("mot " * 151, {"body_too_long": "block"}),
        (" ", {"empty_body": "block"}),
        (
            "Hello, we offer a booking tool for your hotel and you can try it in the summer.",
            {"wrong_language": "warn"},
        ),
    ],
)
def test_guardrails(body, expected):
    assert _codes(body) == expected


def test_guardrails_accept_figures_from_instructions_and_arabic_digits():
    assert _codes(GOOD_BODY + " Remise de 20 %.", instructions="Propose 20 %") == {}
    ar = "نقدم لكم برنامج حجز لفندقكم الذي يضم ١٢٠ غرفة"
    assert _codes(ar, subject="حجوزات", language="ar") == {}


async def test_ai_gets_one_correction_round():
    llm = DraftLLM(GOOD_BODY + " +35 % garanti", GOOD_BODY)
    out = await write_with_ai(llm, SenderProfile(**PROFILE), COMPANY, "fr")
    assert out.calls == 2 and out.body == GOOD_BODY and out.input_tokens == 200
    assert "forbidden_word garanti" in llm.prompts[1][1]


@pytest.mark.parametrize("kind", ["openai", "ollama"])
async def test_drafts_through_both_real_adapters(kind):
    """The request each provider receives, and its reply format, end to end."""
    seen = {}
    email = json.dumps({"subject": "Vos réservations", "body": GOOD_BODY, "facts_used": []})

    def handle(request: httpx.Request) -> httpx.Response:
        seen["path"], seen["body"] = request.url.path, json.loads(request.content)
        if kind == "openai":
            return httpx.Response(200, json={"choices": [{"message": {"content": email}}]})
        return httpx.Response(200, json={"message": {"content": email}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://llm/v1")
    s = Settings(openai_api_key="k")
    provider = (OpenAIProvider if kind == "openai" else OllamaProvider)(s, client)
    out = await write_with_ai(provider, SenderProfile(**PROFILE), COMPANY, "fr")
    assert out.body == GOOD_BODY and out.origin == "ai"
    if kind == "openai":
        assert seen["path"].endswith("/chat/completions")
        schema = seen["body"]["response_format"]["json_schema"]
        assert "temperature" not in seen["body"] and seen["body"]["reasoning_effort"] == "low"
        assert schema["strict"] and schema["schema"]["additionalProperties"] is False
    else:
        assert seen["path"].endswith("/api/chat")
        assert seen["body"]["format"]["required"] == ["subject", "body", "facts_used"]
    assert get_settings().draft_llm_timeout_s > get_settings().llm_timeout_s


async def test_drafts_are_committed_before_the_response_is_sent(client):
    """The page reloads the drafts as soon as the request is answered: they must be there."""
    auth, list_id = await _validated_list(client, "drafts-commit")
    app = client._transport.app
    seen = []

    async def spy(scope, receive, send):
        async def spy_send(message):
            if message["type"] == "http.response.start":
                async with tenant_session(uuid.UUID(auth["tenant_id"])) as s:
                    seen.append(
                        (await s.execute(text("SELECT count(*) FROM email_drafts"))).scalar()
                    )
            await send(message)

        await app(scope, receive, spy_send)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=spy), base_url="http://t"
    ) as spied:
        r = await _start(spied, auth, list_id)
    assert r.json()["queued"] == 3
    assert seen == [3]
    await _run_jobs()  # leave no queued job for the other tests

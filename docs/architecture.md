# Architecture and design decisions

This module is the first slice of the WIND ERP automated prospecting product (spec
"Cahier des charges v1.3"): **find prospects for an ICP, enrich them, score and rank
them, save them as a reviewable lead list, and draft a first email for each validated
lead.** Sending exists but only reaches a test address by default (D12).

## Shape of the system

```
                 ┌──────────────┐   REST /api/v1    ┌───────────────────────────────┐
 Angular UI ───► │  nginx (web) │ ────────────────► │ API (FastAPI, stateless, N×)  │
                 └──────────────┘                   │  auth · ICPs · lists · review │
                                                    └──────────────┬────────────────┘
                                                                   │ same transaction:
                                                                   │ lead_list + job row
                                                                   ▼
 Overture (S3) ─► extract ─► load ─►  ┌──────────────────────────────────────────────┐
 OSM shapefiles ───────────► load ─►  │ PostgreSQL 16                                │
                                      │  places (global reference, read-only)        │
                                      │  tenant tables under row-level security      │
                                      │  jobs (queue) · usage_events · domain_events │
                                      └──────────────┬───────────────────────────────┘
                                                     │ claim_job() FOR UPDATE SKIP LOCKED
                                                     ▼
                                      ┌──────────────────────────────────────────────┐
                                      │ Worker (N×): search → merge → enrich →       │
                                      │ score (rules + LLM) → rank → publish         │
                                      └───────┬──────────────────────┬───────────────┘
                                              ▼                      ▼
                                   company websites        LLM (OpenAI / Ollama)
                                   (robots.txt obeyed)     behind a provider interface
```

One codebase, one image, two process types (API and worker), deployed as a **modular
monolith**: modules (`places`, `sourcing`, `enrichment`, `scoring`, `leads`, `jobs`,
`erp`) have clear boundaries and can be split into services later without rewriting.

## Code map (`backend/app`)

| Module | Responsibility |
|---|---|
| `core/` | settings (12-factor, `WP_*` env), DB engines and tenant-scoped sessions, JWT auth, structured logs |
| `modules/places/` | Overture extract from S3, Overture/OSM loaders, governorate lookup, sector catalogue, normalisation (phones E.164, emails, domains, names) |
| `modules/sourcing/` | `SourceConnector` contract, connectors over the `places` table, cross-source merge/dedupe |
| `modules/enrichment/` | polite website reader (contact pages → emails, phones, summary) |
| `modules/websearch/` | live web search: queries from the ICP, search engine adapters, which sites are real targets |
| `modules/scoring/` | explainable rules score, LLM provider layer, AI fit score |
| `modules/leads/pipeline.py` | the lead-list job: search → resolve → enrich → score → publish |
| `modules/drafting/` | sender profile, email writer (LLM or template), guardrails, the draft job |
| `modules/sending/` | logo, HTML email, SMTP, limits, exclusion list, the send job |
| `modules/replies/` | reading the mailbox (IMAP), matching replies to sent emails, sorting, bounces |
| `modules/campaigns/` | follow-up sequences: enrol companies, send each step, stop on reply, bounce or unsubscribe |
| `modules/crm/` | interested prospects: the opportunity, its history, the hand-over to the ERP |
| `modules/jobs/` | Postgres job queue (enqueue, claim, heartbeat, retry/backoff) |
| `modules/erp/` | boundary to WIND ERP (real client list, simulated opportunities) |
| `api/` | REST routes and schemas |
| `worker.py`, `cli.py` | worker process; operational commands |

## Decisions

**D1. Tenant isolation in the database, not in application code.** Every tenant table
has `tenant_id` and a *forced* row-level security policy comparing it with a
transaction-local setting (`app.tenant_id`). The API and worker connect as `wind_app`,
which is not the table owner and cannot bypass RLS. A forgotten `WHERE` therefore
returns nothing instead of leaking another partner's data. Tests attack this through
the API and directly in SQL (`tests/test_tenant_isolation.py`). The spec calls isolation
non-negotiable (ch. 8), and retrofitting it later would touch every query.

**D2. Reference data is global; prospects are per tenant.** Overture and OSM places
are loaded once into `places` (no tenant, read-only for the app). When a search runs,
matching records are copied into the tenant's own `companies` and `contact_points`, so
each partner can enrich, correct and review its prospects without affecting others,
and enrichment is reused across that partner's lists.

**D3. Provenance on every value.** Each contact point stores every source that
reported it (`overture`, `osm`, or the exact website URL) with a timestamp, and a
confidence that grows with source reliability and cross-source agreement. This answers
"where did you get my details?" (Tunisian law 2004-63, GDPR) and drives scoring
(EF-26, EF-SRC-08/12/19).

**D4. A Postgres job queue, no extra infrastructure.** The lead list
and its job are written in one transaction (no orphan lists or jobs). Workers claim
with `FOR UPDATE SKIP LOCKED`, locks expire if a worker dies, and failures retry with
exponential backoff before the list is marked failed. Multi-day
email sequences were first planned on Temporal; they run on this queue too (D14), and
Temporal stays an option if sequences grow branches or many more steps.

**D5. Explainable rules first, AI second.** The rules score (fit, location,
contactability, data quality, with per-ICP weights) is deterministic and unit-tested,
and its reasons are stored on each lead. When an LLM is configured, the top N leads
also get an AI fit score with a 2–3 sentence reason, combined 60/40 with the rules.
Without a key, everything still works on rules alone. The LLM sits behind
`LLMProvider` (OpenAI and Ollama adapters); output is schema-constrained and clamped,
and company/website text is passed as untrusted data.

**D6. Enrich only where it pays.** Companies are pre-scored, and only the best ones
with a website but no email are read (capped per list, cached 30 days per company).
The reader obeys robots.txt, reads only public contact/legal/about pages, limits pages,
bytes and rate, and refuses private/loopback addresses (SSRF guard).

**D6b. Headless browser only as a fallback.** Plain HTTP (httpx + selectolax) reads
most sites in milliseconds. When a page comes back as a near-empty shell that a script
fills in (little visible text plus a script, an SPA mount point like `#root`, or a
`<noscript>` asking for JavaScript), and `WP_CRAWLER_JS_RENDER` is on, that one page is
rendered in headless Chromium through the Playwright Python library, and the rendered
HTML goes to the same extraction code. The same rules hold: robots.txt is checked before
rendering, and the pause between pages of a site still applies. Chromium's own
networking is switched off (no DNS, dead proxy), so every request the page makes,
redirect hops included, is performed from Python and passes the SSRF check first. Only
the page, its scripts and its xhr/fetch data calls are allowed (GET only); images, CSS,
fonts, iframes, websockets, service workers, downloads and JS navigation elsewhere are
refused, with caps on sub-requests, bytes and time. A missing Chromium just disables the
fallback. Playwright is used as a library inside the worker, not through an MCP server:
MCP is for an AI assistant driving tools interactively, whereas this is a fixed step of a
batch job that needs no model in the loop. Crawl4AI (Playwright plus LLM-ready Markdown
and AI extraction) is the candidate for later, when AI scoring or email drafting needs a
richer picture of what a company does.

**D7. Entity resolution across sources.** Records are merged when they share a website
domain, a phone number, or a very similar name within 150 m, using union-find over a
spatial grid. Different websites block a merge, so two clinics of one group that share
a switchboard stay separate.

**D8. Usage ledger and outbox from day one.** Every billable action writes an
append-only `usage_events` row (the app role cannot update or delete it), the basis for
credits (§3.4). State changes write `domain_events` in the same transaction, ready for a
relay to the ERP's event bus (`lead.qualified`, `usage.reported`).

**D9. The ERP is an interface.** The module never reads the ERP database. `ErpClient`
is the only way in. `RestErpClient` reads the client list page by page and keeps only clients of
the tenant's own ERP number, so a token for the wrong tenant is an error, not an empty list
(`WP_ERP_ALL_TENANTS` lifts this on the test ERP, on Jawaher's choice; keep it off in production). A
list read in part also fails the search: offering an existing client as a prospect is worse than
no result. Clients are excluded from the other sources; all of them can be a prospect source of
their own (`sourcing/erp_clients.py`), off by default and not limited by the list size. Opportunities are still simulated, and without an ERP address `MockErpClient` (with an
optional JSON fixture of customers) stands in for everything. Dev login stands in for the ERP's OIDC SSO and issues
tokens with the same claims (`sub`, `tid`, `roles`).

**D10. Drafts are written by a model, checked by code, approved by a person.** Each
validated lead gets at most one draft, and a company already drafted in another list is
skipped (EF-34). One job per draft, so each retries alone and a slow local model never hits
the job time limit; drafts queue behind searches. `guardrails.py` is deterministic (EF-43):
empty text, length, forbidden words, leftover placeholders, no recipient or an incomplete
sender profile block approval; figures or links not found in the known facts, the wrong
language and personal mailboxes are warnings for the reviewer. The checks are recomputed on
every read, so they follow later edits to the text or profile. If they find something in
the model's first version, it gets one correction round. They cannot prove that a sentence
is true, which is why a person approves every email. The model never receives email
addresses or phone numbers (EF-55). Signature, postal address, data source and unsubscribe
label are built outside the editable body, so they cannot be removed (EF-05, §9.2); the
unsubscribe link itself arrives with sending. `version` changes on every edit and
regeneration, so nobody approves a text other than the one on their screen and a
superseded job writes nothing. Editing an approved draft sends it back to review. Before
sending, the sending stage must check again that the lead is still validated and that the
guardrails pass.

**D11. Live web search beside the database search.** When an ICP includes the `web`
source, the job runs both searches at once. The web one builds a few queries (sector or
keyword × place, rotated so a cap still covers every sector), asks a search engine behind
`WebSearchProvider` (self-hosted SearXNG or the Brave API), and reads each new company site
with the same polite reader as D6. The engine only tells us where to look: names, places,
emails and phones come from the site itself. `assess.py` then keeps a site only if its own
pages show it is in Tunisia, about a targeted sector or keyword, and not in another
governorate; directories are refused by domain and by their number of phones. A site whose
governorate cannot be recognised is kept with a zero location score. Web records have no
coordinates, so they merge by domain, phone, or exact name when only one company of that
name exists in the governorate. A site found and then read counts as one source, not two.
Sites read in the last 30 days are not read again. An engine that is down or refuses us
never fails the list: `stats.web_search` says what happened and the page shows it.

**D12. Sending: locked by default, at most once, never around the rules.** `WP_SENDING_MODE`
is a deployment setting, not a button: in `test` mode an email can only go to the tenant's
own test address, which may not be a prospect's. The API checks it, the job checks it again,
and `_deliver`, the only caller of SMTP, checks it last. A real email is a row in
`email_sends` plus a job. The job locks the mailbox, so limits stay exact with several
workers, and re-checks everything: validated lead, unchanged text, guardrails, exclusion
list, hours, daily limit, pause. When it must wait it raises `Defer`, which reschedules the
job without using up an attempt. The row is committed as `sending` before connecting: if the
worker dies or the connection drops while the message is handed over, it becomes `unknown`
and is never sent again, because a lost email is better than a double one. A partial unique
index allows one first email per company, whatever the code does. The email is the approved
plain text plus a small HTML version; every piece of text is escaped. The one
exception is a signature uploaded as an HTML file: `html_signature.py` reduces it once, at
upload, to an allowlist of tags, attributes and styles (nh3), so nothing active, no remote
style and nothing able to cover the legal footer is ever stored. The logo is decoded, redrawn as PNG and embedded in the message (`cid:`): Gmail
and Outlook do not show `data:` images, and a hosted one would be hidden until the reader
allows it. Mailbox passwords are encrypted, never returned, and must be typed again when the
server changes. SMTP hosts must be public addresses on port 465 or 587. Unsubscribe links are
signed; opening one only asks for confirmation, since mail scanners open links, while the
button and the RFC 8058 one-click request exclude the address at once.

**D13. Replies: read only what answers us, change nothing in the mailbox.** The mailbox is a
person's own, so it is opened read-only (`EXAMINE`, `BODY.PEEK`): nothing is marked as read,
moved or deleted. Before anything was sent it is not opened at all. For each new message only
seven headers are fetched. A message is opened if it refers to one of our Message-IDs, comes
from an address we wrote to, or comes from a mail robot, and it is stored only if it really
belongs to one of our emails: by reference, by our signed unsubscribe link in the quote (some
servers rewrite Message-ID), or by sender plus subject. Quoted text is removed first, because
it contains our own "unsubscribe". Clear cases (bounces, automatic answers, short "leave me
alone" messages) are decided by code and take effect at once; the rest goes to the LLM, which
can only pick one word of a closed list, or to simple phrases when no LLM is set. A person can
change any answer, and undoing an "unsubscribe" removes the exclusion it caused. A hard bounce
marks the address invalid; policy refusals and full mailboxes do not. Above 3% of wrong
addresses over 30 days (and at least 3) the mailbox is suspended (EF-52). Replies to a test
email have no effect on the company. One endless job per mailbox reads it every two minutes
(`Defer`, so no row piles up) and workers recreate it if it is ever missing. An IMAP server is
checked like an SMTP one: public address, port 993, password typed again when it changes. Reply
texts are stored in clear like drafts; the spec asks for encryption at rest, which the
production database has to provide.

**D14. Campaigns: one job per company, and every doubt means "do not send".** A campaign holds
its follow-up texts; each company in it is an enrollment with its next step and date, driven by
one job that reschedules itself (`Defer`). Before a follow-up the job reads the mailbox. It waits
if the mailbox cannot be read or if a reply is still being sorted, so an answer that arrived a
minute earlier is seen. A reply, a bounce, an unsubscribe or a changed category stops the
enrollment in the same transaction; "absent" does not. Locks are always taken mailbox first, then
enrollment. Unique indexes allow one send per step and one real campaign per company's first
email, and a send whose outcome is unknown is never repeated: the sequence fails instead.
Follow-ups are fixed texts with two variables, not AI output, so a person has read every word.
They answer the first email (`In-Reply-To`) and go through the same guards, hours and daily
limit. Test campaigns go only to the test address, with a minute standing for a day, and never
touch the company.

**D15. Interested prospects: our row first, then the ERP; a person answers.** The opportunity is
written in the same transaction as the reply's category, one per company. A job then calls
`ErpClient.save_opportunity` with the whole current state (company, contact, owner, all emails),
again after each new message, so retries and late runs are harmless and an ERP that is down loses
nothing. The ERP reuses a company it already knows. If a person corrects the reply that opened
it, the opportunity is closed, not deleted. `MockErpClient` keeps nothing and stands in until the
ERP has an API. Test opportunities never reach a real client. The owner is whoever launched the
campaign or sent the email. Suggested answers use only the sender profile; addresses and phone
numbers in the reply are hidden from the model, and figures or links it adds are flagged. Sending
one always takes a person's click, goes through `sending.deliver` like everything else, and skips
only working hours and the daily limit. Its `step` is empty, so it never counts as a first email
or a follow-up.

**D16. The reply agent proposes, rules check, a person approves.** This covers the reply part of
EF-54 only: first emails and campaign follow-ups stay on fixed rules. After a reply is sorted, the
agent gets the conversation (addresses and phone numbers hidden), today's date and whether an
opportunity is open, and picks one step of a closed list. `agent.refusal()` checks it; a refused
step goes back to the agent with the reason, up to three times, then the reply is handed to a
person. A person's own pick passes the same check. The step is a JSON answer with a fixed schema
rather than native function calling: it is the call the app already makes, it works the same on
OpenAI and Ollama, and OpenAI users report that some reasoning models refuse function tools on
`/chat/completions`. A reply that tries to give orders can at worst cause a wrong proposal. A
planned follow-up is a date on the reply plus a deferred job; the job does nothing if the date was
changed, a newer reply came or the address was excluded. It writes a text, never an email. There is
one agent call per reply (up to three when rules refuse), on top of the sorting call.

## Data sources

| Source | What it gives | Licence | How it gets in |
|---|---|---|---|
| Overture Maps places (release 2026-11-18.0) | name, category, location, websites, phones, emails, socials, confidence | CDLA-Permissive-2.0 (some sources ODbL) | `cli extract-overture` reads the public S3 bucket with bbox pushdown, then `cli load-places` |
| OpenStreetMap (Geofabrik shapefile, 2026-12-09) | name, category, location; admin boundaries | ODbL (attribution, share-alike on a public derived DB) | `cli load-places --osm-dir` |
| Web search (SearXNG or Brave) | addresses of company websites | engine terms; Brave needs a plan with storage rights to keep its results | worker, at search time |
| Company websites | emails, phones, short text for AI | site terms; robots.txt obeyed | worker, at search time |

Loaded on 2026-12-15: 69,374 Overture places (56,070 with phone, 35,860 with email,
20,380 with website) and 15,059 named OSM places, each assigned a governorate by
point-in-polygon on OSM admin boundaries.

## Scaling and production notes

- API and workers are stateless; scale them horizontally. Workers can run many
  replicas safely (SKIP LOCKED).
- Postgres is the only stateful piece: use a managed instance with backups (spec: RPO
  24 h, RTO 4 h), and PgBouncer in transaction mode if connections grow (the tenant
  setting is transaction-local, so this is safe).
- Searches are index-backed (`sectors` GIN, governorate, trigram on names). The
  candidate cap per search is configurable.
- Kubernetes: one Deployment each for `api` and `worker`, a Job for migrations, a
  CronJob for the monthly Overture refresh (`extract-overture` + `load-places`), and
  secrets from the cluster's secret store (JWT secret / OIDC config, DB passwords, LLM
  key). `/healthz` and `/readyz` are the probes; workers stop claiming on SIGTERM.

## Next steps

1. Rest of the sending stage: Google and Microsoft OAuth, SPF/DKIM/DMARC checks, several
   mailboxes, the AI agent (EF-02, EF-06, EF-40, EF-46, EF-54).
2. Swap dev login for the ERP's OIDC (RS256 + JWKS), and the simulated hand-over of
   opportunities for the ERP's API.
3. Email verification provider (valid / risky / invalid) before any sending.
4. Credits enforcement on the usage ledger, per-plan feature flags.
5. Outbox relay to the ERP event bus.
6. More connectors: CSV import, B2B providers, licensed Tunisian directories.

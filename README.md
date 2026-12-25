# WIND ERP: automated prospecting module (MVP)

Define an ideal customer profile (ICP), and the module searches Tunisian businesses
(Overture Maps + OpenStreetMap) and, at the same time, the live web, merges duplicates across sources, reads company
websites for missing emails and phones, scores and ranks each company against the ICP
(explainable rules, plus AI when configured), and saves the result as a lead list your
team validates or rejects and exports to CSV. It then drafts a first email for each
validated lead, which a person edits and approves. Emails can be sent to your own test address;
**sending to companies is switched off by default** (see [Email sending](#email-sending)).

Multi-tenant from day one: every partner's data is isolated by Postgres row-level
security. See [docs/architecture.md](docs/architecture.md) for the design and the
decisions behind it.

```
backend/    Python 3.12 · FastAPI · SQLAlchemy 2 (async) · Alembic · PostgreSQL 16
frontend/   Angular 22 (standalone components, signals), styled after Wind ERP's own screens
deploy/     Postgres init (roles)
docs/       architecture and decisions
```

## Quick start (Docker)

```bash
cp .env.example .env               # set WP_JWT_SECRET; optionally an LLM provider
docker compose up -d --build       # db, migrations, api, 2 workers, web
```

On the first start, the `places-init` service loads the reference places by itself:
it downloads Overture places and governorate boundaries for Tunisia (about 70,000
places, a few minutes, needs Internet) and exits. Follow it with
`docker compose logs -f places-init`; later starts skip it once places are loaded.

Optional: to add OpenStreetMap places too, unzip the Geofabrik Tunisia shapefiles
(`tunisia-latest-free.shp.zip`) into `data/osm/` and refresh:

```bash
docker compose --profile tools run --rm places-loader   # re-downloads Overture, reloads all
```

Then open http://localhost:8080, sign in with any partner id (dev login), create a
profile and click **Enregistrer et lancer la recherche**. API docs:
http://localhost:8000/api/docs.

## Local development (without Docker)

Needs PostgreSQL 16, Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 22.

```bash
# database: roles + databases (adjust for your Postgres superuser)
sudo -u postgres psql -c "CREATE ROLE wind_owner LOGIN PASSWORD 'wind_owner'"
sudo -u postgres psql -c "CREATE ROLE wind_app LOGIN PASSWORD 'wind_app' NOBYPASSRLS"
sudo -u postgres psql -c "CREATE DATABASE wind OWNER wind_owner"
sudo -u postgres psql -c "CREATE DATABASE wind_test OWNER wind_owner"
sudo -u postgres psql -d wind -c "ALTER SCHEMA public OWNER TO wind_owner"
sudo -u postgres psql -d wind_test -c "ALTER SCHEMA public OWNER TO wind_owner"

cd backend
uv sync
uv run playwright install --only-shell chromium   # optional: JS-site fallback (WP_CRAWLER_JS_RENDER)
uv run alembic upgrade head
uv run python -m app.cli ensure-places --data-dir ../data --osm-dir ../data/osm
uv run uvicorn app.main:app --reload --port 8000      # terminal 1
uv run python -m app.worker                           # terminal 2

cd ../frontend && npm install && npx ng serve         # terminal 3 → http://localhost:4200
```

## Live web search

Tick **Recherche web en direct** in a profile (on by default for new ones) and each search
also queries a web search engine for the profile's sectors, keywords and places, opens the
company websites it finds, and reads their public pages for emails and phones. Results
merge with the map data in the same ranked list, and each email keeps the page it was
found on. Directories, social networks, foreign companies and sites that do not match the
profile are left out; robots.txt is obeyed.

- `searxng` (Docker default): a [SearXNG](https://docs.searxng.org) container started by
  Compose. Free, no key. It queries public search engines, which can refuse it for a while
  after many searches; the list then says so and still contains the map results.
- `brave`: the [Brave Search API](https://brave.com/search/api/), more dependable. Set
  `WP_WEB_SEARCH_PROVIDER=brave` and `WP_BRAVE_API_KEY`. Checked on 2026-12-22: $5 per
  1,000 queries with $5 of free credit a month; a list uses at most 12 queries. Brave's
  standard plan does not include the right to store its results; the module keeps only
  company website addresses from them, so check the terms before selling the product.
- `none`: off.

## Email drafting

1. Fill in **Profil d'expéditeur** once (manager or admin): company, offer, tone, language,
   signature, postal address, forbidden words.
2. Validate leads in a list, open **Emails** and click **Rédiger**. Workers write one draft
   per validated lead that has an email address.
3. Review each draft: edit, regenerate with an instruction, approve or reject.

With `WP_LLM_PROVIDER=openai` or `ollama` the AI writes each email from the company's
public facts and website. With `none` a standard template is filled in instead.

## Email sending

`WP_SENDING_MODE` decides what may leave the installation:

- `test` (default): only test emails, only to the test address set in **Boîte d'envoi**.
  That address is refused if it belongs to a prospect. No company can receive anything.
- `live`: approved emails can also be sent to companies. Also needs `WP_PUBLIC_URL`, a
  public `https` address of this app, so that unsubscribe links work.
- `off`: nothing at all.

To receive a test:

1. **Profil d'expéditeur**: write the signature and add your logo. Each partner has its own.
   Or upload a ready-made signature as an `.html` file: it is cleaned (no scripts, forms or
   external styles) and its embedded pictures are kept.
2. **Boîte d'envoi**: connect the mailbox (Gmail needs an app password) and enter your test
   address. The connection is checked before it is saved.
3. Open an email and click **M'envoyer un test**.

In live mode, each approved email needs a further click on **Envoyer**. Emails leave one by
one, on working days, within the mailbox's hours and daily limit (40 by default, 80 at
most), and **Arrêter tous les envois** stops everything. Someone who unsubscribes joins the
exclusion list at once.

Not there yet: Google/Microsoft sign-in (OAuth), SPF/DKIM/DMARC checks.
Microsoft 365 is phasing out password sign-in for sending, so many of its mailboxes will only
work once OAuth is added.

To try it without a real mailbox, run a local mail catcher such as Mailpit and set
`WP_SMTP_ALLOW_INSECURE=true` (never in production).

## Replies

The worker reads the connected mailbox every two minutes over IMAP (Gmail uses the same app
password) and shows answers to your emails in **Réponses**, linked to the company and sorted:
interested, not now, wrong contact, refusal, unsubscribe, absent, not delivered, to read. Other
messages in the mailbox are neither stored nor changed. A request to stop puts the address on
the exclusion list at once, and a wrong address is not used again.

To try it: send yourself a test (**M'envoyer un test**), answer it from your test address, then
click **Relever maintenant**. Replies to tests are marked **Test** and change nothing for the
company. Microsoft 365 does not allow reading with a password, so it has to wait for OAuth.

## Campaigns

A campaign sends the approved emails of a list, then up to five follow-ups that you write once
(`{{societe}}` and `{{mon_entreprise}}` are filled in). For each company, follow-ups stop as soon
as someone replies, unsubscribes or the email is not delivered. An automatic "I am away" answer
does not stop them. The mailbox is read right before each follow-up; if it cannot be read, the
follow-up waits. **Mettre en pause** and **Arrêter** act on the whole campaign.

To try it: approve a few emails, open **Campagnes** > **Nouvelle campagne** and launch it. A test
campaign takes at most three companies, sends everything to your test address, and counts one
minute per day of delay. Answer one of the emails: its follow-ups stop, the others go on. Real
campaigns need `WP_SENDING_MODE=live`.

## Dashboard

**Tableau de bord** is the home page: emails sent, reply rate, opportunities (each compared with
the period before), replies per week, recent activity and running campaigns. The reply rate is the
share of the companies written to in the period that answered; absences, bounces and unsubscribes
are not answers. Test emails are never added to real ones: until a first email leaves for a company,
the page shows the figures of the tests and says so. Meetings are not tracked yet, so they show
**Non disponible**.

## Answers and opportunities

When a reply is sorted as interested, an opportunity is created in **Opportunités** with the
company, the contact, the salesperson and every email exchanged, and an answer is suggested under
the reply in **Réponses** (by the AI, or a standard text when none is set). The app never answers
by itself: you read the text, change it and click on send. Answers to test replies go to your test
address; answers to companies need `WP_SENDING_MODE=live`.

The ERP has no endpoint for opportunities yet, so the hand-over is simulated: nothing is written in the ERP.
Opportunities that come from tests are marked **Test** and will never be handed over.

## Reply agent

With an AI model set (`WP_LLM_PROVIDER=openai` or `ollama`), an agent reads each reply in
**Réponses** and proposes one next step with its reason: answer, write again on a date ("rappelez-moi
en mars"), create an opportunity, hand over to a salesperson, or stop. You approve it, pick another
step or ignore it. For replies received before, click **Demander à l'agent IA**.

- The agent never sends an email. On the day of a follow-up, the reply comes back to **À traiter**
  with a text to read and send.
- Fixed rules check every step, the agent's and yours: a follow-up is 2 to 365 days away and never on
  a weekend, one open opportunity per company, nothing for an excluded address.
- Requests to stop, absences and undelivered emails are still handled by code, without the agent.
- For a test reply, a day counts as a minute, as in test campaigns.
- Each decision is in the audit log with its reason, the steps that were refused and the tokens used.

`WP_REPLY_AGENT_ENABLED=false` turns it off.

## Existing clients from the ERP

Searches leave out companies that are already clients in the ERP: same website or email domain,
same phone, or same name. To sell something new to clients, tick the source **Clients de Wind ERP**
in a profile: they are then prospects, active or not. The ERP does not give their activity, so with
sectors or keywords in the profile only those that match by name, or that another source also
found, are listed, and the page says how many are not. A profile with no sector, category or
keyword and only this source lists every client. To read the real list
(`GET /api/wind-crm/tiers/contacts`), set `WP_ERP_BASE_URL` and `WP_ERP_DEV_TENANT_ID` in
`.env` (and `WP_ERP_TOKEN` if the ERP asks for one). The ERP answers with the clients of all its
tenants, and only those of this tenant number are used, unless `WP_ERP_ALL_TENANTS=true`. Then check the connection:

```bash
docker compose up -d
docker compose run --rm worker python -m app.cli check-erp
```

If the list cannot be read in full, the search fails instead of offering clients as prospects.
Each worker keeps the list for 10 minutes.

### Tests

```bash
cd backend && uv run pytest -q     # needs the wind_test database above
```

The suite covers normalisation and scoring rules, cross-source merging, the website reader
(robots.txt, extraction, SSRF guard, and the headless-Chromium fallback for JavaScript
sites, which is skipped if Chromium is not installed), tenant isolation through the API and in raw SQL,
the job queue (SKIP LOCKED, retries, final failure), and the full flow ICP → list →
review → CSV export, and email drafting (guardrails, review, both LLM adapters), and
sending through a local SMTP server (test mode, limits, unsubscribe, no double sending).

## Configuration

All settings are environment variables prefixed `WP_` (see
`backend/app/core/config.py` and `.env.example`). The important ones:

| Variable | Default | Meaning |
|---|---|---|
| `WP_DATABASE_URL` | `wind_app@localhost/wind` | runtime role (subject to RLS) |
| `WP_DATABASE_ADMIN_URL` | `wind_owner@localhost/wind` | migrations and reference-data loads |
| `WP_JWT_SECRET` | dev value | **change in any shared environment** |
| `WP_DEV_LOGIN_ENABLED` | `true` | turn off once the ERP SSO is wired in |
| `WP_LLM_PROVIDER` | `none` | `none`, `openai` (needs `WP_OPENAI_API_KEY`) or `ollama` |
| `WP_OPENAI_MODEL` | `gpt-6-luna` | OpenAI shuts `gpt-4.1-mini`, the earlier default, down on 2027-01-14 |
| `WP_DRAFT_LLM_TIMEOUT_S` | `180` | time limit for writing one email |
| `WP_SENDING_MODE` | `test` | `off`, `test` (own test address only) or `live` (companies too) |
| `WP_PUBLIC_URL` | `http://localhost:8080` | public address of the app, for unsubscribe links |
| `WP_MAIL_SECRET` | derived from the JWT secret | encrypts mailbox passwords and signs unsubscribe links; set it once and keep it |
| `WP_LLM_MAX_LEADS_PER_LIST` | `100` | AI scores only the top N leads (cost cap) |
| `WP_REPLY_AGENT_ENABLED` | `true` | with an AI set, propose the next step for each reply |
| `WP_CRAWLER_ENABLED` | `true` | read company websites during searches |
| `WP_CRAWLER_MAX_SITES_PER_LIST` | `150` | website reads per list (cost/time cap) |
| `WP_CRAWLER_JS_RENDER` | `false` (`true` in Docker Compose) | render JavaScript-built sites in headless Chromium when their HTML is almost empty |
| `WP_CRAWLER_JS_MIN_TEXT_CHARS` | `200` | below this much visible text, with scripts present, a page counts as JavaScript-built |
| `WP_CRAWLER_JS_CONCURRENCY` / `WP_CRAWLER_JS_TIMEOUT_S` | `2` / `20` | browser pages at once per worker; time limit per render |
| `WP_WEB_SEARCH_PROVIDER` | `none` (`searxng` in Docker Compose) | live web search engine: `none`, `searxng` or `brave` (needs `WP_BRAVE_API_KEY`) |
| `WP_WEB_SEARCH_MAX_QUERIES` / `WP_WEB_SEARCH_MAX_SITES_PER_LIST` | `12` / `60` | queries sent and websites opened per list |
| `WP_ERP_BASE_URL` | unset | address of the ERP, without path; unset: the ERP is simulated |
| `WP_ERP_TOKEN` | unset | access token of an ERP user, sent as `Authorization: Bearer`; not needed by the test server |
| `WP_ERP_DEV_TENANT_ID` | unset | ERP tenant number that a dev login with a free name (`demo-partner`) stands for |
| `WP_ERP_ALL_TENANTS` | `false` | use the clients of every ERP tenant for every login. Test ERP only: it mixes the clients of different companies |
| `WP_ERP_MOCK_CUSTOMERS` | unset | simulated ERP only: JSON file of existing customers to exclude |

## API overview (`/api/v1`)

| Method & path | Purpose |
|---|---|
| `POST /auth/dev-login` | dev stand-in for ERP SSO; provisions the tenant |
| `GET /reference/sectors`, `/governorates`, `/categories`, `/stats` | vocabularies and source coverage |
| `GET/POST /icps`, `GET/PUT/DELETE /icps/{id}` | manage ICPs (delete archives) |
| `POST /icps/preview` | candidate counts per source for criteria |
| `POST /lead-lists` | start a search for an ICP (async, returns 202) |
| `GET /lead-lists/{id}` | status, job progress, stats, counts by review status |
| `POST /lead-lists/{id}/cancel` | cancel a queued or running search |
| `GET /lead-lists/{id}/leads` | ranked leads with company, contacts, provenance, score breakdown |
| `PATCH /leads/{id}` | validate / reject / note |
| `POST /lead-lists/{id}/leads/bulk-status` | e.g. validate everything ≥ 70 |
| `GET/PUT /settings/messaging` | sender profile (PUT: manager or admin) |
| `POST /lead-lists/{id}/drafts` | draft emails for validated leads (async, returns 202) |
| `GET /lead-lists/{id}/drafts`, `GET /drafts/{id}` | drafts with issues, recipients, mandatory footer |
| `PATCH /drafts/{id}` | edit subject, body or recipient |
| `POST /drafts/{id}/regenerate`, `/review` | write again; approve or reject |
| `GET/PUT/DELETE /settings/logo` | signature logo |
| `GET/PUT/DELETE /settings/signature-file` | signature uploaded as an HTML file, instead of logo and text |
| `GET /settings/sending`, `PUT/DELETE /settings/mailbox`, `POST /settings/sending/pause` | sending mode, mailbox, emergency stop |
| `GET/POST /settings/exclusions`, `DELETE /settings/exclusions/{id}` | who is never written to |
| `GET /drafts/{id}/preview`, `POST /drafts/{id}/test-send` | the email as received; send it to the test address |
| `POST /drafts/{id}/send`, `/cancel-send`, `POST /lead-lists/{id}/send-approved` | send to companies (live mode only) |
| `GET/POST /campaigns`, `GET /campaigns/{id}`, `POST /campaigns/{id}/status`, `POST /campaigns/{id}/enrollments/{eid}/stop` | follow-up campaigns: launch, watch, pause or stop, stop one company |
| `GET /dashboard?days=30` | figures of the general dashboard for 7, 30, 90 or 365 days, and for the period before |
| `GET /replies`, `GET/PATCH /replies/{id}`, `POST /replies/check` | inbox: sorted replies and bounces; correct or close one; read the mailbox now |
| `POST /replies/{id}/suggestion`, `POST /replies/{id}/answer` | suggest an answer; send the one a person approved |
| `POST /replies/{id}/decision`, `POST /replies/{id}/next-step` | ask the agent for a next step; carry out the one a person approved or picked |
| `GET /opportunities`, `GET /opportunities/{id}`, `POST /opportunities/{id}/retry` | interested prospects with their history; hand over again after a failure |
| `GET/POST /unsubscribe/{token}` | public unsubscribe page |
| `GET /lead-lists/{id}/export.csv` | CSV (UTF-8 BOM, formula-injection safe) |

## Data licences

Overture Maps places: CDLA-Permissive-2.0 (some contributing sources ODbL).
OpenStreetMap: © OpenStreetMap contributors, ODbL. Show attribution in the product, and
check ODbL share-alike before redistributing a derived database. `data/` is not
committed; regenerate it with the CLI.

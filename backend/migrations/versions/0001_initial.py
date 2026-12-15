"""Initial schema: tenants, reference places, ICPs, companies, contacts, lead lists,
jobs, usage ledger, outbox and audit log, with row-level security.

Revision ID: 0001
Revises:
Create Date: 2026-12-15
"""

import os

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("WP_APP_ROLE", "wind_app")

# Tables holding tenant data. Each gets tenant_id + a FORCEd RLS policy.
TENANT_TABLES = [
    "icps",
    "companies",
    "contact_points",
    "lead_lists",
    "leads",
    "usage_events",
    "domain_events",
    "audit_log",
]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION current_tenant() RETURNS uuid
        LANGUAGE sql STABLE AS $$
          SELECT nullif(current_setting('app.tenant_id', true), '')::uuid
        $$;

        CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN NEW.updated_at = now(); RETURN NEW; END $$;

        -- ------------------------------------------------------------------ tenants
        CREATE TABLE tenants (
          id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          erp_tenant_id text UNIQUE,
          name          text NOT NULL,
          plan          text NOT NULL DEFAULT 'trial',
          status        text NOT NULL DEFAULT 'active'
                        CHECK (status IN ('active','suspended','cancelled')),
          settings      jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_at    timestamptz NOT NULL DEFAULT now(),
          updated_at    timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_self ON tenants USING (id = current_tenant());

        -- Provisioning (what module.subscribed will call). SECURITY DEFINER so the app
        -- role can create a tenant without being able to read other tenants.
        CREATE OR REPLACE FUNCTION provision_tenant(p_erp_tenant_id text, p_name text)
        RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
        DECLARE v_id uuid;
        BEGIN
          INSERT INTO tenants (erp_tenant_id, name) VALUES (p_erp_tenant_id, p_name)
          ON CONFLICT (erp_tenant_id) DO UPDATE SET name = EXCLUDED.name
          RETURNING id INTO v_id;
          RETURN v_id;
        END $$;

        -- ------------------------------------------------------- reference places
        -- Global, read-only reference data (Overture, OSM). Not tenant data: no RLS.
        CREATE TABLE places (
          id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          source            text NOT NULL,
          source_id         text NOT NULL,
          source_release    text,
          name              text NOT NULL,
          name_norm         text NOT NULL,
          category          text,
          category_path     text[] NOT NULL DEFAULT '{}',
          sectors           text[] NOT NULL DEFAULT '{}',
          lat               double precision NOT NULL,
          lon               double precision NOT NULL,
          governorate_code  text,
          delegation        text,
          locality          text,
          address           text,
          postcode          text,
          websites          text[] NOT NULL DEFAULT '{}',
          domain            text,
          phones            text[] NOT NULL DEFAULT '{}',
          emails            text[] NOT NULL DEFAULT '{}',
          socials           text[] NOT NULL DEFAULT '{}',
          source_confidence real,
          operating_status  text,
          loaded_at         timestamptz NOT NULL DEFAULT now(),
          UNIQUE (source, source_id)
        );
        CREATE INDEX places_sectors_gin ON places USING gin (sectors);
        CREATE INDEX places_category ON places (category);
        CREATE INDEX places_gov ON places (governorate_code);
        CREATE INDEX places_domain ON places (domain) WHERE domain IS NOT NULL;
        CREATE INDEX places_name_trgm ON places USING gin (name_norm gin_trgm_ops);

        -- ------------------------------------------------------------------- ICPs
        CREATE TABLE icps (
          id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                           DEFAULT current_tenant(),
          name             text NOT NULL,
          description      text NOT NULL DEFAULT '',
          sectors          text[] NOT NULL DEFAULT '{}',
          categories       text[] NOT NULL DEFAULT '{}',
          governorates     text[] NOT NULL DEFAULT '{}',
          localities       text[] NOT NULL DEFAULT '{}',
          keywords         text[] NOT NULL DEFAULT '{}',
          exclude_keywords text[] NOT NULL DEFAULT '{}',
          sources          text[] NOT NULL DEFAULT '{overture,osm}',
          require_contact  boolean NOT NULL DEFAULT false,
          min_score        smallint NOT NULL DEFAULT 0 CHECK (min_score BETWEEN 0 AND 100),
          weights          jsonb NOT NULL DEFAULT '{}'::jsonb,
          archived         boolean NOT NULL DEFAULT false,
          created_by       text NOT NULL,
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX icps_tenant ON icps (tenant_id, created_at DESC);

        -- --------------------------------------------------------------- companies
        -- A tenant's canonical view of a company, merged from one or more sources and
        -- reused across lead lists (so enrichment is paid once per tenant).
        CREATE TABLE companies (
          id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                           DEFAULT current_tenant(),
          dedupe_key       text NOT NULL,
          name             text NOT NULL,
          name_norm        text NOT NULL,
          domain           text,
          category         text,
          sectors          text[] NOT NULL DEFAULT '{}',
          governorate_code text,
          locality         text,
          address          text,
          lat              double precision,
          lon              double precision,
          source_refs      jsonb NOT NULL DEFAULT '[]'::jsonb,
          website_summary  text,
          enriched_at      timestamptz,
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, dedupe_key)
        );
        CREATE UNIQUE INDEX companies_tenant_domain ON companies (tenant_id, domain)
          WHERE domain IS NOT NULL;

        -- One row per distinct contact value, with provenance from every source that
        -- reported it (EF-26 / EF-SRC-08 / EF-SRC-19).
        CREATE TABLE contact_points (
          id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                       DEFAULT current_tenant(),
          company_id   uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
          kind         text NOT NULL CHECK (kind IN ('email','phone','website','social')),
          value        text NOT NULL,
          label        text,
          provenance   jsonb NOT NULL DEFAULT '[]'::jsonb,
          confidence   smallint NOT NULL DEFAULT 0 CHECK (confidence BETWEEN 0 AND 100),
          verification text NOT NULL DEFAULT 'unverified'
                       CHECK (verification IN ('unverified','valid','risky','invalid')),
          first_seen   timestamptz NOT NULL DEFAULT now(),
          last_seen    timestamptz NOT NULL DEFAULT now(),
          UNIQUE (company_id, kind, value)
        );
        CREATE INDEX contact_points_company ON contact_points (company_id);

        -- -------------------------------------------------------------- lead lists
        CREATE TABLE lead_lists (
          id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                       DEFAULT current_tenant(),
          icp_id       uuid NOT NULL REFERENCES icps(id) ON DELETE RESTRICT,
          name         text NOT NULL,
          status       text NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued','running','completed','failed','cancelled')),
          icp_snapshot jsonb NOT NULL,
          max_leads    integer NOT NULL DEFAULT 200,
          stats        jsonb NOT NULL DEFAULT '{}'::jsonb,
          error        text,
          created_by   text NOT NULL,
          created_at   timestamptz NOT NULL DEFAULT now(),
          started_at   timestamptz,
          completed_at timestamptz,
          updated_at   timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX lead_lists_tenant ON lead_lists (tenant_id, created_at DESC);

        CREATE TABLE leads (
          id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                      DEFAULT current_tenant(),
          list_id     uuid NOT NULL REFERENCES lead_lists(id) ON DELETE CASCADE,
          company_id  uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
          rank        integer NOT NULL,
          score       smallint NOT NULL CHECK (score BETWEEN 0 AND 100),
          rule_score  smallint NOT NULL CHECK (rule_score BETWEEN 0 AND 100),
          ai_score    smallint CHECK (ai_score BETWEEN 0 AND 100),
          breakdown   jsonb NOT NULL DEFAULT '{}'::jsonb,
          ai_reason   text,
          status      text NOT NULL DEFAULT 'to_validate'
                      CHECK (status IN ('to_validate','validated','rejected')),
          reviewed_by text,
          reviewed_at timestamptz,
          note        text,
          created_at  timestamptz NOT NULL DEFAULT now(),
          UNIQUE (list_id, company_id)
        );
        CREATE INDEX leads_list_rank ON leads (list_id, rank);

        -- --------------------------------------------------------- usage ledger
        -- Append-only (the app role gets no UPDATE/DELETE). Basis for credits (§3.4).
        CREATE TABLE usage_events (
          id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          tenant_id  uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                     DEFAULT current_tenant(),
          action     text NOT NULL,
          quantity   integer NOT NULL DEFAULT 1,
          credits    integer NOT NULL DEFAULT 0,
          ref        text,
          meta       jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX usage_tenant_time ON usage_events (tenant_id, created_at);

        -- ------------------------------------------------------------- outbox
        -- Written in the same transaction as the state change; a relay publishes to
        -- the ERP event bus (lead.qualified, usage.reported...) once it exists.
        CREATE TABLE domain_events (
          id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                       DEFAULT current_tenant(),
          type         text NOT NULL,
          payload      jsonb NOT NULL,
          created_at   timestamptz NOT NULL DEFAULT now(),
          published_at timestamptz
        );
        CREATE INDEX domain_events_unpublished ON domain_events (id) WHERE published_at IS NULL;

        CREATE TABLE audit_log (
          id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          tenant_id  uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                     DEFAULT current_tenant(),
          actor      text NOT NULL,
          action     text NOT NULL,
          entity     text NOT NULL,
          entity_id  text,
          data       jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_at timestamptz NOT NULL DEFAULT now()
        );

        -- -------------------------------------------------------------- jobs
        -- Durable Postgres-backed queue (claimed with FOR UPDATE SKIP LOCKED).
        -- RLS is enabled but not FORCEd: the owner-defined claim function can see every
        -- tenant's queued jobs; the app role only sees its tenant's jobs.
        CREATE TABLE jobs (
          id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                          DEFAULT current_tenant(),
          kind            text NOT NULL,
          payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
          idempotency_key text,
          status          text NOT NULL DEFAULT 'queued'
                          CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
          priority        smallint NOT NULL DEFAULT 100,
          attempts        smallint NOT NULL DEFAULT 0,
          max_attempts    smallint NOT NULL DEFAULT 3,
          run_after       timestamptz NOT NULL DEFAULT now(),
          locked_by       text,
          locked_until    timestamptz,
          last_error      text,
          progress        jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_at      timestamptz NOT NULL DEFAULT now(),
          updated_at      timestamptz NOT NULL DEFAULT now(),
          finished_at     timestamptz,
          UNIQUE (tenant_id, idempotency_key)
        );
        CREATE INDEX jobs_ready ON jobs (priority, run_after) WHERE status = 'queued';
        CREATE INDEX jobs_expired ON jobs (locked_until) WHERE status = 'running';
        ALTER TABLE jobs ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON jobs
          USING (tenant_id = current_tenant()) WITH CHECK (tenant_id = current_tenant());

        CREATE OR REPLACE FUNCTION claim_job(p_worker text, p_lock_seconds integer)
        RETURNS SETOF jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
        BEGIN
          -- Recover jobs whose worker died (lock expired): requeue or fail them.
          UPDATE jobs SET
            status = CASE WHEN attempts >= max_attempts THEN 'failed' ELSE 'queued' END,
            last_error = coalesce(last_error, '') || ' [lock expired]',
            locked_by = NULL, locked_until = NULL,
            finished_at = CASE WHEN attempts >= max_attempts THEN now() END
          WHERE status = 'running' AND locked_until < now();

          RETURN QUERY
          UPDATE jobs j SET
            status = 'running', attempts = j.attempts + 1, locked_by = p_worker,
            locked_until = now() + make_interval(secs => p_lock_seconds), updated_at = now()
          WHERE j.id = (
            SELECT id FROM jobs
            WHERE status = 'queued' AND run_after <= now()
            ORDER BY priority, run_after
            FOR UPDATE SKIP LOCKED
            LIMIT 1
          )
          RETURNING j.*;
        END $$;
        """
    )

    for t in TENANT_TABLES:
        op.execute(
            f"""
            ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {t} FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON {t}
              USING (tenant_id = current_tenant())
              WITH CHECK (tenant_id = current_tenant());
            """
        )

    for t in ("tenants", "icps", "companies", "lead_lists", "jobs"):
        op.execute(
            f"CREATE TRIGGER {t}_touch BEFORE UPDATE ON {t} "
            "FOR EACH ROW EXECUTE FUNCTION touch_updated_at()"
        )

    # ---------------------------------------------------------------- grants
    op.execute(
        f"""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT USAGE ON SCHEMA public TO {APP_ROLE};
            GRANT SELECT, UPDATE ON tenants TO {APP_ROLE};
            GRANT SELECT ON places TO {APP_ROLE};
            GRANT SELECT, INSERT, UPDATE, DELETE ON
              icps, companies, contact_points, lead_lists, leads, jobs TO {APP_ROLE};
            GRANT SELECT, INSERT ON usage_events, audit_log TO {APP_ROLE};
            GRANT SELECT, INSERT, UPDATE ON domain_events TO {APP_ROLE};
            GRANT EXECUTE ON FUNCTION provision_tenant(text, text),
              claim_job(text, integer), current_tenant() TO {APP_ROLE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS claim_job(text, integer);
        DROP TABLE IF EXISTS jobs, audit_log, domain_events, usage_events, leads, lead_lists,
          contact_points, companies, icps, places, tenants CASCADE;
        DROP FUNCTION IF EXISTS provision_tenant(text, text);
        DROP FUNCTION IF EXISTS touch_updated_at();
        DROP FUNCTION IF EXISTS current_tenant();
        """
    )

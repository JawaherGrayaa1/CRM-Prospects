"""Campaigns: follow-ups after the first email, stopped by a reply, a bounce or an
unsubscribe (EF-12, EF-13, EF-40, EF-46, EF-58), under row-level security.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23
"""

import os

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("WP_APP_ROLE", "wind_app")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE campaigns (
          id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id  uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                     DEFAULT current_tenant(),
          list_id    uuid NOT NULL REFERENCES lead_lists(id) ON DELETE CASCADE,
          name       text NOT NULL,
          -- test: every email goes to the test address, and a day lasts a minute
          kind       text NOT NULL CHECK (kind IN ('test','real')),
          status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','stopped')),
          language   text NOT NULL CHECK (language IN ('fr','en','ar')),
          steps      jsonb NOT NULL,  -- follow-ups: [{"delay_days": 3, "body": "..."}]
          created_by text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE TABLE campaign_enrollments (
          id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                      DEFAULT current_tenant(),
          campaign_id uuid NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
          draft_id    uuid NOT NULL REFERENCES email_drafts(id) ON DELETE CASCADE,
          kind        text NOT NULL CHECK (kind IN ('test','real')),
          status      text NOT NULL DEFAULT 'active' CHECK (status IN
                      ('active','finished','replied','bounced','unsubscribed','stopped','failed')),
          next_step   integer NOT NULL DEFAULT 0,  -- 0: the first email
          next_at     timestamptz,
          error       text,
          ended_at    timestamptz,
          created_at  timestamptz NOT NULL DEFAULT now(),
          UNIQUE (campaign_id, draft_id)
        );
        CREATE UNIQUE INDEX enrollments_one_real ON campaign_enrollments (tenant_id, draft_id)
          WHERE kind = 'real';

        ALTER TABLE email_sends
          ADD COLUMN enrollment_id uuid REFERENCES campaign_enrollments(id) ON DELETE SET NULL,
          ADD COLUMN step          integer NOT NULL DEFAULT 0;
        -- One FIRST email per company, as before, and each step of a campaign at most once.
        DROP INDEX email_sends_one_per_company;
        CREATE UNIQUE INDEX email_sends_one_per_company ON email_sends (tenant_id, company_id)
          WHERE kind = 'real' AND step = 0 AND status IN ('queued','sending','sent','unknown');
        CREATE UNIQUE INDEX email_sends_one_per_step ON email_sends (enrollment_id, step)
          WHERE status IN ('queued','sending','sent','unknown');
        """
    )
    for t in ("campaigns", "campaign_enrollments"):
        op.execute(
            f"""
            ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {t} FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON {t}
              USING (tenant_id = current_tenant())
              WITH CHECK (tenant_id = current_tenant());
            """
        )
    op.execute(
        f"""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT SELECT, INSERT, UPDATE ON campaigns, campaign_enrollments TO {APP_ROLE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM jobs WHERE kind = 'campaign_step';
        DROP INDEX IF EXISTS email_sends_one_per_step;
        DROP INDEX IF EXISTS email_sends_one_per_company;
        -- Follow-ups would break the older rule of one real email per company.
        ALTER TABLE email_sends NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE email_replies NO FORCE ROW LEVEL SECURITY;
        DELETE FROM email_sends WHERE step > 0;
        ALTER TABLE email_replies FORCE ROW LEVEL SECURITY;
        ALTER TABLE email_sends FORCE ROW LEVEL SECURITY;
        CREATE UNIQUE INDEX email_sends_one_per_company ON email_sends (tenant_id, company_id)
          WHERE kind = 'real' AND status IN ('queued','sending','sent','unknown');
        ALTER TABLE email_sends DROP COLUMN enrollment_id, DROP COLUMN step;
        DROP TABLE IF EXISTS campaign_enrollments, campaigns;
        """
    )

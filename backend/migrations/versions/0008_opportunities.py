"""Interested prospects: the opportunity handed to the ERP CRM (EF-70 to EF-72), and answers to
replies, written by a person or suggested and then sent by one (EF-62).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-23
"""

import os

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("WP_APP_ROLE", "wind_app")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE opportunities (
          id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                        DEFAULT current_tenant(),
          company_id    uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
          -- test: comes from the answer to a test email, never handed to the ERP
          kind          text NOT NULL CHECK (kind IN ('test','real')),
          reply_id      uuid REFERENCES email_replies(id) ON DELETE SET NULL,
          contact_name  text NOT NULL DEFAULT '',
          contact_email text NOT NULL,
          owner         text NOT NULL,
          open          boolean NOT NULL DEFAULT true,
          -- the hand-over to the ERP
          status        text NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','synced','failed')),
          erp           jsonb,  -- the ERP's own references
          synced_at     timestamptz,
          created_at    timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, company_id, kind)
        );
        ALTER TABLE opportunities ENABLE ROW LEVEL SECURITY;
        ALTER TABLE opportunities FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON opportunities
          USING (tenant_id = current_tenant())
          WITH CHECK (tenant_id = current_tenant());

        ALTER TABLE email_replies ADD COLUMN suggestion jsonb;
        -- An answer belongs to no sequence, so its step is empty.
        ALTER TABLE email_sends
          ALTER COLUMN step DROP NOT NULL,
          ADD COLUMN reply_id uuid REFERENCES email_replies(id) ON DELETE SET NULL,
          ADD CONSTRAINT email_sends_step_or_reply CHECK (reply_id IS NULL OR step IS NULL);
        CREATE INDEX email_sends_reply ON email_sends (reply_id) WHERE reply_id IS NOT NULL;

        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT SELECT, INSERT, UPDATE ON opportunities TO {APP_ROLE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM jobs WHERE kind IN ('push_opportunity', 'suggest_answer');
        ALTER TABLE email_sends NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE email_replies NO FORCE ROW LEVEL SECURITY;
        DELETE FROM email_sends WHERE step IS NULL;
        ALTER TABLE email_replies FORCE ROW LEVEL SECURITY;
        ALTER TABLE email_sends FORCE ROW LEVEL SECURITY;
        ALTER TABLE email_sends DROP COLUMN reply_id, ALTER COLUMN step SET NOT NULL;
        ALTER TABLE email_replies DROP COLUMN suggestion;
        DROP TABLE IF EXISTS opportunities;
        """
    )

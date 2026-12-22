"""Email drafts for validated leads (EF-41 to EF-44), one per lead, under row-level security.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22
"""

import os

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("WP_APP_ROLE", "wind_app")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE email_drafts (
          id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                         DEFAULT current_tenant(),
          list_id        uuid NOT NULL REFERENCES lead_lists(id) ON DELETE CASCADE,
          lead_id        uuid NOT NULL UNIQUE REFERENCES leads(id) ON DELETE CASCADE,
          company_id     uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
          status         text NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending','draft','approved','rejected','failed')),
          -- Bumped by every edit and regeneration: a job, edit or approval that refers to
          -- an older version is refused.
          version        integer NOT NULL DEFAULT 1,
          language       text NOT NULL CHECK (language IN ('fr','en','ar')),
          instructions   text NOT NULL DEFAULT '',
          to_email       text,
          subject        text NOT NULL DEFAULT '',
          body           text NOT NULL DEFAULT '',
          origin         text CHECK (origin IN ('ai','template')),
          model          text,
          prompt_version text,
          context        jsonb NOT NULL DEFAULT '{}'::jsonb,
          error          text,
          edited_by      text,
          edited_at      timestamptz,
          reviewed_by    text,
          reviewed_at    timestamptz,
          generated_at   timestamptz,
          created_by     text NOT NULL,
          created_at     timestamptz NOT NULL DEFAULT now(),
          updated_at     timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX email_drafts_list ON email_drafts (list_id, status);
        CREATE INDEX email_drafts_company ON email_drafts (company_id);

        ALTER TABLE email_drafts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE email_drafts FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON email_drafts
          USING (tenant_id = current_tenant())
          WITH CHECK (tenant_id = current_tenant());
        CREATE TRIGGER email_drafts_touch BEFORE UPDATE ON email_drafts
          FOR EACH ROW EXECUTE FUNCTION touch_updated_at();
        """
    )
    op.execute(
        f"""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON email_drafts TO {APP_ROLE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS email_drafts")

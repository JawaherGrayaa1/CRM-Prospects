"""Email sending: signature logo, mailbox, exclusion list and one log row per email
(EF-02 to 05, EF-50, EF-57, EF-58), under row-level security.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-23
"""

import os

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("WP_APP_ROLE", "wind_app")
TABLES = ("sender_logos", "mailboxes", "email_exclusions", "email_sends")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE sender_logos (
          tenant_id  uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE
                     DEFAULT current_tenant(),
          png        bytea NOT NULL,
          width      integer NOT NULL,
          height     integer NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        );

        -- One mailbox per tenant for now. The password is encrypted by the application.
        CREATE TABLE mailboxes (
          tenant_id      uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE
                         DEFAULT current_tenant(),
          email          text NOT NULL,
          from_name      text NOT NULL DEFAULT '',
          host           text NOT NULL,
          port           integer NOT NULL,
          security       text NOT NULL CHECK (security IN ('ssl','starttls','none')),
          username       text NOT NULL,
          password_enc   text NOT NULL,
          test_recipient text,
          daily_limit    integer NOT NULL DEFAULT 40 CHECK (daily_limit BETWEEN 1 AND 80),
          timezone       text NOT NULL DEFAULT 'Africa/Tunis',
          hour_start     smallint NOT NULL DEFAULT 8 CHECK (hour_start BETWEEN 0 AND 23),
          hour_end       smallint NOT NULL DEFAULT 18 CHECK (hour_end BETWEEN 1 AND 24),
          paused         boolean NOT NULL DEFAULT false,
          verified_at    timestamptz,
          updated_at     timestamptz NOT NULL DEFAULT now(),
          CHECK (hour_start < hour_end)
        );

        CREATE TABLE email_exclusions (
          id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id  uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                     DEFAULT current_tenant(),
          value      text NOT NULL,  -- lower-case address, or a domain without "@"
          reason     text NOT NULL CHECK (reason IN ('unsubscribed','manual')),
          created_by text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, value)
        );

        CREATE TABLE email_sends (
          id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                        DEFAULT current_tenant(),
          kind          text NOT NULL CHECK (kind IN ('test','real')),
          draft_id      uuid REFERENCES email_drafts(id) ON DELETE SET NULL,
          draft_version integer NOT NULL,
          company_id    uuid REFERENCES companies(id) ON DELETE SET NULL,
          -- "unknown": the connection dropped while the server was accepting the message.
          -- It may have left, so it is never sent again.
          status        text NOT NULL DEFAULT 'queued' CHECK (status IN
                        ('queued','sending','sent','unknown','failed','cancelled')),
          from_email    text,
          to_email      text NOT NULL,
          language      text NOT NULL,
          subject       text NOT NULL,
          message_id    text,
          error         text,
          attempted_at  timestamptz,
          created_by    text NOT NULL,
          created_at    timestamptz NOT NULL DEFAULT now()
        );
        -- A company never gets two first emails (EF-34), whatever the application does.
        CREATE UNIQUE INDEX email_sends_one_per_company ON email_sends (tenant_id, company_id)
          WHERE kind = 'real' AND status IN ('queued','sending','sent','unknown');
        CREATE INDEX email_sends_day ON email_sends (tenant_id, kind, attempted_at);
        CREATE INDEX email_sends_draft ON email_sends (draft_id);

        ALTER TABLE email_drafts DROP CONSTRAINT email_drafts_status_check;
        ALTER TABLE email_drafts ADD CONSTRAINT email_drafts_status_check CHECK (status IN
          ('pending','draft','approved','rejected','failed','sending','sent'));
        """
    )
    for t in TABLES:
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
            GRANT SELECT, INSERT, UPDATE, DELETE ON
              sender_logos, mailboxes, email_exclusions TO {APP_ROLE};
            GRANT SELECT, INSERT, UPDATE ON email_sends TO {APP_ROLE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS {t}")
    op.execute(
        """
        -- Forced row-level security would hide every tenant's rows from this update.
        ALTER TABLE email_drafts NO FORCE ROW LEVEL SECURITY;
        UPDATE email_drafts SET status = 'approved' WHERE status IN ('sending','sent');
        ALTER TABLE email_drafts FORCE ROW LEVEL SECURITY;
        ALTER TABLE email_drafts DROP CONSTRAINT email_drafts_status_check;
        ALTER TABLE email_drafts ADD CONSTRAINT email_drafts_status_check CHECK (status IN
          ('pending','draft','approved','rejected','failed'));
        """
    )

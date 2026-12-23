"""Replies: reading the mailbox, one row per reply or bounce to an email this app sent
(EF-52, EF-60, EF-61, EF-63), under row-level security.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23
"""

import os

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("WP_APP_ROLE", "wind_app")


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE mailboxes
          ADD COLUMN imap_host        text,  -- empty: replies are not read
          ADD COLUMN imap_port        integer NOT NULL DEFAULT 993,
          -- How far the mailbox was read. A UID only means something with its uidvalidity.
          ADD COLUMN sync_uid         bigint,
          ADD COLUMN sync_uidvalidity bigint,
          ADD COLUMN synced_at        timestamptz,
          ADD COLUMN sync_error       text,
          ADD COLUMN paused_reason    text;

        -- Forced row-level security would hide every tenant's rows from this update.
        ALTER TABLE mailboxes NO FORCE ROW LEVEL SECURITY;
        UPDATE mailboxes SET imap_host = 'imap.gmail.com' WHERE host = 'smtp.gmail.com';
        UPDATE mailboxes SET imap_host = 'outlook.office365.com' WHERE host = 'smtp.office365.com';
        ALTER TABLE mailboxes FORCE ROW LEVEL SECURITY;

        -- What was sent, as it was sent: the draft may change after a test.
        ALTER TABLE email_sends ADD COLUMN body text;
        CREATE INDEX email_sends_message ON email_sends (tenant_id, message_id);

        ALTER TABLE email_exclusions DROP CONSTRAINT email_exclusions_reason_check;
        ALTER TABLE email_exclusions ADD CONSTRAINT email_exclusions_reason_check
          CHECK (reason IN ('unsubscribed','manual','reply'));

        CREATE TABLE email_replies (
          id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE
                          DEFAULT current_tenant(),
          send_id         uuid NOT NULL REFERENCES email_sends(id) ON DELETE CASCADE,
          message_id      text NOT NULL,
          from_email      text NOT NULL,
          from_name       text NOT NULL DEFAULT '',
          subject         text NOT NULL DEFAULT '',
          body            text NOT NULL DEFAULT '',  -- what the person wrote, without the quote
          attachments     text[] NOT NULL DEFAULT '{}',  -- names only
          received_at     timestamptz NOT NULL,
          category        text CHECK (category IN ('interested','not_now','wrong_person',
                          'refused','unsubscribe','absent','bounce','other')),
          category_source text CHECK (category_source IN ('ai','rules','person')),
          bounce          text CHECK (bounce IN ('hard','soft','blocked')),
          handled_at      timestamptz,
          handled_by      text,
          created_at      timestamptz NOT NULL DEFAULT now(),
          UNIQUE (tenant_id, message_id)
        );
        CREATE INDEX email_replies_recent ON email_replies (tenant_id, received_at DESC);
        CREATE INDEX email_replies_send ON email_replies (send_id);
        ALTER TABLE email_replies ENABLE ROW LEVEL SECURITY;
        ALTER TABLE email_replies FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON email_replies
          USING (tenant_id = current_tenant())
          WITH CHECK (tenant_id = current_tenant());

        -- One endless job per mailbox reads it every few minutes. Workers call this to
        -- create the missing ones, whichever tenant they belong to.
        CREATE UNIQUE INDEX jobs_one_reader ON jobs (tenant_id)
          WHERE kind = 'read_replies' AND status IN ('queued','running');
        CREATE POLICY reply_scheduler ON mailboxes FOR SELECT TO CURRENT_USER USING (true);
        CREATE FUNCTION ensure_reply_readers() RETURNS void
        LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
          INSERT INTO jobs (tenant_id, kind, priority)
          SELECT tenant_id, 'read_replies', 90 FROM mailboxes WHERE imap_host IS NOT NULL
          ON CONFLICT DO NOTHING
        $$;
        REVOKE ALL ON FUNCTION ensure_reply_readers() FROM PUBLIC;
        """
    )
    op.execute(
        f"""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON email_replies TO {APP_ROLE};
            GRANT EXECUTE ON FUNCTION ensure_reply_readers() TO {APP_ROLE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS ensure_reply_readers();
        DROP POLICY IF EXISTS reply_scheduler ON mailboxes;
        DROP INDEX IF EXISTS jobs_one_reader;
        DELETE FROM jobs WHERE kind IN ('read_replies','sort_reply');
        DROP TABLE IF EXISTS email_replies;
        ALTER TABLE email_exclusions NO FORCE ROW LEVEL SECURITY;
        UPDATE email_exclusions SET reason = 'unsubscribed' WHERE reason = 'reply';
        ALTER TABLE email_exclusions FORCE ROW LEVEL SECURITY;
        ALTER TABLE email_exclusions DROP CONSTRAINT email_exclusions_reason_check;
        ALTER TABLE email_exclusions ADD CONSTRAINT email_exclusions_reason_check
          CHECK (reason IN ('unsubscribed','manual'));
        DROP INDEX IF EXISTS email_sends_message;
        ALTER TABLE email_sends DROP COLUMN body;
        ALTER TABLE mailboxes DROP COLUMN imap_host, DROP COLUMN imap_port,
          DROP COLUMN sync_uid, DROP COLUMN sync_uidvalidity, DROP COLUMN synced_at,
          DROP COLUMN sync_error, DROP COLUMN paused_reason;
        """
    )

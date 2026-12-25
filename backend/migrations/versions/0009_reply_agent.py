"""The reply agent: the next step it proposes for a reply, and follow-ups planned for a date.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE email_replies
          ADD COLUMN decision jsonb,
          ADD COLUMN follow_up_at timestamptz;
        CREATE INDEX email_replies_follow_up ON email_replies (tenant_id, follow_up_at)
          WHERE follow_up_at IS NOT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM jobs WHERE kind IN ('decide_reply', 'follow_up_reply');
        ALTER TABLE email_replies DROP COLUMN follow_up_at, DROP COLUMN decision;
        """
    )

"""Places without coordinates: a directory (Annu-Pro) lists companies it has no pin for.

Numbered 0010 because 0009 (reply agent) was being reviewed at the same time. Neither needs the
other, so both follow 0008 and `alembic upgrade heads` applies them in any order.

Revision ID: 0010
Revises: 0008
Create Date: 2026-12-29
"""

from alembic import op

revision = "0010"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE places ALTER COLUMN lat DROP NOT NULL, ALTER COLUMN lon DROP NOT NULL")


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM places WHERE lat IS NULL OR lon IS NULL;
        ALTER TABLE places ALTER COLUMN lat SET NOT NULL, ALTER COLUMN lon SET NOT NULL;
        """
    )

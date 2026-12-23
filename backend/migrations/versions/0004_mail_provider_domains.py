"""Mail providers are not company websites. Some places list "http://gmail.com" as their
website, so unrelated companies shared that domain and were taken for one another.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-23
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

PROVIDERS = (
    "gmail.com googlemail.com yahoo.com yahoo.fr hotmail.com hotmail.fr hotmail.it outlook.com "
    "outlook.fr live.com live.fr icloud.com topnet.tn planet.tn gnet.tn aol.com msn.com "
    "ymail.com protonmail.com proton.me gmx.com gmx.fr"
).split()


def upgrade() -> None:
    pattern = r"(^|\.)(" + "|".join(p.replace(".", r"\.") for p in PROVIDERS) + ")$"
    op.execute(f"UPDATE places SET domain = NULL WHERE domain ~ '{pattern}'")
    # Forced row-level security would hide every tenant's rows from this update.
    op.execute("ALTER TABLE companies NO FORCE ROW LEVEL SECURITY")
    op.execute(f"UPDATE companies SET domain = NULL WHERE domain ~ '{pattern}'")
    op.execute("ALTER TABLE companies FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    pass  # nothing depends on the removed values

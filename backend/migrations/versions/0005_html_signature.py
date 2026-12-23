"""A tenant can upload its email signature as an HTML file (EF-05).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-23
"""

import os

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

APP_ROLE = os.environ.get("WP_APP_ROLE", "wind_app")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE html_signatures (
          tenant_id  uuid PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE
                     DEFAULT current_tenant(),
          html       text NOT NULL,   -- cleaned; pictures appear as src="cid:sig0", "cid:sig1"...
          plain      text NOT NULL,   -- the same signature for the plain-text version
          images     bytea[] NOT NULL DEFAULT '{}',  -- PNG files, in the order of their cid
          warnings   text[] NOT NULL DEFAULT '{}',
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        ALTER TABLE html_signatures ENABLE ROW LEVEL SECURITY;
        ALTER TABLE html_signatures FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON html_signatures
          USING (tenant_id = current_tenant())
          WITH CHECK (tenant_id = current_tenant());
        """
    )
    op.execute(
        f"""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON html_signatures TO {APP_ROLE};
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS html_signatures")

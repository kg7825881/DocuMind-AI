"""Organizations, and the function every row-level security policy uses."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NULL when no organization is set, so policies comparing against it match nothing.
    op.execute("""
        CREATE FUNCTION app_current_tenant() RETURNS uuid
        LANGUAGE sql STABLE PARALLEL SAFE
        AS $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$
    """)
    op.execute("""
        CREATE TABLE tenants (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
            slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
            knowledge_epoch bigint NOT NULL DEFAULT 0,
            settings jsonb NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON tenants
        USING (id = app_current_tenant())
        WITH CHECK (id = app_current_tenant())
    """)
    # Creating organizations is an operator action, so services get no INSERT or DELETE.
    op.execute("GRANT SELECT ON tenants TO documind_api, documind_worker")
    op.execute("GRANT UPDATE (knowledge_epoch, settings) ON tenants TO documind_api")
    op.execute("GRANT UPDATE (knowledge_epoch) ON tenants TO documind_worker")


def downgrade() -> None:
    op.execute("DROP TABLE tenants")
    op.execute("DROP FUNCTION app_current_tenant()")

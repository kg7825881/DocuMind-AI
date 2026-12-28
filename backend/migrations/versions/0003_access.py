"""Collections, documents, and who has been granted access to them.

Documents hold only what the access rule needs. Phase 4 adds versions and files.
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE collections (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            name citext NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
            description text NOT NULL DEFAULT '' CHECK (length(description) <= 1000),
            visibility text NOT NULL DEFAULT 'restricted'
                CHECK (visibility IN ('organization', 'restricted')),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, id),
            CONSTRAINT collections_unique_name UNIQUE (tenant_id, name)
        )
    """)
    op.execute("""
        CREATE TABLE documents (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            collection_id uuid NOT NULL,
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            access_mode text NOT NULL DEFAULT 'inherit'
                CHECK (access_mode IN ('inherit', 'restricted')),
            created_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz,
            UNIQUE (tenant_id, id),
            CONSTRAINT documents_collection FOREIGN KEY (tenant_id, collection_id)
                REFERENCES collections (tenant_id, id)
        )
    """)
    op.execute("""
        CREATE INDEX documents_live ON documents (tenant_id, collection_id)
        WHERE deleted_at IS NULL
    """)
    # The composite keys make a grant across organizations impossible to store.
    for kind in ("collection", "document"):
        op.execute(f"""
            CREATE TABLE {kind}_grants (
                tenant_id uuid NOT NULL,
                {kind}_id uuid NOT NULL,
                user_id uuid NOT NULL,
                granted_by uuid NOT NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY ({kind}_id, user_id),
                FOREIGN KEY (tenant_id, {kind}_id)
                    REFERENCES {kind}s (tenant_id, id) ON DELETE CASCADE,
                FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id),
                FOREIGN KEY (tenant_id, granted_by) REFERENCES memberships (tenant_id, user_id)
            )
        """)
        op.execute(f"CREATE INDEX {kind}_grants_user ON {kind}_grants (user_id, {kind}_id)")

    for table in ("collections", "documents", "collection_grants", "document_grants"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (tenant_id = app_current_tenant())
            WITH CHECK (tenant_id = app_current_tenant())
        """)

    op.execute("GRANT SELECT, INSERT, DELETE ON collections TO documind_api")
    op.execute("GRANT UPDATE (name, description, visibility) ON collections TO documind_api")
    # Phase 4 grants INSERT and deletion together with the code that needs them.
    op.execute("GRANT SELECT ON documents TO documind_api")
    op.execute("GRANT UPDATE (title, collection_id, access_mode) ON documents TO documind_api")
    op.execute("GRANT SELECT, INSERT, DELETE ON collection_grants, document_grants TO documind_api")


def downgrade() -> None:
    op.execute("DROP TABLE document_grants, collection_grants, documents, collections")

"""Document versions, background jobs, and searchable chunks with embeddings."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE document_versions (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            document_id uuid NOT NULL,
            version_no integer NOT NULL CHECK (version_no > 0),
            status text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'processing', 'active', 'superseded', 'failed')),
            stage text CHECK (stage IN ('extracting', 'chunking', 'embedding')),
            filename text NOT NULL CHECK (length(filename) BETWEEN 1 AND 255),
            media_type text NOT NULL,
            size_bytes bigint NOT NULL CHECK (size_bytes > 0),
            sha256 bytea NOT NULL CHECK (length(sha256) = 32),
            storage_key text UNIQUE,
            chunk_count integer,
            error_code text,
            error_detail text,
            idempotency_key text CHECK (length(idempotency_key) <= 200),
            uploaded_by uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            activated_at timestamptz,
            UNIQUE (tenant_id, id),
            UNIQUE (document_id, id),
            UNIQUE (document_id, version_no),
            CONSTRAINT document_versions_idempotency UNIQUE (tenant_id, idempotency_key),
            FOREIGN KEY (tenant_id, document_id)
                REFERENCES documents (tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, uploaded_by) REFERENCES memberships (tenant_id, user_id)
        )
    """)
    # Together these make "two active versions" impossible to store, whatever the code does.
    op.execute("""
        CREATE UNIQUE INDEX document_versions_one_active ON document_versions (document_id)
        WHERE status = 'active'
    """)
    op.execute("ALTER TABLE documents ADD COLUMN active_version_id uuid")
    op.execute("ALTER TABLE documents ADD COLUMN purge_after timestamptz")
    # Deferrable, because a document and its versions refer to each other.
    op.execute("""
        ALTER TABLE documents ADD CONSTRAINT documents_active_version
        FOREIGN KEY (id, active_version_id) REFERENCES document_versions (document_id, id)
        DEFERRABLE INITIALLY DEFERRED
    """)

    # The true record of background work. Queue messages only wake a worker up.
    op.execute("""
        CREATE TABLE jobs (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL REFERENCES tenants (id),
            type text NOT NULL CHECK (type IN ('ingest', 'purge', 'erase')),
            target_id uuid NOT NULL,
            status text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
            attempt integer NOT NULL DEFAULT 0,
            run_after timestamptz NOT NULL DEFAULT now(),
            lease_expires_at timestamptz,
            last_error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CHECK ((status = 'running') = (lease_expires_at IS NOT NULL)),
            CHECK ((status IN ('done', 'failed', 'cancelled')) = (finished_at IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX jobs_one_open ON jobs (type, target_id)
        WHERE status IN ('queued', 'running')
    """)
    op.execute("""
        CREATE INDEX jobs_due ON jobs (run_after) WHERE status IN ('queued', 'running')
    """)

    op.execute("""
        CREATE TABLE chunks (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            document_id uuid NOT NULL,
            version_id uuid NOT NULL,
            ordinal integer NOT NULL,
            content text NOT NULL,
            context_header text NOT NULL,
            heading_path text[] NOT NULL,
            line_start integer,
            line_end integer,
            token_count integer NOT NULL,
            tsv tsvector NOT NULL GENERATED ALWAYS AS (
                to_tsvector('english', context_header || ' ' || content)
                || to_tsvector('simple', context_header || ' ' || content)
            ) STORED,
            UNIQUE (tenant_id, id),
            UNIQUE (version_id, ordinal),
            FOREIGN KEY (tenant_id, version_id)
                REFERENCES document_versions (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX chunks_tsv ON chunks USING gin (tsv)")
    # Vectors from different models cannot be compared, so each belongs to a profile.
    op.execute("""
        CREATE TABLE embedding_profiles (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            model text NOT NULL,
            dimensions integer NOT NULL CHECK (dimensions = 1024),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (model, dimensions)
        )
    """)
    op.execute("""
        CREATE TABLE chunk_embeddings (
            tenant_id uuid NOT NULL,
            chunk_id uuid NOT NULL,
            profile_id uuid NOT NULL REFERENCES embedding_profiles (id),
            version_id uuid NOT NULL,
            embedding halfvec(1024) NOT NULL,
            PRIMARY KEY (chunk_id, profile_id),
            FOREIGN KEY (tenant_id, chunk_id) REFERENCES chunks (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX chunk_embeddings_version ON chunk_embeddings (version_id, profile_id)")

    for table in ("document_versions", "jobs", "chunks", "chunk_embeddings"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (tenant_id = app_current_tenant())
            WITH CHECK (tenant_id = app_current_tenant())
        """)
    # Not organization data: just the names of models in use.
    op.execute("ALTER TABLE embedding_profiles ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY shared ON embedding_profiles USING (true) WITH CHECK (true)")
    # A worker must find work before it knows whose it is. Jobs hold only IDs. Doing the
    # work still happens inside that organization.
    op.execute("CREATE POLICY find_work ON jobs FOR SELECT TO documind_worker USING (true)")

    op.execute("GRANT INSERT ON documents TO documind_api")
    op.execute(
        "GRANT UPDATE (active_version_id, deleted_at, purge_after) ON documents TO documind_api"
    )
    op.execute("GRANT SELECT, INSERT ON document_versions, jobs TO documind_api")
    op.execute("""
        GRANT UPDATE (status, stage, error_code, error_detail) ON document_versions
        TO documind_api
    """)
    op.execute("""
        GRANT UPDATE (status, attempt, run_after, lease_expires_at, finished_at) ON jobs
        TO documind_api
    """)
    op.execute("GRANT SELECT ON chunks, chunk_embeddings, embedding_profiles TO documind_api")

    op.execute("GRANT SELECT, DELETE ON documents, document_versions TO documind_worker")
    op.execute("GRANT UPDATE (active_version_id) ON documents TO documind_worker")
    op.execute("""
        GRANT UPDATE (status, stage, storage_key, chunk_count, error_code, error_detail,
                      activated_at) ON document_versions TO documind_worker
    """)
    op.execute("GRANT SELECT, INSERT ON jobs TO documind_worker")
    op.execute("""
        GRANT UPDATE (status, attempt, run_after, lease_expires_at, last_error, finished_at)
        ON jobs TO documind_worker
    """)
    op.execute("GRANT SELECT, INSERT, DELETE ON chunks, chunk_embeddings TO documind_worker")
    op.execute("GRANT SELECT, INSERT ON embedding_profiles TO documind_worker")

    # Housekeeping. The policies let the worker see and delete only rows that are
    # already past their time, so a bug there cannot remove anything current.
    for table, columns, expired in (
        ("sessions", "id, expires_at", "expires_at < now()"),
        ("invites", "id, expires_at", "expires_at < now() - interval '30 days'"),
        ("audit_events", "id, created_at", "created_at < now() - interval '1 year'"),
        ("jobs", "id, finished_at", "finished_at < now() - interval '30 days'"),
    ):
        op.execute(f"GRANT SELECT ({columns}), DELETE ON {table} TO documind_worker")
        for action in ("SELECT", "DELETE"):
            op.execute(f"""
                CREATE POLICY expired_{action.lower()} ON {table} FOR {action}
                TO documind_worker USING ({expired})
            """)
        # The organization's own policy would otherwise also allow deleting current rows.
        op.execute(f"""
            CREATE POLICY only_expired ON {table} AS RESTRICTIVE FOR DELETE
            TO documind_worker USING ({expired})
        """)


def downgrade() -> None:
    for table in ("sessions", "invites", "audit_events"):
        op.execute(f"DROP POLICY expired_select ON {table}")
        op.execute(f"DROP POLICY expired_delete ON {table}")
        op.execute(f"DROP POLICY only_expired ON {table}")
        op.execute(f"REVOKE ALL ON {table} FROM documind_worker")
    op.execute("REVOKE ALL ON documents FROM documind_worker")
    op.execute("REVOKE INSERT, UPDATE (deleted_at) ON documents FROM documind_api")
    op.execute("ALTER TABLE documents DROP CONSTRAINT documents_active_version")
    op.execute("ALTER TABLE documents DROP COLUMN active_version_id, DROP COLUMN purge_after")
    op.execute("""
        DROP TABLE chunk_embeddings, embedding_profiles, chunks, jobs, document_versions
    """)

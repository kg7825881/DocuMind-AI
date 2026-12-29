"""Search functions, conversations, and the record of how each answer was made."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

# Words found in more passages than this say little about any one of them, and
# ranking all their matches would be slow.
COMMON_WORD_MATCHES = 10_000


def upgrade() -> None:
    # Reading a vector from the row itself is about five times faster than from
    # PostgreSQL's side storage, which it would choose for this size. Vectors already
    # stored stay where they are until their document is processed again.
    op.execute("ALTER TABLE chunk_embeddings ALTER COLUMN embedding SET STORAGE PLAIN")
    # Only used when someone can read very many passages. See modules/retrieval/search.py.
    op.execute("""
        CREATE INDEX chunk_embeddings_nearest ON chunk_embeddings
        USING hnsw (embedding halfvec_cosine_ops)
    """)

    # Under row-level security PostgreSQL refuses to use the keyword index, because the
    # matching operator is not marked leakproof, and scans every passage instead. This
    # function runs as the owner, who is exempt, so IT MUST LIMIT ROWS TO THE CURRENT
    # ORGANIZATION ITSELF. The versions come from the access rule.
    #
    # A match counts for more when the word is rare in the organization, and slightly
    # more when it is frequent in the passage.
    op.execute(f"""
        CREATE FUNCTION search_chunks_by_keyword(
            question text, versions uuid[], max_results integer
        ) RETURNS TABLE (chunk_id uuid, score double precision)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            WITH words AS (
                SELECT lexeme FROM unnest(to_tsvector('english', left(question, 4000)))
                UNION
                -- As written, so codes and names match exactly. Skips words like "the".
                SELECT lexeme FROM unnest(to_tsvector('simple', left(question, 4000)))
                WHERE to_tsvector('english', lexeme) <> ''::tsvector
                LIMIT 64
            ), terms AS MATERIALIZED (
                SELECT (
                    '''' || replace(replace(lexeme, '\\', '\\\\'), '''', '''''') || ''''
                )::tsquery AS term
                FROM words
            ), counted AS MATERIALIZED (
                SELECT term, (
                    SELECT count(*) FROM (
                        SELECT FROM chunks c
                        WHERE c.tsv @@ term AND c.tenant_id = app_current_tenant()
                        LIMIT {COMMON_WORD_MATCHES}
                    ) AS matching
                ) AS matches
                FROM terms
            ), total AS (
                SELECT greatest(sum(v.chunk_count), 1)::float8 AS chunks
                FROM document_versions v
                WHERE v.tenant_id = app_current_tenant() AND v.status = 'active'
            )
            SELECT c.id, sum(
                ln(1 + total.chunks / counted.matches) * (1 + ts_rank(c.tsv, counted.term, 1))
            )
            FROM counted CROSS JOIN total CROSS JOIN LATERAL (
                SELECT id, tsv FROM chunks
                WHERE tsv @@ counted.term
                    AND tenant_id = app_current_tenant()
                    AND version_id = ANY (versions)
            ) AS c
            WHERE counted.matches BETWEEN 1 AND {COMMON_WORD_MATCHES - 1}
            GROUP BY c.id
            ORDER BY 2 DESC, 1
            LIMIT max_results
        $$
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION search_chunks_by_keyword(text, uuid[], integer) FROM PUBLIC
    """)
    op.execute("""
        GRANT EXECUTE ON FUNCTION search_chunks_by_keyword(text, uuid[], integer) TO documind_api
    """)

    op.execute("""
        CREATE TABLE conversations (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            user_id uuid NOT NULL,
            title text NOT NULL DEFAULT '' CHECK (length(title) <= 200),
            -- Empty means everything the person can read.
            collection_ids uuid[] NOT NULL DEFAULT '{}',
            created_at timestamptz NOT NULL DEFAULT now(),
            last_message_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, id),
            FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id)
        )
    """)
    op.execute("CREATE INDEX conversations_owner ON conversations (tenant_id, user_id, id)")
    op.execute("""
        CREATE TABLE messages (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            conversation_id uuid NOT NULL,
            role text NOT NULL CHECK (role IN ('user', 'assistant')),
            -- The question that an answer belongs to.
            question_id uuid UNIQUE,
            content text NOT NULL,
            status text NOT NULL
                CHECK (status IN ('streaming', 'complete', 'cancelled', 'failed')),
            grounding text CHECK (grounding IN ('grounded', 'uncited', 'declined')),
            error_code text,
            -- Chosen by the client, so that a repeated request is not answered twice.
            client_message_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            -- When the text was removed because a document it cited was erased.
            erased_at timestamptz,
            UNIQUE (tenant_id, id),
            UNIQUE (conversation_id, client_message_id),
            CHECK ((role = 'assistant') = (question_id IS NOT NULL)),
            FOREIGN KEY (tenant_id, conversation_id)
                REFERENCES conversations (tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, question_id)
                REFERENCES messages (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX messages_conversation ON messages (conversation_id, id)")
    # Neither table below refers to documents with a foreign key. A row must outlive its
    # document, because "the document is gone" is what hides the answer.
    op.execute("""
        CREATE TABLE message_evidence (
            tenant_id uuid NOT NULL,
            message_id uuid NOT NULL,
            rank integer NOT NULL,
            document_id uuid NOT NULL,
            version_id uuid NOT NULL,
            score double precision,
            was_cited boolean NOT NULL,
            PRIMARY KEY (message_id, rank),
            FOREIGN KEY (tenant_id, message_id)
                REFERENCES messages (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX message_evidence_document ON message_evidence (document_id)")
    op.execute("""
        CREATE TABLE message_citations (
            tenant_id uuid NOT NULL,
            message_id uuid NOT NULL,
            marker integer NOT NULL,
            document_id uuid NOT NULL,
            version_id uuid NOT NULL,
            version_no integer NOT NULL,
            -- A copy, because the passage itself is deleted when the document changes.
            quote text NOT NULL,
            heading_path text[] NOT NULL,
            line_start integer, line_end integer,
            page_start integer, page_end integer,
            row_start integer, row_end integer,
            PRIMARY KEY (message_id, marker),
            FOREIGN KEY (tenant_id, message_id)
                REFERENCES messages (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX message_citations_document ON message_citations (document_id)")
    op.execute("""
        CREATE TABLE message_feedback (
            message_id uuid PRIMARY KEY,
            tenant_id uuid NOT NULL,
            rating text NOT NULL CHECK (rating IN ('up', 'down')),
            comment text NOT NULL DEFAULT '' CHECK (length(comment) <= 2000),
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (tenant_id, message_id)
                REFERENCES messages (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE rag_configs (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            content_hash bytea NOT NULL UNIQUE CHECK (length(content_hash) = 32),
            settings jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    # Numbers only, never content, so admins can see usage. Kept when a conversation is
    # deleted, or deleting one would also reset a person's daily budget.
    op.execute("""
        CREATE TABLE answer_runs (
            id uuid PRIMARY KEY DEFAULT uuidv7(),
            tenant_id uuid NOT NULL,
            user_id uuid NOT NULL,
            message_id uuid REFERENCES messages (id) ON DELETE SET NULL,
            config_id uuid NOT NULL REFERENCES rag_configs (id),
            created_at timestamptz NOT NULL DEFAULT now(),
            outcome text NOT NULL
                CHECK (outcome IN ('grounded', 'uncited', 'declined', 'cancelled', 'failed')),
            error_code text,
            model text,
            input_tokens integer NOT NULL,
            output_tokens integer NOT NULL,
            stage_ms jsonb NOT NULL,
            degraded text[] NOT NULL,
            invalid_citations integer NOT NULL,
            FOREIGN KEY (tenant_id, user_id) REFERENCES memberships (tenant_id, user_id)
        )
    """)
    op.execute("CREATE INDEX answer_runs_recent ON answer_runs (tenant_id, created_at)")
    op.execute("CREATE INDEX answer_runs_message ON answer_runs (message_id)")

    # Stricter than elsewhere: the database itself hides conversations from everyone but
    # their owner, admins included.
    owned = "SELECT FROM conversations c WHERE c.id = conversation_id"
    mine = {
        "conversations": "user_id = app_current_user()",
        "messages": f"EXISTS ({owned})",
        **dict.fromkeys(
            ("message_evidence", "message_citations", "message_feedback"),
            "EXISTS (SELECT FROM messages m WHERE m.id = message_id)",
        ),
        "answer_runs": "true",
    }
    for table, rule in mine.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY owner_only ON {table} TO documind_api
            USING (tenant_id = app_current_tenant() AND {rule})
            WITH CHECK (tenant_id = app_current_tenant() AND {rule})
        """)
    # The worker removes text that came from an erased document, whoever's answer it is in.
    for table in ("messages", "message_evidence", "message_citations"):
        op.execute(f"""
            CREATE POLICY erasing ON {table} TO documind_worker
            USING (tenant_id = app_current_tenant())
            WITH CHECK (tenant_id = app_current_tenant())
        """)
    op.execute("ALTER TABLE rag_configs ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY shared ON rag_configs USING (true) WITH CHECK (true)")

    op.execute("GRANT SELECT, INSERT, DELETE ON conversations TO documind_api")
    op.execute("GRANT UPDATE (title, last_message_at) ON conversations TO documind_api")
    op.execute("GRANT SELECT, INSERT ON messages TO documind_api")
    op.execute("GRANT UPDATE (content, status, grounding, error_code) ON messages TO documind_api")
    op.execute("GRANT SELECT, INSERT ON message_evidence, message_citations TO documind_api")
    op.execute("GRANT SELECT, INSERT ON message_feedback TO documind_api")
    op.execute("GRANT UPDATE (rating, comment) ON message_feedback TO documind_api")
    op.execute("GRANT SELECT, INSERT ON rag_configs, answer_runs TO documind_api")

    op.execute("GRANT SELECT (id, tenant_id, erased_at) ON messages TO documind_worker")
    op.execute("GRANT UPDATE (content, erased_at) ON messages TO documind_worker")
    op.execute("GRANT SELECT ON message_evidence TO documind_worker")
    op.execute(
        "GRANT SELECT (tenant_id, message_id, document_id) ON message_citations TO documind_worker"
    )
    op.execute("GRANT DELETE ON message_citations TO documind_worker")


def downgrade() -> None:
    op.execute("""
        DROP TABLE answer_runs, rag_configs, message_feedback, message_citations,
            message_evidence, messages, conversations
    """)
    op.execute("DROP FUNCTION search_chunks_by_keyword(text, uuid[], integer)")
    op.execute("DROP INDEX chunk_embeddings_nearest")
    op.execute("ALTER TABLE chunk_embeddings ALTER COLUMN embedding SET STORAGE EXTERNAL")

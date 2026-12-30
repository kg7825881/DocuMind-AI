"""What admins may learn from conversations: totals and comments, never text or names."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Row-level security hides conversations from everyone but their owner. These functions
    # run as the table owner, who is exempt, so THEY MUST CHECK THE CALLER THEMSELVES:
    # an active admin sees the current organization, and anyone else gets nothing.
    op.execute("""
        CREATE FUNCTION app_is_admin() RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT EXISTS (
                SELECT FROM memberships
                WHERE tenant_id = app_current_tenant() AND user_id = app_current_user()
                    AND role = 'admin' AND is_active
            )
        $$
    """)
    op.execute("""
        CREATE FUNCTION count_citing_answers(since timestamptz)
        RETURNS TABLE (document_id uuid, answers bigint)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT e.document_id, count(DISTINCT e.message_id)
            FROM message_evidence e JOIN messages m ON m.id = e.message_id
            WHERE e.tenant_id = app_current_tenant() AND app_is_admin()
                AND e.was_cited AND m.created_at >= since
            GROUP BY e.document_id
        $$
    """)
    # Without the person or the question. The rating form says that admins can read this.
    op.execute("""
        CREATE FUNCTION read_feedback(since timestamptz)
        RETURNS TABLE (rating text, comment text, grounding text, created_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$
            SELECT f.rating, f.comment, m.grounding, f.created_at
            FROM message_feedback f JOIN messages m ON m.id = f.message_id
            WHERE f.tenant_id = app_current_tenant() AND app_is_admin()
                AND f.created_at >= since
        $$
    """)
    for function in (
        "app_is_admin()",
        "count_citing_answers(timestamptz)",
        "read_feedback(timestamptz)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO documind_api")


def downgrade() -> None:
    op.execute("DROP FUNCTION read_feedback(timestamptz)")
    op.execute("DROP FUNCTION count_citing_answers(timestamptz)")
    op.execute("DROP FUNCTION app_is_admin()")

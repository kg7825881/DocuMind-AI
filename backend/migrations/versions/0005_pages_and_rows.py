"""Page and row locations, and the stored result of reading PDF and Word files."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE chunks
            ADD COLUMN page_start integer, ADD COLUMN page_end integer,
            ADD COLUMN row_start integer, ADD COLUMN row_end integer
    """)
    op.execute("""
        ALTER TABLE document_versions
            ADD COLUMN page_count integer, ADD COLUMN extracted_key text UNIQUE
    """)
    op.execute("GRANT UPDATE (page_count, extracted_key) ON document_versions TO documind_worker")


def downgrade() -> None:
    op.execute("ALTER TABLE document_versions DROP COLUMN page_count, DROP COLUMN extracted_key")
    op.execute("""
        ALTER TABLE chunks DROP COLUMN page_start, DROP COLUMN page_end,
            DROP COLUMN row_start, DROP COLUMN row_end
    """)

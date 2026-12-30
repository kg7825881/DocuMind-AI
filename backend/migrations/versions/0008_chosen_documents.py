"""Let people limit a conversation to documents they choose, and change that later."""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Added to the collections. If both are empty, everything the person can read.
    op.execute("ALTER TABLE conversations ADD COLUMN document_ids uuid[] NOT NULL DEFAULT '{}'")
    op.execute("GRANT UPDATE (collection_ids, document_ids) ON conversations TO documind_api")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (collection_ids) ON conversations FROM documind_api")
    op.execute("ALTER TABLE conversations DROP COLUMN document_ids")

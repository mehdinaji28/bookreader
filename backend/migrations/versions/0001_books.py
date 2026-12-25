"""Register content identity separately from uploaded copies."""
from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None


def upgrade():
    op.create_table("books",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("fingerprint", sa.String, nullable=False, unique=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("format", sa.String, nullable=False),
        sa.Column("opened_at", sa.DateTime, nullable=False, server_default=sa.func.current_timestamp()))
    op.create_table("uploads",
        sa.Column("doc_id", sa.String, primary_key=True),
        sa.Column("book_id", sa.Integer, sa.ForeignKey("books.id", ondelete="CASCADE"), nullable=False),
        sa.Column("extension", sa.String, nullable=False))
    op.create_index("ix_uploads_book_id", "uploads", ["book_id"])


def downgrade():
    op.drop_table("uploads")
    op.drop_table("books")

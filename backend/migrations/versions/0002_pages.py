"""Versioned extraction and independent reading markers."""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"


def upgrade():
    op.create_table("structures",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("book_id", sa.Integer, sa.ForeignKey("books.id", ondelete="CASCADE"), nullable=False),
        sa.Column("structure_version", sa.Integer, nullable=False),
        sa.Column("total_pages", sa.Integer, nullable=False),
        sa.Column("last_page", sa.Integer),
        sa.Column("last_paragraph_id", sa.String),
        sa.UniqueConstraint("book_id", "structure_version", name="uq_structure"),
        sqlite_autoincrement=True)
    op.create_table("pages",
        sa.Column("structure_id", sa.Integer, sa.ForeignKey("structures.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("page", sa.Integer, primary_key=True),
        sa.Column("indexed", sa.Boolean, nullable=False),
        sa.Column("visited", sa.Boolean, nullable=False),
        sa.CheckConstraint("page > 0", name="positive_page"))


def downgrade():
    op.drop_table("pages")
    op.drop_table("structures")

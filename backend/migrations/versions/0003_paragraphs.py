"""Logical paragraphs and ordered physical slices."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"


def upgrade():
    op.create_table("paragraphs",
        sa.Column("paragraph_id", sa.String, primary_key=True),
        sa.Column("structure_id", sa.Integer, sa.ForeignKey("structures.id", ondelete="CASCADE"), nullable=False),
        sa.Column("anchor", sa.JSON, nullable=False),
        sa.Column("content_hash", sa.String, nullable=False),
        sa.Column("text", sa.String, nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("translatable", sa.Boolean, nullable=False),
        sa.Column("table_json", sa.JSON),
        sa.UniqueConstraint("structure_id", "paragraph_id", name="uq_structure_paragraph"))
    op.create_table("paragraph_sources",
        sa.Column("paragraph_id", sa.String, primary_key=True),
        sa.Column("ordinal", sa.Integer, primary_key=True),
        sa.Column("structure_id", sa.Integer, nullable=False),
        sa.Column("page", sa.Integer, nullable=False),
        sa.Column("block", sa.Integer, nullable=False),
        sa.Column("start", sa.Integer, nullable=False),
        sa.Column("end", sa.Integer, nullable=False),
        sa.ForeignKeyConstraint(["structure_id", "paragraph_id"],
                                ["paragraphs.structure_id", "paragraphs.paragraph_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["structure_id", "page"], ["pages.structure_id", "pages.page"], ondelete="CASCADE"),
        sa.CheckConstraint('start >= 0 AND "end" > start', name="valid_offsets"))
    op.create_index("ix_page_order", "paragraph_sources", ["structure_id", "page", "block", "start"])


def downgrade():
    op.drop_table("paragraph_sources")
    op.drop_table("paragraphs")

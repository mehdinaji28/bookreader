"""Names and phrases of a book with the translation the user approved."""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"


def upgrade():
    op.create_table("terms",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("book_id", sa.Integer, sa.ForeignKey("books.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_language", sa.String, nullable=False),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("key", sa.String, nullable=False),
        sa.Column("target", sa.String, nullable=False),
        sa.Column("suggested", sa.Boolean, nullable=False),
        sa.Column("state", sa.String, nullable=False),
        sa.Column("origin", sa.String, nullable=False),
        sa.Column("count", sa.Integer),
        sa.Column("first_page", sa.Integer),
        sa.Column("example", sa.String),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.UniqueConstraint("book_id", "target_language", "key", name="uq_term"),
        sa.CheckConstraint("state IN ('candidate','approved','rejected')", name="valid_term_state"),
        sa.CheckConstraint("origin IN ('found','manual')", name="valid_origin"),
        sqlite_autoincrement=True)


def downgrade():
    op.drop_table("terms")

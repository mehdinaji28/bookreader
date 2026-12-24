"""One successful result and at most one unfinished attempt per language."""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"


def upgrade():
    op.create_table("translations",
        sa.Column("paragraph_id", sa.String, sa.ForeignKey("paragraphs.paragraph_id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("target_language", sa.String, primary_key=True),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("state", sa.String, nullable=False),
        sa.Column("text", sa.String),
        sa.Column("kind", sa.String),
        sa.Column("model", sa.String),
        sa.Column("prompt_version", sa.String),
        sa.Column("settings", sa.JSON),
        sa.Column("cells", sa.JSON),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.current_timestamp()),
        sa.Column("partial", sa.String),
        sa.Column("attempt", sa.JSON),
        sa.CheckConstraint("state IN ('queued','translating','completed','stopped','failed')", name="valid_state"),
        sa.CheckConstraint("kind IN ('raw','edited','refined')", name="valid_kind"))


def downgrade():
    op.drop_table("translations")

"""What each book is about, as the user picked it."""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"


def upgrade():
    # Plain ADD COLUMN: rebuilding the table would delete the rows that point to it.
    op.add_column("books", sa.Column("subject", sa.String))


def downgrade():
    op.drop_column("books", "subject")

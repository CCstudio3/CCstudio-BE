"""Persist draft inputs and cumulative edit instructions."""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("draft", sa.Column("context_json", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("draft", "context_json")

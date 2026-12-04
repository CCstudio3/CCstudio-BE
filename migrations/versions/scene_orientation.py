"""Persist the selected scene orientation and freeze it on each draft."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("diorama_input", "draft"):
        op.add_column(
            table,
            sa.Column("orientation", sa.String(16), nullable=False, server_default="landscape"),
        )


def downgrade():
    for table in ("draft", "diorama_input"):
        op.drop_column(table, "orientation")

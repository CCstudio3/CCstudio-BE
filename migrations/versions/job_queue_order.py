"""Replace SQLite rowid ordering with a PostgreSQL identity column."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("job", sa.Column("queue_order", sa.BigInteger(), sa.Identity(), nullable=False))
    op.create_index("ix_job_queue_order", "job", ["queue_order"], unique=True)


def downgrade():
    op.drop_index("ix_job_queue_order", table_name="job")
    op.drop_column("job", "queue_order")

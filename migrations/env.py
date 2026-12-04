"""CLI와 앱 시작이 같은 DATABASE_URL과 마이그레이션을 사용한다."""

from alembic import context

from app import models  # noqa: F401
from app.core.db import Base, engine

config = context.config


def run(connection):
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        compare_type=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    context.configure(url=str(engine.url), target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    connection = config.attributes.get("connection")
    if connection is not None:
        run(connection)
    else:
        with engine.connect() as connection:
            run(connection)

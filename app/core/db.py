"""PostgreSQL 연결과 서비스 트랜잭션."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


@contextmanager
def transaction(db: Session):
    """서비스가 정한 가장 바깥 작업 단위에서만 커밋한다."""
    depth = db.info.get("transaction_depth", 0)
    db.info["transaction_depth"] = depth + 1
    try:
        yield db
        if depth == 0:
            db.commit()
    except Exception:
        if depth == 0:
            db.rollback()
        raise
    finally:
        db.info["transaction_depth"] = depth


def transactional(fn):
    @wraps(fn)
    def wrapped(db, *args, **kwargs):
        with transaction(db):
            return fn(db, *args, **kwargs)

    return wrapped


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db(bind=engine) -> None:
    """신규 DB는 마이그레이션하고, 기존 create_all DB는 스키마 확인 후 편입한다."""
    from alembic import command
    from alembic.config import Config

    from app import models  # noqa: F401
    from migrations.versions.initial import BASELINE_COLUMNS

    project = Path(__file__).resolve().parents[2]
    config = Config(str(project / "alembic.ini"))
    with bind.begin() as connection:
        config.attributes["connection"] = connection
        inspector = inspect(connection)
        tables = set(inspector.get_table_names())
        if "alembic_version" not in tables and tables.intersection(BASELINE_COLUMNS):
            if not set(BASELINE_COLUMNS).issubset(tables) or any(
                set(expected) != {column["name"] for column in inspector.get_columns(name)}
                for name, expected in BASELINE_COLUMNS.items()
            ):
                raise RuntimeError(
                    "기존 DB 스키마가 초기 명세와 다릅니다. 백업 후 마이그레이션을 확인하세요."
                )
            command.stamp(config, "0001")
        command.upgrade(config, "head")

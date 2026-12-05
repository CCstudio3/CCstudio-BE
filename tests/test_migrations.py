from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.core.db import Base, init_db
from app.models import Session as SessionModel


def test_empty_database_migrates_to_current_models(migration_engine):
    engine = migration_engine
    init_db(engine)
    init_db(engine)
    with engine.connect() as connection:
        assert connection.scalar(text("select version_num from alembic_version")) == "0005"
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


def test_legacy_database_is_adopted_without_losing_data(migration_engine):
    engine = migration_engine
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        connection.execute(text("drop table alembic_version"))
    with Session(engine) as db:
        db.add(SessionModel(id="sess_legacy", program="paper-diorama"))
        db.commit()
    init_db(engine)
    with Session(engine) as db:
        assert db.get(SessionModel, "sess_legacy").program == "paper-diorama"
        assert db.scalar(text("select version_num from alembic_version")) == "0005"


def test_unrecognized_legacy_schema_is_left_untouched(migration_engine):
    engine = migration_engine
    with engine.begin() as connection:
        connection.execute(text('create table "session" (id text primary key)'))
        connection.execute(text("insert into session values ('keep')"))
    with pytest.raises(RuntimeError, match="스키마"):
        init_db(engine)
    with engine.connect() as connection:
        assert connection.scalar(text("select id from session")) == "keep"
        assert "alembic_version" not in inspect(connection).get_table_names()


def test_queue_identity_is_added_to_existing_jobs(migration_engine):
    engine = migration_engine
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
    with Session(engine) as db:
        db.add(SessionModel(id="sess_legacy"))
        db.commit()
        db.execute(
            text("""
            insert into job (id, session_id, kind, status, progress, created_at)
            values ('job_old', 'sess_legacy', 'draft', 'queued', 0, current_timestamp)
        """)
        )
        db.commit()
    init_db(engine)
    with engine.begin() as connection:
        first = connection.scalar(text("select queue_order from job where id = 'job_old'"))
        second = connection.scalar(
            text("""
            insert into job (id, session_id, kind, status, progress, created_at)
            values ('job_new', 'sess_legacy', 'draft', 'queued', 0, current_timestamp)
            returning queue_order
        """)
        )
        assert first > 0
        assert second > first


def test_orientation_migration_preserves_existing_inputs_and_drafts(migration_engine):
    engine = migration_engine
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0002")
    with Session(engine) as db:
        db.add(SessionModel(id="sess_old"))
        db.commit()
        db.execute(
            text("""
            insert into diorama_input (session_id, decoration, extra_request, layer_count, updated_at)
            values ('sess_old', 'keep this scenery', '', 3, current_timestamp)
        """)
        )
        db.execute(
            text("""
            insert into draft (id, session_id, no, input_hash, image_path, selected, created_at)
            values ('drf_old', 'sess_old', 1, 'old', 'keep.png', true, current_timestamp)
        """)
        )
        db.commit()
    init_db(engine)
    with engine.connect() as connection:
        assert connection.execute(
            text("select decoration, orientation from diorama_input")
        ).one() == ("keep this scenery", "landscape")
        assert connection.execute(text("select image_path, orientation from draft")).one() == (
            "keep.png",
            "landscape",
        )


def test_draft_style_migration_preserves_images_without_guessing_their_style(migration_engine):
    engine = migration_engine
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0003")
    with Session(engine) as db:
        db.add(SessionModel(id="sess_style"))
        db.commit()
    with engine.begin() as connection:
        connection.execute(
            text("""
            insert into diorama_input
                (session_id, art_style, decoration, extra_request, layer_count, updated_at)
            values ('sess_style', 'disney', '', '', 3, current_timestamp)
            """)
        )
        connection.execute(
            text("""
            insert into draft
                (id, session_id, no, input_hash, image_path, orientation, selected, created_at)
            values ('drf_style', 'sess_style', 1, 'old', 'keep.png', 'portrait', true, current_timestamp)
            """)
        )
    init_db(engine)
    with engine.connect() as connection:
        assert connection.execute(
            text("select image_path, orientation, art_style from draft")
        ).one() == ("keep.png", "portrait", None)
        assert connection.scalar(text("select context_json from draft")) is None

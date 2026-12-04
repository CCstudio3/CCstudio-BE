"""테스트 공통 설정.

환경변수를 앱 import보다 먼저 세운다. 중간에 importlib.reload로 바꾸려 들면
SQLAlchemy가 같은 테이블을 두 번 선언하고, crud와 services가 서로 다른 모델
클래스를 들게 된다. 그 길로 가지 않는다.

DB는 테스트마다 테이블을 지우고 다시 만든다. storage도 매번 비운다.
"""

import os
import shutil
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest
from dotenv import dotenv_values
from sqlalchemy import create_engine, make_url, text

_ROOT = Path(tempfile.mkdtemp(prefix="ccstudio-test-"))

# 앱 테이블을 지우는 테스트는 매 실행마다 새 PostgreSQL 스키마 안에서만 실행한다.
_BASE_URL = make_url(
    os.environ.get("TEST_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or dotenv_values(".env").get("DATABASE_URL")
    or "postgresql+psycopg://ccstudio:change-me@127.0.0.1:5432/ccstudio"
)
assert _BASE_URL.drivername == "postgresql+psycopg", "Tests require PostgreSQL / psycopg"
_SCHEMA = f"ccstudio_test_{uuid4().hex}"
_ADMIN_ENGINE = create_engine(_BASE_URL)
with _ADMIN_ENGINE.begin() as connection:
    connection.execute(text(f'CREATE SCHEMA "{_SCHEMA}"'))


def _schema_url(schema):
    return _BASE_URL.update_query_dict({"options": f"-csearch_path={schema}"})


os.environ["DATABASE_URL"] = _schema_url(_SCHEMA).render_as_string(hide_password=False)
os.environ["STORAGE_DIR"] = str(_ROOT / "storage")
os.environ["OUTPUT_DIR"] = str(_ROOT / "CCstudio")
os.environ["OPENAI_API_KEY"] = "sk-test"
os.environ["ADMIN_PASSWORD"] = "1234"
os.environ["MAX_WORKERS"] = "2"


def pytest_sessionfinish(session, exitstatus):
    from app.core.db import engine

    engine.dispose()
    assert _SCHEMA.startswith("ccstudio_test_")
    with _ADMIN_ENGINE.begin() as connection:
        connection.execute(text(f'DROP SCHEMA "{_SCHEMA}" CASCADE'))
    _ADMIN_ENGINE.dispose()


@pytest.fixture
def migration_engine():
    schema = f"ccstudio_test_{uuid4().hex}"
    with _ADMIN_ENGINE.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(_schema_url(schema))
    try:
        yield engine
    finally:
        engine.dispose()
        assert schema.startswith("ccstudio_test_")
        with _ADMIN_ENGINE.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


@pytest.fixture
def storage_root() -> Path:
    from app.core.config import settings

    return settings.storage_dir


@pytest.fixture(autouse=True)
def fake_image_moderation(monkeypatch):
    from app.services import openai_client

    monkeypatch.setattr(openai_client, "moderate_image", lambda path: False)


@pytest.fixture
def output_root() -> Path:
    from app.core.config import settings

    return settings.output_dir.expanduser()


@pytest.fixture(autouse=True)
def clean_state():
    """테이블과 파일을 매 테스트마다 새로."""
    import app.models  # noqa: F401  테이블 등록
    from app.core.config import settings
    from app.core.db import Base, engine, init_db

    assert engine.dialect.name == "postgresql"
    with engine.connect() as connection:
        assert connection.scalar(text("select current_schema()")) == _SCHEMA
    assert settings.storage_dir.resolve().is_relative_to(_ROOT.resolve())
    assert settings.output_dir.expanduser().resolve().is_relative_to(_ROOT.resolve())
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as connection:
        connection.execute(text("drop table if exists alembic_version"))
    init_db()

    for folder in (settings.storage_dir, settings.output_dir.expanduser()):
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)

    from app.core import idempotency, security
    from app.services import translate

    idempotency.clear()
    security._admin_tokens.clear()
    security._failures.clear()
    translate.clear_cache()

    yield


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def session(client):
    """세션 하나를 만들고 (sessionId, 헤더)를 돌려준다."""
    r = client.post("/api/v1/sessions")
    assert r.status_code == 201
    sid = r.json()["sessionId"]
    return sid, {"X-Session-Id": sid}


@pytest.fixture
def fake_ai(monkeypatch):
    from app.services import openai_client
    from tests.test_pipeline_e2e import FakeOpenAI

    fake = FakeOpenAI()
    for name in ("generate_draft", "split_layer", "complete", "plan_scene", "review_layer"):
        monkeypatch.setattr(openai_client, name, getattr(fake, name))
    return fake


@pytest.fixture
def paused(monkeypatch):
    from app.services import blueprint_service, draft_service, final_service

    jobs = []
    for module in (draft_service, blueprint_service, final_service):
        monkeypatch.setattr(module, "enqueue", lambda jid, fn: jobs.append((jid, fn)))
    return jobs

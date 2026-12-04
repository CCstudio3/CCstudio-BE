"""2단계 회귀 테스트. job 큐·진행률·대기 순번·실패 처리.

AI는 타지 않는다. 가짜 작업 함수로 워커만 돌린다.
"""

import time


def _wait(client, headers, job_id, want, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()
        if body["status"] in want:
            return body
        time.sleep(0.05)
    raise AssertionError(f"job stuck at {body}")


def test_job_runs_and_reports_progress(client):
    import app.core.db as db_mod
    import app.core.queue as queue_mod
    from app.crud import job as job_crud

    sid = client.post("/api/v1/sessions").json()["sessionId"]
    headers = {"X-Session-Id": sid}

    db = db_mod.SessionLocal()
    job = job_crud.create(db, sid, "draft")
    job_id = job.id
    db.commit()
    db.close()

    queued = client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()
    assert queued["status"] == "queued"
    assert queued["progress"] == 0

    def fake(jid: str) -> None:
        inner = db_mod.SessionLocal()
        try:
            for p in (20, 40, 70, 90):
                job_crud.set_progress(inner, jid, p)
            job_crud.set_succeeded(inner, jid, {"sheetCount": 2})
            inner.commit()
        finally:
            inner.close()

    queue_mod.enqueue(job_id, fake)
    done = _wait(client, headers, job_id, {"succeeded", "failed"})

    assert done["status"] == "succeeded"
    assert done["progress"] == 100
    assert done["result"] == {"sheetCount": 2}
    assert done["error"] is None


def test_failed_job_carries_the_error_code(client):
    import app.core.db as db_mod
    import app.core.queue as queue_mod
    from app.crud import job as job_crud

    sid = client.post("/api/v1/sessions").json()["sessionId"]
    headers = {"X-Session-Id": sid}

    db = db_mod.SessionLocal()
    job_id = job_crud.create(db, sid, "blueprint").id
    db.commit()
    db.close()

    def boom(jid: str) -> None:
        from app.core.errors import UpstreamFailed

        raise UpstreamFailed("upstream exploded")

    queue_mod.enqueue(job_id, boom)
    done = _wait(client, headers, job_id, {"failed"})

    assert done["error"]["code"] == "UPSTREAM_FAILED"
    assert "차감되지 않았" in done["error"]["message"]


def test_queue_position_counts_the_people_ahead(client):
    """'앞에 N명'. 큐에 넣지 않고 줄만 세워 순번 계산을 본다."""
    from datetime import datetime

    import app.core.db as db_mod
    from app.crud import job as job_crud

    sid = client.post("/api/v1/sessions").json()["sessionId"]
    headers = {"X-Session-Id": sid}

    db = db_mod.SessionLocal()
    ids = [job_crud.create(db, sid, "draft").id for _ in range(3)]
    # 생성 시각이 완전히 같아도 DB가 발급한 순번으로 구분해야 한다.
    timestamp = datetime(2026, 12, 4, 12)
    for jid in ids:
        job_crud.get(db, jid).created_at = timestamp
    db.commit()
    db.close()

    positions = [
        client.get(f"/api/v1/jobs/{jid}", headers=headers).json()["queuePosition"] for jid in ids
    ]
    assert positions == [0, 1, 2]


def test_a_job_from_another_session_is_not_visible(client):
    import app.core.db as db_mod
    from app.crud import job as job_crud

    mine = client.post("/api/v1/sessions").json()["sessionId"]
    theirs = client.post("/api/v1/sessions").json()["sessionId"]

    db = db_mod.SessionLocal()
    their_job = job_crud.create(db, theirs, "draft").id
    db.commit()
    db.close()

    r = client.get(f"/api/v1/jobs/{their_job}", headers={"X-Session-Id": mine})
    assert r.status_code == 404

"""1단계 회귀 테스트. 세션·카탈로그·입력 저장·복원·에러 포맷.

AI도 네트워크도 타지 않는다. client·session fixture는 conftest에 있다.
"""


def test_catalog_lists_four_programs_one_available(client):
    programs = client.get("/api/v1/catalog/programs").json()
    assert len(programs) == 4
    assert [p["key"] for p in programs if p["available"]] == ["paper-diorama"]


def test_catalog_options_and_notices(client):
    opts = client.get("/api/v1/catalog/diorama/options").json()
    assert [s["key"] for s in opts["artStyles"]] == ["ghibli", "disney", "realistic"]
    assert opts["layerCounts"] == [3, 4, 5]
    assert {n["key"] for n in client.get("/api/v1/catalog/notices").json()} == {
        "intro",
        "beforeBlueprint",
    }


def test_create_session_issues_quotas(session):
    sid, _ = session
    assert sid.startswith("sess_")


def test_missing_header_is_session_not_found(client, session):
    sid, _ = session
    r = client.get(f"/api/v1/sessions/{sid}")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_header_must_match_path(client, session):
    _, headers = session
    r = client.get("/api/v1/sessions/sess_someone_else", headers=headers)
    assert r.status_code == 404


def test_other_programs_are_not_available(client, session):
    sid, headers = session
    for key in ("paper-doll", "my-song", "my-video"):
        r = client.post(f"/api/v1/sessions/{sid}/program", json={"program": key}, headers=headers)
        assert r.status_code == 501
        assert r.json()["error"]["code"] == "PROGRAM_NOT_AVAILABLE"


def test_input_validation(client, session):
    sid, headers = session
    url = f"/api/v1/sessions/{sid}/diorama/input"

    bad_style = client.put(url, json={"artStyle": "pixar", "layerCount": 3}, headers=headers)
    assert bad_style.status_code == 400
    assert bad_style.json()["error"]["code"] == "INVALID_INPUT"

    bad_layer = client.put(url, json={"artStyle": "ghibli", "layerCount": 7}, headers=headers)
    assert bad_layer.status_code == 400

    too_long = client.put(
        url, json={"artStyle": "ghibli", "layerCount": 3, "decoration": "가" * 301}, headers=headers
    )
    assert too_long.status_code == 400


def test_state_survives_a_round_trip(client, session):
    """요구사항 4. 로고를 눌러 나갔다 와도 오른쪽 입력이 그대로 살아있어야 한다."""
    sid, headers = session
    client.post(
        f"/api/v1/sessions/{sid}/program", json={"program": "paper-diorama"}, headers=headers
    )
    client.post(f"/api/v1/sessions/{sid}/acknowledgements", json={"key": "intro"}, headers=headers)
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        json={
            "artStyle": "ghibli",
            "decoration": "바닥에 바다와 모래사장, 양옆에 야자수",
            "layerCount": 4,
        },
        headers=headers,
    )

    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["state"] == "drafting"
    assert state["program"] == "paper-diorama"
    assert state["acknowledged"] == {"intro": True, "beforeBlueprint": False}
    assert state["input"]["artStyle"] == "ghibli"
    assert state["input"]["layerCount"] == 4
    assert state["input"]["decoration"].startswith("바닥에 바다")
    assert state["quotas"]["draft"] == {"used": 0, "limit": 3}
    assert state["drafts"] == []
    assert state["activeJobId"] is None


def test_drafts_list_is_empty_not_an_error(client, session):
    sid, headers = session
    r = client.get(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers)
    assert r.status_code == 200
    assert r.json() == []


def test_unknown_job_is_not_found(client, session):
    _, headers = session
    assert client.get("/api/v1/jobs/job_nope", headers=headers).status_code == 404


def test_admin_requires_token(client, session):
    sid, _ = session
    r = client.post(f"/api/v1/admin/sessions/{sid}/grants", json={"kind": "draft", "amount": 1})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "ADMIN_UNAUTHORIZED"


def test_signed_url_rejects_a_bad_signature(client):
    r = client.get("/api/v1/files/whatever.png", params={"exp": 9999999999, "sig": "nope"})
    assert r.status_code == 400


def test_admin_auth_and_grant(client, session):
    """요구사항 2. 비밀번호 → 토큰 → 기회 추가. 입력 내용은 건드리지 않는다."""
    sid, headers = session
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        json={"artStyle": "disney", "layerCount": 5},
        headers=headers,
    )

    assert client.post("/api/v1/admin/auth", json={"password": "wrong"}).status_code == 401

    r = client.post("/api/v1/admin/auth", json={"password": "1234"})
    assert r.status_code == 200
    token = r.json()["adminToken"]
    assert token.startswith("adm_")

    admin = {"Authorization": f"Bearer {token}"}
    g = client.post(
        f"/api/v1/admin/sessions/{sid}/grants", json={"kind": "draft", "amount": 1}, headers=admin
    )
    assert g.status_code == 200
    assert g.json()["quotas"]["draft"] == {"used": 0, "limit": 4}

    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["input"]["artStyle"] == "disney"
    assert state["input"]["layerCount"] == 5


def test_admin_reset_issues_a_new_session(client, session):
    sid, headers = session
    token = client.post("/api/v1/admin/auth", json={"password": "1234"}).json()["adminToken"]
    admin = {"Authorization": f"Bearer {token}"}

    r = client.post(f"/api/v1/admin/sessions/{sid}/reset", headers=admin)
    assert r.status_code == 200
    new_sid = r.json()["sessionId"]
    assert new_sid != sid

    fresh = client.get(f"/api/v1/sessions/{new_sid}", headers={"X-Session-Id": new_sid}).json()
    assert fresh["state"] == "created"
    assert fresh["quotas"]["draft"] == {"used": 0, "limit": 3}

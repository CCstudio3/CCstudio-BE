"""전 구간 통합. 시안 → 선택 → 설계도 → 확정 → PDF 다운로드.

OpenAI만 가짜로 끼운다. 호출 횟수까지 세서 원가 가정이 맞는지도 확인한다.
키 없이, 인터넷 없이 돈다.
"""

import time
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

W, H = 768, 512


def _png(boxes, color=(90, 140, 70, 255), size=(W, H)) -> bytes:
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for b in boxes:
        d.rectangle(b, fill=color)
    buf = BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class FakeOpenAI:
    """레이어별로 다른 그림을 돌려준다. role에 맞는 모양을 흉내낸다."""

    def __init__(self):
        self.draft_calls = 0
        self.split_calls = 0
        self.text_calls = 0
        self.plan_calls = 0
        self.allocations = []
        self.orientations = []
        self.draft_prompts = []
        self.style_prompts = []
        self.draft_references = []
        self.layer_edit_inputs = []
        self.split_roles: list[str] = []
        self.corrections: list[str] = []
        # 규격 검사 테스트용. 첫 밑판을 일부러 규격 밖으로 그린다.
        self.bad_base_until = 0
        self.bad_back_until = 0

    def generate_draft(self, prompt, reference_path=None, orientation="landscape"):
        self.draft_calls += 1
        self.draft_prompts.append(prompt)
        self.draft_references.append(reference_path)
        self.orientations.append(orientation)
        if orientation == "portrait":
            return _png([(0, 0, 511, 767)], (240, 200, 150, 255), size=(512, 768))
        return _png([(0, 0, W - 1, H - 1)], (240, 200, 150, 255))

    def plan_scene(self, draft_path, layer_count):
        from app.services.scene_plan import ScenePlan

        self.plan_calls += 1
        return ScenePlan(
            ground="sand",
            backdrop="sky and distant sea",
            ground_boundary="horizon at 65 percent from the top",
            ground_boundary_y=0.65,
            objects=[
                {
                    "id": f"{index}-{obj}",
                    "kind": "person" if obj == 0 else "object",
                    "description": f"standing cut-out {obj} at depth {index}",
                    "layer_index": index,
                    "bounds": (
                        {"x": 0.39, "y": 0.35, "width": 0.16, "height": 0.57},
                        {"x": 0.08, "y": 0.18, "width": 0.09, "height": 0.74},
                        {"x": 0.83, "y": 0.20, "width": 0.09, "height": 0.72},
                    )[obj],
                }
                for index in range(1, layer_count)
                for obj in range(3)
            ],
        ).validate_layers(layer_count)

    def review_layer(self, draft_path, layer_path, scene, index, role="mid", edit_requests=None):
        from app.services.scene_plan import LayerReview

        return LayerReview(
            missing_ids=[],
            split_person_ids=[],
            merged_person_ids=[],
            unexpected_content=[],
            resized_ids=[],
        )

    def split_layer(
        self,
        draft_path,
        layer_index,
        layer_count,
        role,
        style_prompt,
        edit_note="",
        correction="",
        allocation="",
        orientation="landscape",
        previous_layer_path=None,
        edit_history=None,
    ):
        self.split_calls += 1
        self.split_roles.append(role)
        self.style_prompts.append(style_prompt)
        self.layer_edit_inputs.append(
            {
                "source": previous_layer_path,
                "history": list(edit_history or []),
                "note": edit_note,
                "correction": correction,
            }
        )
        self.allocations.append(allocation)
        if correction:
            self.corrections.append(correction)
        if role == "base":
            if self.bad_base_until > 0:
                self.bad_base_until -= 1
                # 밑판 자리에 야자수 한 그루. 세로로 길쭉하고 폭도 좁다.
                return _png([(330, 60, 430, H - 1)], (90, 140, 70, 255))
            # 가로로 넓고 얕은 바닥판
            return _png([(0, 340, W - 1, H - 1)], (230, 200, 140, 255))
        if role == "back":
            if self.bad_back_until > 0:
                self.bad_back_until -= 1
                return _png([(0, 0, 300, 330), (420, 0, W - 1, 330)])
            return _png([(0, 0, W - 1, 330)], (250, 180, 120, 255))
        # 가운데: 인물 하나 + 멀리 떨어진 야자수 둘
        return _png([(300, 180, 420, 470), (60, 90, 130, 470), (640, 100, 710, 470)])

    def complete(self, prompt, max_tokens=200):
        self.text_calls += 1
        return "sea and sandy beach, palm trees on both sides"


@pytest.fixture
def ctx(client, monkeypatch, output_root):
    """OpenAI만 가짜로 갈아끼운다. 그 밖에는 진짜 앱이 그대로 돈다."""
    fake = FakeOpenAI()
    import app.services.openai_client as real

    for attr in ("generate_draft", "split_layer", "complete", "plan_scene", "review_layer"):
        monkeypatch.setattr(real, attr, getattr(fake, attr))

    return client, fake, output_root


def _poll(client, headers, job_id, timeout=20.0):
    deadline = time.time() + timeout
    body = None
    while time.time() < deadline:
        body = client.get(f"/api/v1/jobs/{job_id}", headers=headers).json()
        if body["status"] in {"succeeded", "failed"}:
            return body
        time.sleep(0.05)
    raise AssertionError(f"job stuck: {body}")


def _start_session(client):
    sid = client.post("/api/v1/sessions").json()["sessionId"]
    headers = {"X-Session-Id": sid}
    client.post(
        f"/api/v1/sessions/{sid}/program", json={"program": "paper-diorama"}, headers=headers
    )
    client.post(f"/api/v1/sessions/{sid}/acknowledgements", json={"key": "intro"}, headers=headers)
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        json={
            "artStyle": "ghibli",
            "decoration": "바닥에 바다와 모래사장, 양옆에 야자수",
            "layerCount": 3,
        },
        headers=headers,
    )
    return sid, headers


def test_whole_pipeline_ends_in_a_pdf_on_disk(ctx):
    client, fake, output_root = ctx
    sid, headers = _start_session(client)

    # 1. 시안
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    )
    assert r.status_code == 202
    assert r.json()["quota"] == {"used": 1, "limit": 3}
    draft_job = _poll(client, headers, r.json()["jobId"])
    assert draft_job["status"] == "succeeded", draft_job
    draft_id = draft_job["result"]["draftId"]

    drafts = client.get(f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers).json()
    assert len(drafts) == 1
    assert drafts[0]["selected"] is True  # 첫 시안은 자동 선택

    # 2. 설계도
    client.post(f"/api/v1/sessions/{sid}/diorama/drafts/{draft_id}/select", headers=headers)
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        json={"targetLayer": None, "layerEditText": "", "acknowledged": True},
        headers=headers,
    )
    assert r.status_code == 202
    bp_job = _poll(client, headers, r.json()["jobId"])
    assert bp_job["status"] == "succeeded", bp_job

    result = bp_job["result"]
    assert result["layerCount"] == 3
    assert [layer["role"] for layer in result["layers"]] == ["mid", "mid", "back"]
    assert result["base"]["role"] == "base"
    assert all(layer["imageUrl"].startswith("/api/v1/files/") for layer in result["layers"])
    assert result["sheetCount"] >= 1
    assert result["supports"] >= 1
    bp_id = result["blueprintId"]

    # 3. 확정 → 최종 렌더
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{bp_id}/confirm",
        json={"confirmed": True},
        headers=headers,
    )
    assert r.status_code == 202
    final_job = _poll(client, headers, r.json()["jobId"])
    assert final_job["status"] == "succeeded", final_job

    meta = client.get(f"/api/v1/sessions/{sid}/diorama/final", headers=headers).json()
    assert meta["ready"] is True
    assert meta["fileName"].startswith("ccstudio_diorama_")
    assert meta["fileName"].endswith(".pdf")
    assert meta["sizeBytes"] > 1000

    # OUTPUT_DIR에 서버가 직접 써 두었다 (요구사항 18)
    saved = output_root / meta["fileName"]
    assert saved.is_file()
    assert saved.read_bytes().startswith(b"%PDF")

    # 다운로드 버튼도 같은 파일을 준다
    dl = client.get(f"/api/v1/sessions/{sid}/diorama/final/download", headers=headers)
    assert dl.status_code == 200
    assert dl.headers["content-type"] == "application/pdf"
    assert dl.content.startswith(b"%PDF")

    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["state"] == "done"

    # 호출 수: 시안 1 + 레이어 3 + 구성품 1. 최종 렌더에는 AI가 없다.
    assert fake.draft_calls == 1
    assert fake.split_calls == 4
    assert fake.split_roles == ["base", "mid", "mid", "back"]


def test_identical_input_reuses_the_draft_without_calling_ai(ctx):
    """요구사항 13. 같은 입력이면 AI를 부르지 않고 기회도 안 깎는다."""
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    first = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    _poll(client, headers, first["jobId"])
    assert fake.draft_calls == 1

    second = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    assert second["reused"] is True
    assert second["jobId"] is None
    assert second["draft"]["draftId"] == first["jobId"] or second["draft"]["no"] == 1
    assert second["quota"] == {"used": 1, "limit": 3}
    assert fake.draft_calls == 1  # 두 번째는 부르지 않았다


def test_target_layer_regeneration_calls_the_model_once(ctx):
    """레이어 하나만 고치면 이미지 호출이 N회에서 1회로 줄어야 한다."""
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    _poll(client, headers, r["jobId"])

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        json={"targetLayer": None, "layerEditText": "", "acknowledged": True},
        headers=headers,
    ).json()
    _poll(client, headers, r["jobId"])
    assert fake.split_calls == 4

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        json={"targetLayer": 1, "layerEditText": "2번 레이어 나무를 더 크게", "acknowledged": True},
        headers=headers,
    ).json()
    bp = _poll(client, headers, r["jobId"])
    assert bp["status"] == "succeeded", bp
    assert fake.split_calls == 5  # 밑판 + 레이어 3장 이후, 지정 레이어 한 장만 재생성
    assert len(bp["result"]["layers"]) == 3


def test_a_second_request_while_one_runs_is_rejected(ctx):
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    first = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    )
    assert first.status_code == 202

    second = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    )
    # 앞 작업이 아직 끝나지 않았으면 막히고, 이미 끝났으면 중복 해시로 재사용된다
    assert second.status_code in (202, 409)
    if second.status_code == 409:
        assert second.json()["error"]["code"] == "JOB_IN_PROGRESS"

    _poll(client, headers, first.json()["jobId"])


def test_quota_runs_out_after_three_different_drafts(ctx):
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    for n in range(3):
        client.put(
            f"/api/v1/sessions/{sid}/diorama/input",
            json={"artStyle": "ghibli", "decoration": f"장식 {n}", "layerCount": 3},
            headers=headers,
        )
        r = client.post(
            f"/api/v1/sessions/{sid}/diorama/drafts",
            json={"includeExtraRequest": False},
            headers=headers,
        )
        assert r.status_code == 202
        _poll(client, headers, r.json()["jobId"])

    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        json={"artStyle": "ghibli", "decoration": "네 번째", "layerCount": 3},
        headers=headers,
    )
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    )
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "QUOTA_EXCEEDED"
    assert r.json()["error"]["detail"] == {"kind": "draft", "used": 3, "limit": 3}


def test_an_upstream_failure_gives_the_chance_back(ctx, monkeypatch):
    """AI 오류로 기회를 빼앗으면 현장에서 바로 클레임이 된다."""
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    import app.services.openai_client as real

    def boom(*args, **kwargs):
        from app.core.errors import UpstreamFailed

        raise UpstreamFailed("upstream down")

    monkeypatch.setattr(real, "generate_draft", boom)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    )
    assert r.status_code == 202
    assert r.json()["quota"]["used"] == 1

    job = _poll(client, headers, r.json()["jobId"])
    assert job["status"] == "failed"
    assert job["error"]["code"] == "UPSTREAM_FAILED"

    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["quotas"]["draft"]["used"] == 0  # 되돌려 놓았다
    assert state["activeJobId"] is None


def test_the_session_locks_after_confirmation(ctx):
    """요구사항 17. finalizing 이후는 되돌리기 없다."""
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    draft = _poll(client, headers, r["jobId"])["result"]
    client.post(f"/api/v1/sessions/{sid}/diorama/drafts/{draft['draftId']}/select", headers=headers)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        json={"targetLayer": None, "layerEditText": "", "acknowledged": True},
        headers=headers,
    ).json()
    bp = _poll(client, headers, r["jobId"])["result"]

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{bp['blueprintId']}/confirm",
        json={"confirmed": True},
        headers=headers,
    ).json()
    _poll(client, headers, r["jobId"])

    locked = client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        json={"artStyle": "disney", "layerCount": 4},
        headers=headers,
    )
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "SESSION_LOCKED"


def test_blocked_words_are_rejected_before_any_ai_call(ctx):
    client, fake, _ = ctx
    sid, headers = _start_session(client)
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        json={"artStyle": "ghibli", "decoration": "누드 해변", "layerCount": 3},
        headers=headers,
    )
    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "CONTENT_REJECTED"
    assert fake.draft_calls == 0


def test_include_extra_request_false_keeps_the_text_out(ctx):
    """요구사항 13의 1차/2차 구분.

    추가 요청 문구가 저장돼 있어도 includeExtraRequest가 false면 프롬프트에
    들어가면 안 되고, 해시도 그 플래그로 계산돼야 한다. 워커가 '문구가 있으니
    포함'으로 다시 추측하면 둘 다 깨진다.
    """
    client, fake, _ = ctx
    sid, headers = _start_session(client)
    client.put(
        f"/api/v1/sessions/{sid}/diorama/input",
        json={
            "artStyle": "ghibli",
            "decoration": "바다",
            "extraRequest": "남자 쪽 옷을 파란색으로",
            "layerCount": 3,
        },
        headers=headers,
    )

    first = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    _poll(client, headers, first["jobId"])
    assert fake.draft_calls == 1
    # 추가 요청은 번역조차 하지 않았다 (꾸미기 한 건만 번역)
    assert fake.text_calls == 1

    # 같은 입력 + 같은 플래그 → 재사용. 해시가 어긋나면 여기서 터진다.
    again = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    assert again["reused"] is True
    assert fake.draft_calls == 1

    # 플래그를 켜면 다른 요청이므로 새로 만든다
    with_extra = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": True},
        headers=headers,
    ).json()
    assert with_extra["reused"] is False
    _poll(client, headers, with_extra["jobId"])
    assert fake.draft_calls == 2
    # 꾸미기는 캐시를 타고 추가 요청만 새로 번역된다
    assert fake.text_calls == 2


def test_idempotency_key_survives_a_lost_response(ctx):
    """응답이 오는 길에 끊겨 클라이언트가 재시도한 경우.

    버튼 비활성화도 JOB_IN_PROGRESS도 이 경우는 못 막는다. 같은 키면 첫 응답을
    그대로 돌려주고 기회는 한 번만 깎인다.
    """
    client, fake, _ = ctx
    sid, headers = _start_session(client)
    keyed = dict(headers, **{"Idempotency-Key": "retry-abc-123"})

    first = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=keyed,
    )
    assert first.status_code == 202
    second = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=keyed,
    )
    assert second.status_code == 202
    assert second.json() == first.json()  # 같은 jobId, 같은 quota

    state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
    assert state["quotas"]["draft"]["used"] == 1  # 두 번 깎이지 않았다

    _poll(client, headers, first.json()["jobId"])
    assert fake.draft_calls == 1


def test_a_different_key_is_a_different_request(ctx):
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    first = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=dict(headers, **{"Idempotency-Key": "key-1"}),
    )
    _poll(client, headers, first.json()["jobId"])

    second = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=dict(headers, **{"Idempotency-Key": "key-2"}),
    )
    # 키가 달라 캐시를 타지 않고, 입력이 같으니 중복 해시로 재사용된다
    assert second.json()["reused"] is True
    assert fake.draft_calls == 1


def test_idempotency_keys_do_not_leak_between_sessions(ctx):
    """태블릿 두 대가 같은 키를 쓸 수 있다. 세션이 다르면 남남이다."""
    client, fake, _ = ctx
    sid_a, headers_a = _start_session(client)
    sid_b, headers_b = _start_session(client)

    a = client.post(
        f"/api/v1/sessions/{sid_a}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=dict(headers_a, **{"Idempotency-Key": "same-key"}),
    ).json()
    _poll(client, headers_a, a["jobId"])

    b = client.post(
        f"/api/v1/sessions/{sid_b}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=dict(headers_b, **{"Idempotency-Key": "same-key"}),
    ).json()
    assert b["jobId"] != a["jobId"]
    _poll(client, headers_b, b["jobId"])
    assert fake.draft_calls == 2


def test_a_wrong_base_is_regenerated_once(ctx):
    """밑판 자리에 밑판이 왔는지 서버가 검사한다.

    역할을 지정해도 모델이 못 알아들을 수 있다. 규격에서 벗어나면 무엇이 틀렸는지
    말해주고 한 번만 다시 부른다. 이미지 호출 한 번이 그대로 돈이다.
    """
    client, fake, _ = ctx
    fake.bad_base_until = 1  # 첫 밑판만 야자수로 돌려준다
    sid, headers = _start_session(client)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    draft = _poll(client, headers, r["jobId"])["result"]
    client.post(f"/api/v1/sessions/{sid}/diorama/drafts/{draft['draftId']}/select", headers=headers)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        json={"targetLayer": None, "layerEditText": "", "acknowledged": True},
        headers=headers,
    ).json()
    bp = _poll(client, headers, r["jobId"])

    assert bp["status"] == "succeeded", bp
    # 레이어 3장 + 밑판 재생성 1회
    assert fake.split_calls == 5
    assert fake.split_roles == ["base", "base", "mid", "mid", "back"]
    assert len(fake.corrections) == 1
    assert "base panel" in fake.corrections[0].lower()
    assert [layer["role"] for layer in bp["result"]["layers"]] == ["mid", "mid", "back"]


def test_a_base_that_stays_wrong_fails_instead_of_publishing_an_invalid_design(ctx):
    client, fake, _ = ctx
    fake.bad_base_until = 99
    sid, headers = _start_session(client)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    draft = _poll(client, headers, r["jobId"])["result"]
    client.post(f"/api/v1/sessions/{sid}/diorama/drafts/{draft['draftId']}/select", headers=headers)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        json={"targetLayer": None, "layerEditText": "", "acknowledged": True},
        headers=headers,
    ).json()
    bp = _poll(client, headers, r["jobId"])

    assert bp["status"] == "failed", bp
    assert fake.split_calls == 2  # 잘못된 밑판은 한 번 재생성 후 중단한다.
    assert bp["error"]["code"] == "LAYOUT_FAILED"
    assert "밑판" in bp["error"]["message"]
    saved = client.get(f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers).json()
    assert saved == []


def test_a_good_layer_is_never_regenerated(ctx):
    """검사를 통과하면 추가 호출이 없다. 검사가 돈을 새게 하면 안 된다."""
    client, fake, _ = ctx
    sid, headers = _start_session(client)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts",
        json={"includeExtraRequest": False},
        headers=headers,
    ).json()
    draft = _poll(client, headers, r["jobId"])["result"]
    client.post(f"/api/v1/sessions/{sid}/diorama/drafts/{draft['draftId']}/select", headers=headers)

    r = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        json={"targetLayer": None, "layerEditText": "", "acknowledged": True},
        headers=headers,
    ).json()
    assert _poll(client, headers, r["jobId"])["status"] == "succeeded"
    assert fake.split_calls == 4
    assert fake.corrections == []
    back = client.get(f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers).json()[0][
        "layers"
    ][-1]
    assert back["hasWings"] is True
    assert back["needsSupport"] is False


@pytest.mark.parametrize("bad_attempts", [1, 99])
def test_only_a_valid_background_can_become_the_winged_backdrop(ctx, bad_attempts):
    client, fake, _ = ctx
    fake.bad_back_until = bad_attempts
    sid, headers = _start_session(client)
    draft_job = client.post(
        f"/api/v1/sessions/{sid}/diorama/drafts", headers=headers, json={}
    ).json()
    assert _poll(client, headers, draft_job["jobId"])["status"] == "succeeded"
    created = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints",
        headers=headers,
        json={"acknowledged": True},
    ).json()
    job = _poll(client, headers, created["jobId"])
    assert fake.split_roles == ["base", "mid", "mid", "back", "back"]
    assert len(fake.corrections) == 1
    if bad_attempts == 1:
        assert job["status"] == "succeeded", job
        assert job["result"]["layers"][-1]["hasWings"] is True
        assert job["result"]["layers"][-1]["warnings"] == []
    else:
        assert job["status"] == "failed", job
        assert job["error"]["code"] == "LAYOUT_FAILED"
        state = client.get(f"/api/v1/sessions/{sid}", headers=headers).json()
        assert state["quotas"]["blueprint"]["used"] == 0
        assert state["activeJobId"] is None
        assert state["blueprints"] == []
        assert (
            client.get(f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers).json() == []
        )

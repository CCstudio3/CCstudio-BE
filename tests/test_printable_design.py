from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from app.core.queue import _run
from app.papercraft import validate
from app.papercraft.contour import with_tab
from app.papercraft.layout import Piece, plan
from app.papercraft.measure import crop_pieces
from app.papercraft.render import Dashed, Glue, Picture, build_drawing, svgs_to_pdf, to_svg
from app.papercraft.tabs import tab_height_for
from app.services import openai_client, pipeline
from app.services.scene_plan import LayerReview
from tests.test_pipeline_e2e import _start_session
from tests.test_regressions import generate, ready_blueprint


def illustrated_scene(folder: Path):
    """인물·고양이·화분·독립 거울로 인쇄용 회귀 예제를 만든다. AI 호출은 없다."""
    folder.mkdir(parents=True, exist_ok=True)
    specs = [
        (91.5, 39.2, "base"),
        (30, 86, "person"),
        (32, 90, "tree"),
        (15, 21, "cat"),
        (23, 63, "plant"),
        (38, 85, "mirror"),
        (81, 100, "back"),
    ]
    pieces, images = [], {}
    for number, (width, height, kind) in enumerate(specs, 1):
        w, h = round(width * 5), round(height * 5)
        image = Image.new("RGBA", (w, h))
        d = ImageDraw.Draw(image)
        if kind == "base":
            d.rectangle((0, 0, w - 1, h - 1), fill="#bb987a")
        elif kind == "back":
            d.rectangle((0, 0, w - 1, h - 1), fill="#eddcc4")
            d.rectangle((15, 20, w // 2, h // 3), fill="#8b6b49")
            for x in (23, w // 4 + 3):
                for y in (28, h // 6 + 8):
                    d.rectangle((x, y, x + w // 5 - 6, y + h // 8), fill="#b9dbe0")
        elif kind == "mirror":
            d.rounded_rectangle((2, 2, w - 3, h - 1), radius=w // 2, fill="#a97c48")
            d.rounded_rectangle((12, 12, w - 13, h - 12), radius=w // 2, fill="#b7c8c7")
        elif kind == "person":
            d.ellipse((w * 0.32, 0, w * 0.68, h * 0.15), fill="#d3a98b")
            d.polygon(
                [
                    (w * 0.33, h * 0.12),
                    (w * 0.67, h * 0.12),
                    (w * 0.95, h * 0.68),
                    (w * 0.05, h * 0.68),
                ],
                fill="#34313a",
            )
            for x in (0.28, 0.54):
                d.rectangle((w * x, h * 0.6, w * (x + 0.18), h - 1), fill="#51494b")
        elif kind == "cat":
            d.ellipse((w * 0.15, h * 0.25, w * 0.85, h - 1), fill="#edc798")
            d.polygon(
                [
                    (w * 0.2, h * 0.4),
                    (w * 0.15, 0),
                    (w * 0.45, h * 0.1),
                    (w * 0.75, 0),
                    (w * 0.8, h * 0.4),
                ],
                fill="#edc798",
            )
        else:
            d.rectangle((w * 0.46, h * 0.15, w * 0.55, h * 0.83), fill="#71643d")
            d.ellipse((0, 0, w - 1, h * 0.65), fill="#72915a")
            if kind == "tree":
                for x, y in ((0.25, 0.2), (0.6, 0.3), (0.45, 0.46)):
                    d.ellipse((w * x, h * y, w * (x + 0.18), h * (y + 0.07)), fill="#e3a34d")
            d.polygon(
                [(w * 0.15, h * 0.7), (w * 0.85, h * 0.7), (w * 0.72, h - 1), (w * 0.28, h - 1)],
                fill="#b38c65",
            )
        path = folder / f"{kind}.png"
        image.save(path)
        role = kind if kind in {"base", "back"} else "mid"
        pieces.append(
            Piece(
                number,
                0 if role == "base" else 1,
                width,
                height,
                role=role,
                label=str(number),
                object_kind="person" if kind == "person" else "object",
            )
        )
        images[f"piece-{number}"] = str(path)
    return pieces, images


def test_grouped_small_design_keeps_all_four_supports_and_tabs(tmp_path):
    pieces, images = illustrated_scene(tmp_path)
    sheet = plan(pieces)
    assert 1 <= sheet.sheets <= 3
    assert len(sheet.supports) == 4
    assert not sheet.leftover
    prims = [prim for index in range(sheet.sheets) for prim in build_drawing(sheet, index, images)]
    assert len([p for p in prims if isinstance(p, Glue)]) >= 12
    svg = to_svg(prims)
    assert "data:image/png;base64," in svg and "file:" not in svg
    assert " 풀칠" in svg and "S2" in svg
    svgs_to_pdf(sheet, tmp_path / "complete.pdf", images)


def test_small_cat_has_a_short_visible_tab_without_squashing_the_art(tmp_path):
    pieces, images = illustrated_scene(tmp_path)
    cat = pieces[3]
    sheet = plan([cat])
    prims = build_drawing(sheet, 0, images)
    glue = next(p for p in prims if isinstance(p, Glue))
    picture = next(p for p in prims if isinstance(p, Picture))
    fold = next(p for p in prims if isinstance(p, Dashed))
    assert glue.height == tab_height_for(21) == 8
    assert picture.height == 21
    assert fold.y1 == pytest.approx(picture.y + picture.height)


def test_tab_union_never_discards_the_right_or_upper_outline():
    original = [(0, 0), (30, 0), (27, 20), (20, 30), (15, 40), (10, 30), (2, 20), (0, 0)]
    cut, _fold = with_tab(original, 8)
    original_mask = Image.new("L", (160, 210))
    cut_mask = Image.new("L", original_mask.size)
    ImageDraw.Draw(original_mask).polygon(
        [(round(x * 4), round(y * 4)) for x, y in original], fill=255
    )
    ImageDraw.Draw(cut_mask).polygon([(round(x * 4), round(y * 4)) for x, y in cut], fill=255)
    cut_mask = cut_mask.filter(ImageFilter.MaxFilter(3))
    assert ImageChops.subtract(original_mask, cut_mask).getbbox() is None
    assert max(x for x, y in cut) == 30


def test_crop_keeps_both_halves_when_resizing_connects_a_tiny_gap(tmp_path):
    image = Image.new("RGBA", (1024, 512))
    d = ImageDraw.Draw(image)
    d.rectangle((50, 50, 499, 450), fill="red")
    d.rectangle((501, 50, 950, 450), fill="red")
    path = tmp_path / "thin-gap.png"
    image.save(path)
    pieces = crop_pieces(str(path), str(tmp_path / "pieces"), "L")
    assert len(pieces) == 1
    with Image.open(pieces[0]["crop_path"]) as result:
        assert result.width >= 900
        assert result.getpixel((result.width - 10, result.height // 2))[3] == 255


def test_base_and_back_are_cut_at_exactly_the_same_boundary(storage_root):
    for role in ("base", "back"):
        Image.new("RGBA", (100, 100), "brown").save(storage_root / f"{role}.png")
        pipeline.trim_surface(f"{role}.png", role, 0.7)
    with (
        Image.open(storage_root / "base.png") as base,
        Image.open(storage_root / "back.png") as back,
    ):
        assert base.getchannel("A").getbbox() == (0, 70, 100, 100)
        assert back.getchannel("A").getbbox() == (0, 0, 100, 70)


def test_a_standing_subject_cut_at_the_canvas_edge_is_blocked(tmp_path):
    image = Image.new("RGBA", (512, 512))
    ImageDraw.Draw(image).rectangle((350, 50, 511, 450), fill="orange")
    path = tmp_path / "clipped-cat.png"
    image.save(path)
    shape = validate.inspect(str(path), role="mid")
    problems = validate.check_layer("mid", [{"widthMm": 30, "heightMm": 70}], shape)
    assert "CLIPPED_SUBJECT" in validate.codes(validate.blocking(problems))


def test_standing_layer_count_and_print_preview_contract(client, fake_ai, paused):
    sid, headers, bp = ready_blueprint(client, paused)
    assert bp["layerCount"] == 3
    assert len(bp["layers"]) == 3
    assert [layer["index"] for layer in bp["layers"]] == [0, 1, 2]
    assert all(layer["role"] != "base" for layer in bp["layers"])
    assert bp["base"]["role"] == "base" and bp["base"]["index"] == -1
    assert len(bp["sheetPreviewUrls"]) == bp["sheetCount"]
    sheets = []
    for url in bp["sheetPreviewUrls"]:
        response = client.get(url)
        assert response.status_code == 200
        assert 'id="glue"' in response.text
        assert 'fill="url(#glue)"' in response.text
        assert "file:" not in response.text
        sheets.append(response.text)
    assert any(" 풀칠" in sheet for sheet in sheets)


@pytest.mark.parametrize("persistent", [False, True])
def test_a_mirror_left_in_the_backdrop_is_retried_or_rejected(
    client, fake_ai, paused, monkeypatch, persistent
):
    calls = []

    def review(*args, **kwargs):
        if kwargs.get("role") == "back":
            calls.append(1)
            if persistent or len(calls) == 1:
                return LayerReview(
                    missing_ids=[],
                    split_person_ids=[],
                    merged_person_ids=[],
                    unexpected_content=["Standing mirror remains painted on the wall"],
                    resized_ids=[],
                )
        return fake_ai.review_layer(*args, **kwargs)

    monkeypatch.setattr(openai_client, "review_layer", review)
    sid, headers = _start_session(client)
    generate(client, sid, headers, paused, "drafts")
    request = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers, json={"acknowledged": True}
    )
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{request.json()['jobId']}", headers=headers).json()
    assert job["status"] == ("failed" if persistent else "succeeded")
    assert len(calls) == 2
    if persistent:
        assert "Standing mirror remains painted on the wall" in job["error"]["message"]

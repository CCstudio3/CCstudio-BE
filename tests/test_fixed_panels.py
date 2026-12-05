from io import BytesIO

import pytest
from PIL import Image, ImageChops, ImageDraw

from app.core.queue import _run
from app.papercraft.constants import (
    BACK_WING_DEPTH,
    MM_PER_INCH,
    PANEL_DPI,
    PIECE_TAB_HEIGHT,
    panel_dimensions,
)
from app.papercraft.layout import plan
from app.papercraft.render import Picture, build_drawing
from app.services import pipeline
from tests.test_pipeline_e2e import _start_session
from tests.test_regressions import generate


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
@pytest.mark.parametrize("role", ["base", "back"])
def test_panels_have_fixed_mm_and_300dpi_pixels_regardless_of_generated_bounds(
    storage_root, orientation, role
):
    image = Image.new("RGBA", (800, 600))
    ImageDraw.Draw(image).rectangle((15, 120, 785, 550), fill="tan")
    image.save(storage_root / "source.png")
    pieces = pipeline.measure_layer(
        "source.png", "sess_test", "bp_test", 0, role=role, orientation=orientation
    )
    width, height = panel_dimensions(role, orientation)
    assert len(pieces) == 1
    assert (pieces[0]["widthMm"], pieces[0]["heightMm"]) == (width, height)
    with Image.open(pipeline.storage_path(pieces[0]["cropPath"])) as result:
        assert result.size == (
            round(width * PANEL_DPI / MM_PER_INCH),
            round(height * PANEL_DPI / MM_PER_INCH),
        )
        assert result.info["dpi"][0] == pytest.approx(PANEL_DPI, abs=0.1)
        assert result.getchannel("A").getbbox() == (0, 0, *result.size)


def test_backdrop_fitting_preserves_image_proportions_and_bottom_edge(storage_root):
    image = Image.new("RGBA", (800, 400), "tan")
    draw = ImageDraw.Draw(image)
    draw.ellipse((360, 160, 440, 240), fill="red")
    draw.rectangle((0, 385, 799, 399), fill="green")
    image.save(storage_root / "back.png")
    piece = pipeline.measure_layer("back.png", "sess_test", "bp_test", 3, role="back")[0]
    with Image.open(pipeline.storage_path(piece["cropPath"])) as result:
        mask = ImageChops.multiply(
            result.getchannel("R").point(lambda value: 255 if value > 240 else 0),
            result.getchannel("G").point(lambda value: 255 if value < 20 else 0),
        )
        left, top, right, bottom = mask.getbbox()
        assert (right - left) / (bottom - top) == pytest.approx(1, abs=0.015)
        assert result.getpixel((result.width // 2, result.height - 1))[:3] == (0, 128, 0)


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
def test_blueprint_previews_and_final_pdf_use_the_same_fixed_panel_sizes(
    client, fake_ai, paused, orientation
):
    sid, headers = _start_session(client)
    client.patch(
        f"/api/v1/sessions/{sid}/diorama/orientation",
        headers=headers,
        json={"orientation": orientation},
    )
    generate(client, sid, headers, paused, "drafts")
    blueprint = generate(client, sid, headers, paused, "blueprints")
    for spec in (blueprint["base"], blueprint["layers"][-1]):
        expected = panel_dimensions(spec["role"], orientation)
        assert (spec["widthMm"], spec["heightMm"]) == expected
        assert "\\" not in spec["imageUrl"]
        response = client.get(spec["imageUrl"])
        assert response.status_code == 200
        with Image.open(BytesIO(response.content)) as image:
            assert image.width / image.height == pytest.approx(expected[0] / expected[1], rel=0.002)
    from app.core.db import SessionLocal

    with SessionLocal() as db:
        pieces, images = pipeline.pieces_from_layers(
            pipeline.layer_dicts(db, blueprint["blueprintId"])
        )
    sheet = plan(pieces)
    drawings = [
        prim for index in range(sheet.sheets) for prim in build_drawing(sheet, index, images)
    ]
    for role in ("base", "back"):
        piece = next(piece for piece in pieces if piece.role == role)
        picture = next(
            prim
            for prim in drawings
            if isinstance(prim, Picture) and prim.path == images[f"piece-{piece.no}"]
        )
        assert (picture.width, picture.height) == pytest.approx(panel_dimensions(role, orientation))
        placed = next(p for p in sheet.placements if p.item_id == f"piece-{piece.no}")
        if role == "back":
            assert placed.width == pytest.approx(piece.width_mm + 2 * BACK_WING_DEPTH)
            assert placed.height == pytest.approx(piece.height_mm + PIECE_TAB_HEIGHT)
    request = client.post(
        f"/api/v1/sessions/{sid}/diorama/blueprints/{blueprint['blueprintId']}/confirm",
        headers=headers,
        json={"confirmed": True},
    )
    _run(*paused[-1])
    job = client.get(f"/api/v1/jobs/{request.json()['jobId']}", headers=headers).json()
    assert job["status"] == "succeeded", job

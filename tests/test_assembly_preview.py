from xml.etree import ElementTree as ET

import pytest

from app.core.db import SessionLocal
from app.services import pipeline
from tests.test_regressions import ready_blueprint

NS = "{http://www.w3.org/2000/svg}"


def test_assembly_views_use_each_print_piece_at_its_measured_size(client, fake_ai, paused):
    sid, headers, blueprint = ready_blueprint(client, paused)
    with SessionLocal() as db:
        layers = pipeline.layer_dicts(db, blueprint["blueprintId"])
    expected = [
        (layer, piece)
        for layer in sorted(layers, key=lambda layer: (layer["role"] != "base", -layer["index"]))
        for piece in layer["pieces"]
    ]
    views = []
    for key in ("assembledPreviewUrl", "explodedPreviewUrl"):
        response = client.get(blueprint[key])
        assert response.status_code == 200
        images = ET.fromstring(response.text).findall(f"{NS}image")
        assert len(images) == len(expected)
        for image, (layer, piece) in zip(images, expected, strict=True):
            assert float(image.attrib["width"]) == pytest.approx(piece["widthMm"], abs=0.001)
            assert float(image.attrib["height"]) == pytest.approx(piece["heightMm"], abs=0.001)
            assert image.attrib["data-role"] == layer["role"]
            assert image.attrib["href"].startswith("data:image/png;base64,")
        views.append(images)
    # Exploding moves middle layers in depth, without resizing their artwork.
    for assembled, exploded in zip(*views, strict=True):
        same_plane = assembled.attrib["data-role"] in {"base", "back"}
        assert (assembled.attrib["transform"] == exploded.attrib["transform"]) == same_plane
    listed = client.get(f"/api/v1/sessions/{sid}/diorama/blueprints", headers=headers).json()
    assert listed[0]["assembledPreviewUrl"] == blueprint["assembledPreviewUrl"]

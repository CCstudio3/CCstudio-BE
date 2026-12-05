from copy import deepcopy

import pytest

from app.services.reference_size import scale_pieces
from app.services.scene_plan import ObservedObject, ScenePlan


def _scene():
    return ScenePlan(
        ground="floor",
        backdrop="wall",
        ground_boundary="wall meets floor at 80 percent",
        ground_boundary_y=0.8,
        objects=[
            {
                "id": "person",
                "kind": "person",
                "description": "person",
                "layer_index": 1,
                "bounds": {"x": 0.2, "y": 0.1, "width": 0.2, "height": 0.4},
            },
            {
                "id": "plant",
                "kind": "object",
                "description": "plant",
                "layer_index": 2,
                "bounds": {"x": 0.65, "y": 0.4, "width": 0.1, "height": 0.2},
            },
        ],
    ).validate_layers(3)


def _piece(x, y, width, height):
    return {
        "widthMm": width * 200,
        "heightMm": height * 200,
        "xMm": x * 200,
        "yMm": y * 200,
        "cropPath": "piece.png",
        "sourceBounds": {"x": x, "y": y, "width": width, "height": height},
    }


def test_reference_ratio_survives_independent_ai_enlargement_and_shrinking():
    scene = _scene()
    raw_person, raw_plant = _piece(0.1, 0.1, 0.4, 0.8), _piece(0.65, 0.4, 0.05, 0.1)
    person = scale_pieces([raw_person], scene, 1, (1000, 1000))[0]
    plant = scale_pieces([raw_plant], scene, 2, (1000, 1000))[0]
    assert person["heightMm"] / plant["heightMm"] == pytest.approx(2, rel=0.002)
    assert person["widthMm"] / plant["widthMm"] == pytest.approx(2, rel=0.002)
    assert person["heightMm"] == pytest.approx(65.07, abs=0.02)
    assert raw_person["heightMm"] == 160  # input and source mask are not mutated


@pytest.mark.parametrize("orientation", ["landscape", "portrait"])
def test_cutout_aspect_ratio_is_never_stretched(orientation):
    piece = _piece(0.2, 0.1, 0.15, 0.5)
    fitted = scale_pieces([piece], _scene(), 1, (1000, 1000), orientation)[0]
    assert fitted["widthMm"] / fitted["heightMm"] == pytest.approx(0.3, abs=0.001)


def test_colour_edits_cannot_silently_change_a_saved_physical_size():
    original = scale_pieces([_piece(0.2, 0.1, 0.2, 0.4)], _scene(), 1, (1000, 1000))
    drifted = scale_pieces(
        [_piece(0.1, 0.1, 0.4, 0.8)], _scene(), 1, (1000, 1000), previous=original
    )
    assert (drifted[0]["widthMm"], drifted[0]["heightMm"]) == (
        original[0]["widthMm"],
        original[0]["heightMm"],
    )


def test_authorised_resizing_persists_through_a_later_unrelated_edit():
    original = scale_pieces([_piece(0.2, 0.1, 0.2, 0.4)], _scene(), 1, (1000, 1000))
    larger = scale_pieces(
        [_piece(0.15, 0.1, 0.3, 0.6)],
        _scene(),
        1,
        (1000, 1000),
        previous=original,
        resized_ids=["person"],
    )
    assert larger[0]["heightMm"] == pytest.approx(original[0]["heightMm"] * 1.5, abs=0.02)
    unrelated = scale_pieces(
        [_piece(0.2, 0.1, 0.2, 0.4)], _scene(), 1, (1000, 1000), previous=larger
    )
    assert unrelated[0]["heightMm"] == larger[0]["heightMm"]


def test_a_group_fallback_keeps_all_cutouts_when_semantic_and_pixel_counts_differ():
    scene = _scene()
    scene.objects[1].layer_index = 1
    raw = [_piece(0.2, 0.1, 0.2, 0.4)]
    result = scale_pieces(raw, scene, 1, (1000, 1000))
    assert len(result) == 1
    assert result[0]["sizeBasis"] == "reference-group"
    assert result[0]["cropPath"] == "piece.png"


def test_subject_order_does_not_decide_identity_when_applying_reference_sizes():
    scene = _scene()
    scene.objects[1].layer_index = 1
    raw = [_piece(0.65, 0.4, 0.05, 0.1), _piece(0.1, 0.1, 0.4, 0.8)]
    copy = deepcopy(raw)
    result = scale_pieces(raw, scene, 1, (1000, 1000))
    assert [piece["objectId"] for piece in result] == ["plant", "person"]
    assert raw == copy


def test_moved_cutouts_get_their_own_reference_size_from_observed_identity():
    scene = _scene()
    scene.objects[1].layer_index = 1
    # Swap the output locations. Old location matching assigns the person's
    # large target to the small plant and the plant's tiny target to the person.
    person = _piece(0.65, 0.4, 0.1, 0.2)
    plant = _piece(0.2, 0.1, 0.2, 0.4)
    observations = [
        ObservedObject(id="person", bounds=person["sourceBounds"]),
        ObservedObject(id="plant", bounds=plant["sourceBounds"]),
    ]
    result = scale_pieces([person, plant], scene, 1, (1000, 1000), observed_objects=observations)
    assert [p["objectId"] for p in result] == ["person", "plant"]
    assert result[0]["heightMm"] / result[1]["heightMm"] == pytest.approx(2, rel=0.002)
    assert result[0]["targetSizeMm"]["height"] > result[1]["targetSizeMm"]["height"]


def test_ambiguous_or_merged_observations_never_fall_back_to_guessed_sizes():
    from app.papercraft.layout import LayoutError

    scene = _scene()
    scene.objects[1].layer_index = 1
    with pytest.raises(LayoutError):
        scale_pieces(
            [_piece(0.1, 0.1, 0.6, 0.7)],
            scene,
            1,
            (1000, 1000),
            observed_objects=[ObservedObject(id="person", bounds=scene.objects[0].bounds)],
        )


def test_generated_mask_size_drift_is_corrected_before_storing_print_sizes(
    client, fake_ai, paused, monkeypatch
):
    from app.core.db import SessionLocal
    from app.services import openai_client, pipeline
    from tests.test_pipeline_e2e import _png, _start_session
    from tests.test_regressions import generate

    def blueprint_pieces():
        sid, headers = _start_session(client)
        generate(client, sid, headers, paused, "drafts")
        result = generate(client, sid, headers, paused, "blueprints")
        with SessionLocal() as db:
            return {
                piece["objectId"]: piece
                for layer in pipeline.layer_dicts(db, result["blueprintId"])
                if layer["role"] == "mid"
                for piece in layer["pieces"]
            }

    split = fake_ai.split_layer
    factor = 1

    def subjects(**kwargs):
        if kwargs["role"] != "mid":
            return split(**kwargs)
        # Even pixel dimensions keep exactly the same silhouette aspect ratio
        # when halved, separating reference-size correction from pixel rounding.
        boxes = [(300, 180, 120, 288), (60, 90, 72, 380), (640, 100, 72, 372)]
        scaled = []
        for x, y, width, height in boxes:
            left, top = round(x + width * (1 - factor) / 2), round(y + height * (1 - factor) / 2)
            scaled.append((left, top, left + width * factor - 1, top + height * factor - 1))
        return _png(scaled)

    monkeypatch.setattr(openai_client, "split_layer", subjects)
    original = blueprint_pieces()
    factor = 0.5
    shrunk = blueprint_pieces()
    assert shrunk.keys() == original.keys()
    for object_id, piece in shrunk.items():
        before = original[object_id]
        assert piece["sourceBounds"]["height"] < before["sourceBounds"]["height"] * 0.6
        assert piece["widthMm"] == pytest.approx(before["widthMm"], rel=0.02)
        assert piece["heightMm"] == pytest.approx(before["heightMm"], rel=0.02)

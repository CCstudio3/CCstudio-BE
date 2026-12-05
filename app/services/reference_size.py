"""Convert frozen draft proportions to print sizes without stretching cut-outs."""

from copy import deepcopy
from math import log

from app.papercraft.constants import scene_dimensions
from app.services.scene_plan import ScenePlan

# The generated canvas has no reliable physical scale yet. Keep small subjects
# until reference sizing; only remove very small pixel noise at this stage.
REFERENCE_MASK_MIN_MM = 1.0


def _union(boxes):
    x, y = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
    right = max(b["x"] + b["width"] for b in boxes)
    bottom = max(b["y"] + b["height"] for b in boxes)
    return {"x": x, "y": y, "width": right - x, "height": bottom - y}


def _scene_scale(scene, canvas, orientation):
    """Use the backdrop's cover scale, limited once for ALL reference objects."""
    width, height, _base = scene_dimensions(orientation)
    sw, sh = canvas
    scale = max(width / sw, height / (sh * scene.ground_boundary_y))
    return min(
        scale,
        width / max(obj.bounds.width * sw for obj in scene.objects),
        height / max(obj.bounds.height * sh for obj in scene.objects),
    )


def _fit(piece, width, height):
    factor = min(width / piece["widthMm"], height / piece["heightMm"])
    piece["widthMm"] = round(piece["widthMm"] * factor, 2)
    piece["heightMm"] = round(piece["heightMm"] * factor, 2)


def scale_pieces(
    pieces: list[dict],
    scene: ScenePlan,
    index: int,
    canvas: tuple[int, int],
    orientation: str = "landscape",
    previous: list[dict] | None = None,
    resized_ids: list[str] | None = None,
) -> list[dict]:
    """Correct AI scale drift. Only explicitly authorised resizing changes saved sizes.

    Visual estimates are approximate. If assembly count differs, fit the whole
    depth group rather than inventing a one-to-one identity or dropping pieces.
    """
    if not pieces:
        return pieces
    result = deepcopy(pieces)
    objects = scene.assigned(index)
    sw, sh = canvas
    scale = _scene_scale(scene, canvas, orientation)
    previous_by_id = {p["objectId"]: p for p in previous or [] if p.get("objectId")}
    resized = set(resized_ids or [])

    if len(result) != len(objects):
        reference = _union([o.bounds.model_dump() for o in objects])
        source = _union([p["sourceBounds"] for p in result])
        # A common group scale preserves relative sizes when semantic units and
        # pixel components differ; component count alone is not a failure.
        factors = []
        for piece in result:
            box = piece["sourceBounds"]
            factors.append(
                (
                    piece["widthMm"] / box["width"],
                    piece["heightMm"] / box["height"],
                )
            )
        old_x, old_y = factors[0]
        target_w, target_h = reference["width"] * sw * scale, reference["height"] * sh * scale
        if previous and not resized:
            old = _union(
                [
                    {
                        "x": p["xMm"],
                        "y": p["yMm"],
                        "width": p["widthMm"],
                        "height": p["heightMm"],
                    }
                    for p in previous
                ]
            )
            target_w, target_h = old["width"], old["height"]
        elif resized:
            target_w, target_h = source["width"] * sw * scale, source["height"] * sh * scale
        factor = min(target_w / (source["width"] * old_x), target_h / (source["height"] * old_y))
        for piece in result:
            box = piece["sourceBounds"]
            piece.update(
                widthMm=round(piece["widthMm"] * factor, 2),
                heightMm=round(piece["heightMm"] * factor, 2),
                xMm=round((box["x"] - source["x"]) * old_x * factor, 2),
                yMm=round((box["y"] - source["y"]) * old_y * factor, 2),
                sizeBasis="reference-group",
            )
        return result

    # Match by preserved canvas positions and aspect ratios, not AI output size.
    # Decide the clearest pairs first so nearby small props do not steal a person.
    pairs = []
    for i, piece in enumerate(result):
        box = piece["sourceBounds"]
        for j, obj in enumerate(objects):
            ref = obj.bounds
            distance = (box["x"] + box["width"] / 2 - ref.x - ref.width / 2) ** 2 + (
                box["y"] + box["height"] / 2 - ref.y - ref.height / 2
            ) ** 2
            aspect = log((box["width"] / box["height"]) / (ref.width / ref.height))
            pairs.append((distance + 0.01 * aspect * aspect, i, j))
    used_pieces, used_objects = set(), set()
    for _cost, i, j in sorted(pairs):
        if i in used_pieces or j in used_objects:
            continue
        used_pieces.add(i)
        used_objects.add(j)
        piece, obj = result[i], objects[j]
        ref, box = obj.bounds, piece["sourceBounds"]
        width, height = ref.width * sw * scale, ref.height * sh * scale
        old = previous_by_id.get(obj.id)
        if old:
            target = old.get("targetSizeMm", {"width": old["widthMm"], "height": old["heightMm"]})
            width, height = target["width"], target["height"]
            if obj.id in resized:
                old_box = old["sourceBounds"]
                width *= box["width"] / old_box["width"]
                height *= box["height"] / old_box["height"]
        elif obj.id in resized:
            width, height = box["width"] * sw * scale, box["height"] * sh * scale
        _fit(piece, width, height)
        piece.update(
            objectId=obj.id,
            referenceBounds=ref.model_dump(),
            targetSizeMm={"width": width, "height": height},
            sizeBasis="reference-object",
            xMm=round(ref.x * sw * scale, 2),
            yMm=round(ref.y * sh * scale, 2),
        )
    return result

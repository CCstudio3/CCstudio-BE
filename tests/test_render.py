"""측정 → 배치 → SVG·PDF. 인터넷도 AI도 없이 A4 PDF가 나오는지 본다.

가짜 레이어 PNG를 PIL로 그려서 넣는다. 실제 파이프라인에서는 이 자리에
AI가 뽑아낸 투명 배경 레이어가 들어온다.
"""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.papercraft.constants import SCENE_WIDTH
from app.papercraft.layout import Piece, plan
from app.papercraft.measure import components, load_mask, measure_pieces, px_to_mm
from app.papercraft.render import (
    CUT_WIDTH,
    GUIDE_WIDTH,
    Guide,
    Label,
    build_drawing,
    render_sheet_svg,
    svgs_to_pdf,
)

W, H = 1024, 722  # 21:14.8 가로, 명세의 A5 가로 비율


def _layer(path: Path, boxes: list[tuple[int, int, int, int]]) -> Path:
    """투명 배경에 불투명 사각형 몇 개. 떨어진 덩어리를 흉내낸다."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for box in boxes:
        d.rectangle(box, fill=(120, 170, 90, 255))
    im.save(path)
    return path


@pytest.fixture
def scene(tmp_path):
    base = _layer(tmp_path / "l0.png", [(0, 600, W - 1, H - 1)])
    # 인물 하나와 멀리 떨어진 야자수 둘
    mid = _layer(
        tmp_path / "l1.png",
        [(400, 300, 560, 700), (80, 150, 180, 700), (850, 170, 950, 700)],
    )
    back = _layer(tmp_path / "l2.png", [(0, 0, W - 1, 500)])
    return base, mid, back


def test_components_finds_three_separate_pieces(scene):
    _, mid, _ = scene
    mask = load_mask(str(mid))
    boxes = components(mask, min_area=20)
    assert len(boxes) == 3
    # 왼쪽에서 오른쪽 순서로 돌려준다
    assert boxes[0].x < boxes[1].x < boxes[2].x


def test_measure_converts_to_millimetres(scene):
    base, _, _ = scene
    pieces = measure_pieces(str(base))
    assert len(pieces) == 1
    assert pieces[0]["width_mm"] == pytest.approx(SCENE_WIDTH, rel=0.02)


def test_px_to_mm_scales_by_scene_width():
    assert px_to_mm(512, 1024, 200.0) == pytest.approx(100.0)
    assert px_to_mm(0, 1024, 200.0) == 0.0


def test_noise_specks_are_dropped(tmp_path):
    """모델이 남긴 먼지는 종이로 오릴 수 없다."""
    path = _layer(tmp_path / "dust.png", [(10, 10, 13, 13), (300, 200, 700, 600)])
    pieces = measure_pieces(str(path))
    assert len(pieces) == 1


def test_full_pipeline_produces_a_pdf(scene, tmp_path):
    base, mid, back = scene

    pieces: list[Piece] = []
    images: dict[str, str] = {}
    no = 0
    for layer_index, (path, role) in enumerate([(base, "base"), (mid, "mid"), (back, "back")]):
        for measured in measure_pieces(str(path)):
            no += 1
            pieces.append(
                Piece(
                    no=no,
                    layer_index=layer_index,
                    width_mm=measured["width_mm"],
                    height_mm=measured["height_mm"],
                    label=str(no),
                    role=role,
                )
            )
            images[f"piece-{no}"] = str(path)

    assert len(pieces) == 5  # 밑판 1 + 중간 3 + 뒷판 1

    result = plan(pieces)
    assert result.leftover == []
    assert 1 <= result.sheets <= 3
    assert len(result.supports) >= 3  # 세워야 하는 긴 구성품들

    svg = render_sheet_svg(result, 0, images)
    assert svg.startswith("<svg")
    assert "stroke-dasharray" in svg  # 접는 선이 점선으로 들어갔다
    assert "<image" in svg  # 레이어 그림이 올라갔다

    out = tmp_path / "out" / "diorama.pdf"
    svgs_to_pdf(result, out, images)
    assert out.is_file()
    assert out.stat().st_size > 1000
    assert out.read_bytes().startswith(b"%PDF")
    # 페이지 수가 장수와 맞는다
    assert out.read_bytes().count(b"/Type /Page\n") >= result.sheets


def test_drawing_has_no_primitives_for_an_empty_sheet(scene, tmp_path):
    base, _, _ = scene
    pieces = [Piece(no=1, layer_index=0, width_mm=200.0, height_mm=86.0, role="base", label="1")]
    result = plan(pieces)
    assert build_drawing(result, 99) == []


def test_sheet_has_korean_section_labels_and_light_guides_outside_artwork():
    result = plan([Piece(1, 1, 30, 90, object_kind="person")])
    drawing = build_drawing(result, 0)
    assert any(isinstance(p, Label) and p.text == "인물" for p in drawing)
    assert any(isinstance(p, Label) and "실선: 자르기" in p.text for p in drawing)
    assert any(isinstance(p, Label) and "지지대 S번호" in p.text for p in drawing)
    guides = [p for p in drawing if isinstance(p, Guide)]
    assert guides and GUIDE_WIDTH < CUT_WIDTH / 2
    for guide in guides:
        for piece in result.placements:
            assert not (
                piece.y < guide.y1 < piece.y + piece.height
                and guide.x1 < piece.x + piece.width
                and guide.x2 > piece.x
            )
    assert 'class="layout-guide"' in render_sheet_svg(result, 0)


def test_crop_pieces_writes_one_png_per_piece(scene, tmp_path):
    """도면에는 레이어 전체가 아니라 잘라낸 조각이 들어가야 한다."""
    from PIL import Image

    from app.papercraft.measure import crop_pieces

    _, mid, _ = scene
    pieces = crop_pieces(str(mid), str(tmp_path / "crops"), "L1")
    assert len(pieces) == 3
    for piece in pieces:
        path = Path(piece["crop_path"])
        assert path.is_file()
        with Image.open(path) as im:
            # 잘라낸 조각은 원본보다 작고, 비율이 실측 치수와 맞는다
            assert im.width < W
            ratio = im.width / im.height
            assert ratio == pytest.approx(piece["width_mm"] / piece["height_mm"], rel=0.05)

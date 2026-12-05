"""Angled assembly views of the actual print pieces, using millimetres throughout."""

import base64
from dataclasses import dataclass
from html import escape
from math import cos, radians, sin
from pathlib import Path


@dataclass(frozen=True)
class AssemblyPiece:
    layer: int
    role: str
    width: float
    height: float
    x: float
    image_path: str


def render_assembly(
    pieces: list[AssemblyPiece],
    width: float,
    height: float,
    depth: float,
    *,
    exploded: bool = False,
) -> str:
    """Project parallel paper planes; never use the extraction canvas as a layer image."""
    yaw, pitch = radians(20), radians(16)
    ca, sa, cp, sp = cos(yaw), sin(yaw), cos(pitch), sin(pitch)
    last = max(piece.layer for piece in pieces)
    gap = depth / max(last, 1)
    if exploded:
        gap += width * 0.52

    def z_for(piece):
        return (last - piece.layer) * gap if piece.role != "base" else 0

    def project(x, y, z):
        return x * ca + z * sa, -y * cp + (z * ca - x * sa) * sp

    corners = [project(x, y, z) for x in (0, width) for y in (0, height) for z in (0, last * gap)]
    min_x, min_y = (min(p[axis] for p in corners) - 8 for axis in (0, 1))
    max_x, max_y = (max(p[axis] for p in corners) + 8 for axis in (0, 1))
    title = "레이어 펼쳐 보기" if exploded else "완성 모습"
    output = [
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="{min_x:.3f} {min_y:.3f} {max_x - min_x:.3f} {max_y - min_y:.3f}" '
        'role="img" aria-labelledby="assembly-title assembly-description">',
        f'<title id="assembly-title">{title}</title>',
        '<desc id="assembly-description">실제 출력 조각의 크기와 시안의 좌우 위치를 사용한 '
        "종이 디오라마 조립 미리보기. 접착면과 지지대는 생략했습니다.</desc>",
    ]
    for piece in sorted(pieces, key=lambda p: (p.role != "base", -p.layer)):
        z = z_for(piece)
        if piece.role == "base":
            matrix = (ca, -sa * sp, sa, ca * sp, 0, 0)
        else:
            x, y = project(piece.x, piece.height, z)
            matrix = (ca, -sa * sp, 0, cp, x, y)
        transform = "matrix(" + " ".join(f"{v:.5f}" for v in matrix) + ")"
        payload = base64.b64encode(Path(piece.image_path).read_bytes()).decode("ascii")
        output.append(
            f'<image data-layer="{piece.layer}" data-role="{escape(piece.role)}" '
            f'width="{piece.width:.3f}" height="{piece.height:.3f}" '
            f'transform="{transform}" preserveAspectRatio="none" '
            f'href="data:image/png;base64,{payload}"/>'
        )
    if exploded:
        for layer in range(1, last + 1):
            z = (last - layer) * gap
            points = " ".join(
                f"{x:.3f},{y:.3f}" for x, y in [project(0, 0, z), project(width, 0, z)]
            )
            output.append(
                f'<polyline points="{points}" fill="none" stroke="#8c79ad" '
                'stroke-width="0.3" stroke-dasharray="1.2 1.2"/>'
            )
    output.append("</svg>")
    return "\n".join(output)

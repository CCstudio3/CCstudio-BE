"""알파 마스크의 외곽을 추적한다. 구멍은 남기고 바깥 실루엣만 재단한다."""

from app.papercraft.measure import Mask

Point = tuple[float, float]


def outline(mask: Mask) -> list[Point]:
    """불투명 픽셀의 경계를 시계 방향으로 연결해 가장 큰 외곽선을 돌려준다."""
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def solid(x, y):
        return 0 <= x < mask.width and 0 <= y < mask.height and mask.rows[y][x]

    def edge(start, end):
        edges.setdefault(start, []).append(end)

    for y, row in enumerate(mask.rows):
        for x, pixel in enumerate(row):
            if not pixel:
                continue
            if not solid(x, y - 1):
                edge((x, y), (x + 1, y))
            if not solid(x + 1, y):
                edge((x + 1, y), (x + 1, y + 1))
            if not solid(x, y + 1):
                edge((x + 1, y + 1), (x, y + 1))
            if not solid(x - 1, y):
                edge((x, y + 1), (x, y))

    loops = []
    directions = {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}
    priority = {1: 0, 0: 1, 3: 2, 2: 3}
    while edges:
        start = next(iter(edges))
        current, incoming = start, 0
        loop = [start]
        while True:
            choices = edges[current]
            end = min(
                choices,
                key=lambda p: priority[
                    (directions[(p[0] - current[0], p[1] - current[1])] - incoming) % 4
                ],
            )
            choices.remove(end)
            if not choices:
                del edges[current]
            incoming = directions[(end[0] - current[0], end[1] - current[1])]
            current = end
            loop.append(current)
            if current == start:
                break
        loops.append(loop)
    if not loops:
        return []

    def area(points):
        return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:], strict=False))

    return max(loops, key=area)


def simplify(points: list[Point], tolerance: float = 0.15) -> list[Point]:
    """mm 단위 Ramer–Douglas–Peucker. 가위로 자를 선의 픽셀 계단을 줄인다."""
    if len(points) < 4:
        return points
    keep = {0, len(points) - 1}
    pending = [(0, len(points) - 1)]
    while pending:
        first, last = pending.pop()
        ax, ay = points[first]
        bx, by = points[last]
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        best, distance = first, tolerance * tolerance
        for i in range(first + 1, last):
            x, y = points[i]
            t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length_sq)) if length_sq else 0
            d = (x - ax - t * dx) ** 2 + (y - ay - t * dy) ** 2
            if d > distance:
                best, distance = i, d
        if best != first:
            keep.add(best)
            pending.extend(((first, best), (best, last)))
    return [points[i] for i in sorted(keep)]


def with_tab(points: list[Point], height: float) -> tuple[list[Point], tuple[Point, Point]]:
    """아래 2mm 이내의 접촉부를 넓혀 탭을 잇는다. 원래 그림을 자르지 않는다."""
    ring = points[:-1] if points[0] == points[-1] else points[:]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True))
    if area < 0:
        ring.reverse()
    bottom = max(y for _, y in ring)
    top = min(y for _, y in ring)
    band_y = bottom - min(2.0, (bottom - top) * 0.08)
    clipped: list[Point] = []
    lower: list[Point] = []
    for a, b in zip(ring, ring[1:] + ring[:1], strict=True):
        if a[1] >= band_y:
            lower.append(a)
        inside_a, inside_b = a[1] <= band_y, b[1] <= band_y
        if inside_a:
            clipped.append(a)
        if inside_a != inside_b:
            x = a[0] + (b[0] - a[0]) * (band_y - a[1]) / (b[1] - a[1])
            crossing = (x, band_y)
            clipped.append(crossing)
            lower.append(crossing)
    contacts = [i for i, (_, y) in enumerate(clipped) if abs(y - band_y) < 1e-7]
    left = min(contacts, key=lambda i: clipped[i][0])
    right = max(contacts, key=lambda i: clipped[i][0])
    arc = []
    i = left
    while True:
        arc.append(clipped[i])
        if i == right and len(arc) > 1:
            break
        i = (i + 1) % len(clipped)
    a, b = clipped[left], clipped[right]
    min_x, max_x = min(x for x, _ in ring), max(x for x, _ in ring)
    lower_left, lower_right = min(x for x, _ in lower), max(x for x, _ in lower)
    width = max(lower_right - lower_left, min(8.0, max_x - min_x))
    tab_left = max(min_x, min((lower_left + lower_right - width) / 2, max_x - width))
    tab_right = tab_left + width
    fold = ((tab_left, bottom), (tab_right, bottom))
    return arc + [
        (tab_right, band_y),
        (tab_right, bottom + height),
        (tab_left, bottom + height),
        (tab_left, band_y),
        a,
    ], fold

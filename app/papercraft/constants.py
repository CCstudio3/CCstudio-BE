"""고정 치수. 프롬프트로 부탁하지 않고 코드 상수로 박는다. 단위는 전부 mm.

장면의 확정 인쇄 크기를 유지한다. 제목과 6mm 작업 간격은 배치에 반영한다.
장면 캔버스는 가로:세로 4:3, 밑판은 기존 21:9 비율을 유지한다.
"""

A4 = (210.0, 297.0)
CUT_MARGIN = 5.0  # 프린터 물리여백
PRINTABLE = (A4[0] - 2 * CUT_MARGIN, A4[1] - 2 * CUT_MARGIN)  # 200 x 287

PIECE_TAB_HEIGHT = 20.0  # 구성품 접착 탭 세로. 가로는 구성품 밑변 길이 그대로
GUTTER = 6.0  # 재단선 사이 약 6mm 확보. 선 두께를 포함해도 5mm 이상 남는다.
LAYER_MAX_HEIGHT = 122.0  # 판 본체의 확정 치수. 배치 간격 변경으로 축소하지 않는다.
SCENE_WIDTH = min(PRINTABLE[0], LAYER_MAX_HEIGHT * 4 / 3)  # 약 162.67mm
BASE_PLATE = (SCENE_WIDTH, SCENE_WIDTH * 9 / 21)

BACK_WING_DEPTH = 18.0  # 뒤판 양쪽 날개. 전체 폭 약 198.7mm로 인쇄 영역 안에 든다.
BACK_WING_HEIGHT_RATIO = 0.6

SUPPORT_THRESHOLD = 60.0  # 이 높이를 넘는 구성품에만 지지대
SUPPORT_HEIGHT_RATIO = 0.6  # 지지대 높이 = 구성품 높이 x 0.6 (명세의 3/5)
SUPPORT_BASE_RATIO = 0.5  # 삼각형 한 장의 밑변 = 지지대 높이 x 0.5
SUPPORT_TAB = 12.0  # 지지대 밑변 접착 탭
SUPPORT_SHRINK = 0.9  # 3장을 넘으면 지지대를 10% 줄여 한 번 재배치

TARGET_SHEETS = 3
MAX_SHEETS = 8  # 안전장치. 여기까지 가면 뭔가 잘못된 것이다

MIN_PIECE_MM = 8.0  # 이보다 작은 덩어리는 노이즈로 보고 버린다
MM_PER_INCH = 25.4
PANEL_DPI = 300
PANEL_SIZE_POLICY = "fixed-panels-v1"
PRINT_LAYOUT_POLICY = "grouped-sections-6mm-v1"


def scene_dimensions(orientation: str = "landscape"):
    """세로형도 접착면을 포함한 A4 한 장의 절반 높이 안에 맞춘다."""
    width = LAYER_MAX_HEIGHT * 3 / 4 if orientation == "portrait" else SCENE_WIDTH
    return width, LAYER_MAX_HEIGHT, (width, width * 9 / 21)


def panel_dimensions(role: str, orientation: str = "landscape") -> tuple[float, float]:
    """그림의 투명 여백과 무관한 판 본체의 고정 치수. 날개·접착면은 별도다."""
    width, height, base = scene_dimensions(orientation)
    if role == "base":
        return base
    if role == "back":
        return width, height
    raise ValueError("고정 판 규격은 밑판과 뒷판에만 적용합니다.")

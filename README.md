# CCstudio-BE

매장 PC와 태블릿을 위한 종이 디오라마 백엔드. Python 3.12, FastAPI, SQLAlchemy,
PostgreSQL 17을 사용한다. 최초 API 명세 v0.1과 변경 기록에 아래 보완을 반영했다.

## 설치와 실행

```powershell
uv venv --python 3.12
.venv\Scripts\Activate.ps1
uv pip sync --require-hashes requirements-dev.txt
# 처음 설정할 때만 복사한다. 이미 연결된 .env가 있으면 유지한다.
Copy-Item .env.example .env
# .env의 DATABASE_URL을 PostgreSQL 전용 계정과 DB에 맞게 설정한다.
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

운영은 `requirements.txt`, 개발·테스트는 `requirements-dev.txt`를 사용한다.
전이 의존성까지 버전과 해시를 고정했다. pip로는
`pip install --require-hashes -r requirements-dev.txt`로 설치할 수 있다.

문서는 `/docs`, 상태 확인은 `/health`, 태블릿 주소는 `http://<매장PC IP>:8000`이다.
서버는 단일 프로세스로 실행한다. 개발 시에만 `--reload`를 추가한다.

`.env`에서 API 키와 이미지·텍스트 모델명을 설정한다. 실제 AI 호출과 이미지
모더레이션 API 연결은 아직 검증·완료되지 않았다. API 키 없이도 테스트는 돈다.
운영 전에 `ADMIN_PASSWORD`와 `SECRET_KEY`를 변경한다. 관리자 비밀번호는 변경
기록의 결정대로 환경변수 평문을 서버에서만 비교한다.

## 파이프라인과 저장

| 단계 | AI 호출 | 서버 처리 |
| --- | --- | --- |
| 시안 | 이미지 1회, 필요 시 번역 | 입력 검증·해시·썸네일 |
| 설계도 | 레이어 수만큼 이미지 생성 | 마스크 측정·지지대·배치·미리보기 |
| 부분 수정 | 지정 레이어 이미지 1회 | 나머지 레이어 복사·재측정·배치 |
| 확정 | 없음 | 윤곽 재단선·접착 탭·지지대·PDF 저장 |

미사용 구성품 이름 추출용 비전 호출은 제거했다. 역할은 서버가
`base / mid... / back`으로 정하고, 구성품 개수와 치수는 알파 마스크에서 계산한다.
번역 캐시는 7일·최대 1,024개이며 재시작하면 비워진다. 연결 오류·시간 초과와
408·409·429·5xx만 최대 두 번 추가 실행한다. 인증·입력 오류와 결제 한도 소진은
재시도하지 않으며 SDK의 중복 재시도도 껐다.

기회 차감과 작업 예약, 결과 저장과 성공 처리, 실패와 기회 복구는 각각 같은
트랜잭션에 저장한다. CRUD는 `flush()`만 하고 서비스가 커밋한다. 진행률은 단계
사이에서 공개한다. 생성 입력은 요청 시점에 고정한다. `Idempotency-Key`는 같은
세션·작업 종류에서 10분간 첫 응답을 재사용한다.

## 프론트 연결

- 프로그램 가격은 디오라마 22,000원, 인형 30,000원, 노래 18,000원, 영상 26,000원이다.
  카드 표시 정보이며 결제 기능은 없다. 디오라마 외 세 프로그램은 기존대로 501이다.
- 생성 전에 프로그램 선택과 `intro` 확인이 필요하다. 설계도는
  `acknowledged: true` 또는 저장된 `beforeBlueprint` 확인 기록이 있어야 한다.
- 시안 본문은 생략 가능하다. `includeExtraRequest`와 입력 필드를 함께 보내면
  전달한 입력 필드만 현재 입력에 반영한 뒤 생성한다.
- `targetLayer`는 0부터 센다. 같은 시안·레이어 수로 성공한 설계도가 있어야 부분
  수정할 수 있다. 재사용 파일은 복사하므로 이전 설계도의 삭제에 영향을 받지 않는다.
- 확정은 `{ "confirmed": true }`를 명시해야 한다. 실패 후 재시도는 새
  Idempotency-Key를 사용한다.
- 관리자 기회 추가는 객체 하나 또는 종류가 다른 객체 두 개의 배열을 받는다.
  한 항목이라도 잘못되면 전체를 적용하지 않는다.
- 작업 상태는 `queued / running / succeeded / failed / cancelled`다.
  배치 실패는 `LAYOUT_FAILED`이며 불완전한 PDF를 내보내지 않는다.
- 다운로드 API에도 `X-Session-Id`가 필요하다. 프론트는 헤더를 붙여 받은 Blob을
  다운로드한다. 만료 후 재출력은 직원이 출력 PC의 PDF로 대응한다.

SNS 동의는 수집하지 않는다. 업로드는 JPG·PNG, 20MB 이하이며 장변 2048px로 줄이고
EXIF 회전을 적용한다. SVG 썸네일은 그림체 안내용 일러스트이며 실제 AI 출력 샘플은
아니다. 실제 샘플이 준비되면 `static/styles/`에서 교체한다.

Vite 빌드 결과를 `static/`에 복사하면 같은 서버에서 프론트를 제공한다.
React Router 직접 진입은 index.html로 연결하고, 누락된 API·JS·이미지는 404다.
개발 CORS는 `http://localhost:5173`을 허용한다.

## 출력과 보관

A4 바깥 여백은 5mm, 배치 간격은 3mm다. 접착 탭 20mm까지 포함해 가로형 레이어
두 개가 위아래로 들어가도록 장면을 약 162.7 × 122mm로 축소한다. 장면의
가로:세로는 4:3, 밑판은 기존 21:9 비율의 약 162.7 × 69.7mm다. 이미지 자체는
찌그러뜨리지 않고 범위 안에서 측정한다.

재단선은 바깥 실루엣을 따른다. 내부 구멍은 별도로 재단하지 않는다. 지지대는 높이
60mm를 넘는 조각에 붙여 남는 공간에 배치한다. 3장이 넘으면 지지대를 10% 줄여
재배치하고 실제 매수를 안내한다. 조각 누락은 실패로 처리한다.

PDF는 `OUTPUT_DIR`에 저장한다. 직원 초기화는 이전 세션과 작업을 무효화하고
사진·시안·조각·PDF를 삭제한 뒤 새 세션을 발급한다. 이미 전송된 AI 요청은 완료돼도
저장하지 않는다. 재시작 시 작업 복구는 제공하지 않는다.

자동 삭제는 매시간 실행한다. 사진은 세션 만료 후 24시간, 생성물은 생성 후 7일을
기준으로 지운다. 직원 초기화는 이 시간을 기다리지 않는다.

## DB와 개발

DB는 PostgreSQL이며 `psycopg` 드라이버를 사용한다. 로컬 Docker의 `postgres`
컨테이너(포트 5432)에 `ccstudio` DB와 전용 로그인 계정을 만들었다. 현재 PC의
실제 연결 정보는 Git에서 제외된 `.env`에 저장돼 있다. Docker와 PostgreSQL
컨테이너가 실행 중이어야 한다. 다른 PC에서는 DB와 계정을 준비한 뒤 다음 형식으로 설정한다.

```dotenv
DATABASE_URL=postgresql+psycopg://ccstudio:<비밀번호>@127.0.0.1:5432/ccstudio
```

앱 시작 시 Alembic을 적용한다. 이전 create_all 버전의 테이블 8개가 초기 스키마와
일치하면 데이터를 보존해 편입하고, 알 수 없는 스키마는 변경하지 않고 중단한다.
SQLite 파일의 데이터를 PostgreSQL로 옮기는 기능은 포함하지 않는다. 대기 순번은
DB가 발급하는 `job.queue_order`로 계산하며, 생성 시각이 같아도 순번이 겹치지 않는다.
DB 전환 후에도 작업 큐·인증 토큰·중복 요청 캐시는 프로세스 메모리에 있으므로
서버는 계속 단일 프로세스로 실행한다.

테스트도 PostgreSQL에서 실행한다. 실행마다 무작위 `ccstudio_test_*` 스키마를
생성하고 종료 시 해당 스키마만 제거한다. `.env`의 연결을 기본으로 사용하고,
별도 테스트 DB는 `TEST_DATABASE_URL`로 지정할 수 있다. 테스트 계정에는 대상 DB의
스키마 생성 권한이 필요하다. 일반 앱 스키마의 데이터는 테스트 초기화 대상에서 제외한다.

```powershell
alembic revision --autogenerate -m "describe schema change"
# 생성된 변경 검토 후 적용
alembic upgrade head
ruff check .
ruff format --check .
pytest
python scripts/export_openapi.py
python scripts/export_openapi.py --check
```

`app/papercraft/`는 FastAPI·DB·OpenAI를 import하지 않는 순수 계산 영역이다.
PDF는 reportlab이 직접 그리므로 svgwrite·cairosvg·Cairo DLL이 필요 없다.
의존성 갱신은 .in 파일을 수정하고 잠금 파일 둘을 다시 생성한다.

```powershell
uv pip compile requirements.in --python-version 3.12 --universal --generate-hashes -o requirements.txt
uv pip compile requirements-dev.in --python-version 3.12 --universal --generate-hashes -o requirements-dev.txt
```

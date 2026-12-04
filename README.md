# LabShelf

대학 실습실의 노트북, 태블릿, 촬영 장비를 시간 단위로 예약하고, 장비실에서 인수와 반납을 관리하는 서비스입니다. 사용자는 예약 가능한 시간과 자신의 처리 이력을 확인하고, 관리자는 장비 등록과 대여·반납·연체 관리를 담당합니다.

## 실행

Node.js 24, Python 3.13, PostgreSQL 17을 사용합니다. 데모를 시작하려면 Docker Compose를 실행합니다.

```sh
docker compose up --build
```

[장비 대여 화면](http://localhost:3000/)을 열고 **로그인 → 학생으로 체험**을 누르세요. 메뉴에서 **운영 관리**를 선택하면 데모 관리자로 전환합니다. API 문서는 [FastAPI OpenAPI](http://127.0.0.1:8200/docs)에 있습니다.

개발에 사용한 Windows PC에서는 프로젝트 폴더에서 `./start-local.ps1`을 실행하고 [로컬 화면](http://127.0.0.1:3210/)을 엽니다. 이 스크립트는 이 PC에서 준비한 PostgreSQL과 설치된 의존성을 재사용하며, 실행 로그는 `.runtime/`에 저장합니다.

## 시연 순서

1. **장비 찾기**에서 날짜, 장비 종류, 이름 또는 코드로 검색합니다.
2. **예약하기**를 눌러 KST 기준 오전 9시부터 오후 6시 사이의 시작 시각과 이용 시간(1~4시간)을 고릅니다. 예약은 오늘부터 30일 이내에서 가능합니다.
3. **내 예약**에서 예약 취소와 처리 이력을 확인합니다.
4. **운영 관리**에서 예약 시간에 인수 처리하고, 대여 중인 장비를 반납 처리합니다. 연체 필터에서는 반납 기한을 지난 대여를 볼 수 있습니다. **장비 관리**에서 새 장비를 등록할 수 있습니다.

Compose와 Windows 실행 스크립트는 가상 장비와 공유 데모 계정을 사용합니다. 별도의 운영 환경에서는 `DEMO_MODE=false`, `COOKIE_SECURE=true`와 HTTPS의 `APP_ORIGIN`을 설정하고, `python -m app.manage --email … --name … --role …`로 계정을 만듭니다. 로그인 비밀번호는 대화형 입력으로 받습니다.

## 같은 장비의 중복 예약 방지

예약 기간을 PostgreSQL `tstzrange`의 반개구간 `[시작, 끝)`으로 저장합니다. 예를 들어 10:00–11:00 예약이 있어도 11:00–12:00 예약은 가능합니다. 예약 중이거나 대여 중인 같은 장비의 시간 범위가 겹치면 DB의 배타 제약이 삽입을 거절합니다. API는 이 오류를 `409 Conflict`로 반환하고, 화면은 가능한 시간을 다시 불러옵니다.

실제 인수는 별도 유니크 인덱스로 장비 한 대당 대여 한 건만 허용합니다. 이전 이용자가 연체한 장비는 반납 처리 후 다음 이용자에게 인수할 수 있습니다. 예약 상태 변경과 처리 이력 기록은 같은 DB 트랜잭션에서 처리합니다.

## 검증

전용 PostgreSQL 테스트 DB URL을 `TEST_DATABASE_URL` 환경 변수에 설정하고 실행합니다.

```sh
cd backend
python -m pip install -r requirements-test.txt
python -m pytest -q
```

통합 테스트는 고유한 PostgreSQL 스키마를 생성해 실제 FastAPI 경로를 검증합니다. 같은 노트북과 시간에 20개 요청을 동시에 보내면 **1건이 201로 확정되고 19건이 409로 거절**되며, 데이터베이스에 예약과 최초 이력이 각각 1건만 남는지 확인합니다. 연속 시간대 예약, 취소 후 재예약, 인수·반납, 학생별 조회 격리, 점검 장비와 장비 등록 권한도 검증합니다.

```sh
cd frontend
npm ci
npm run build
```

| 경로 | 구성 |
| --- | --- |
| `frontend/` | Next.js App Router, TypeScript, 장비 목록과 예약·운영 화면 |
| `backend/app/` | FastAPI, PostgreSQL 스키마와 역할별 API |
| `backend/tests/` | 실제 PostgreSQL 통합 테스트와 20건 동시 예약 검증 |
| `.github/workflows/ci.yml` | PostgreSQL 서비스를 사용하는 API 검사, Next.js 빌드 |

장비 이미지 두 장은 기본 이미지 생성 도구로 만든 가상 제품 스튜디오 사진입니다.

- [대시보드 배너](frontend/public/images/hero.png) · 짙은 녹색 스튜디오에서 노트북과 카메라를 오른쪽에 배치한 가로 사진
- [장비 목록 이미지](frontend/public/images/equipment.png) · 동일한 밝은 회녹색 배경에 장비 6종을 배열한 3×2 제품 사진

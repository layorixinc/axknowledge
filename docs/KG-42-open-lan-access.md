# KG-42 Knowledge LAN 개방 접근 (인증 제거, 보안은 후속 과제)

상태: 기획 확정 · 에셋 완료 · 설계 확정 · 구현 완료 · 라이브 검증 완료 · 운영 반영 완료 (2026-12-25, 5절)

## 1. 기획

### 배경과 결정

Knowledge 서버(웹 `/api`, MCP `/mcp`)는 Bearer 토큰과 공간별 read/write 권한(`access.json`)을 요구한다. 서비스는 신뢰 LAN(`192.168.219.0/24`) 전용이고, 토큰 배포·자격 불일치(작업지시서 WO-01의 `Space access denied`)가 작업을 막고 있다. 2026-12-25 사용자 결정: **안 C — Knowledge 인증·공간별 권한을 제거하고 LAN·Host·Origin 검사는 유지, Storage 토큰은 유지. 보안 강화는 추후 별도 과제.**

### 목표

LAN 안의 클라이언트(웹, OMP MCP, `kg` CLI)가 자격 없이 모든 공간을 읽고 쓸 수 있다. 브라우저 경유 공격(CSRF·DNS 리바인딩)과 LAN 밖 접근은 지금처럼 거부한다.

### 범위

- `server.py`: 토큰 로드·검사, 공간별 권한(`allowed`/`check`), 관리자 전용 검사 제거. LAN 대역·Host·Origin·요청 크기·용량 제한·자기신고 라벨 검증은 유지.
- `studio.py`: 공간 권한 판단 제거.
- 웹: 로그인 화면·토큰·로그아웃·읽기 전용 표시 제거, 상단에 "인증 없음 · LAN 개방" 표시.
- `kg.py`: 토큰 파일 요구 제거.
- `dev.py`: 임시 토큰·`access.json` 생성 제거.
- 테스트: 자격 기반 시나리오를 개방 계약으로 교체, LAN 밖 거부·Origin 거부 회귀 유지.
- 문서: `AGENTS.md`, `README.md`, `HANDOFF.md`, `skills/knowledge/SKILL.md`.

### 비범위

- Storage MCP(`/storage`) 인증. 토큰 유지(유료 API 키 보관).
- 운영 반영(배포, 운영 `access.json`·OMP 전역 MCP 헤더 변경). 별도 승인 후 진행한다. 운영 서버는 배포 전까지 계속 토큰을 요구하므로 OMP 전역 `knowledge` MCP의 Authorization 헤더는 그대로 둔다.
- 새 인증 방식(IP 기반 권한 등)과 TLS.

### 위험(수용)

- 같은 대역의 모든 기기가 모든 공간(`personal` 포함)을 읽고 수정·삭제할 수 있다. 삭제는 soft delete이고 이력·복원·감사가 남는다.
- 읽기 전용 에이전트 세션이 없어진다. 에이전트 쓰기 통제는 `skills/knowledge/SKILL.md` 승인 정책에만 의존한다.
- 작성자 식별은 접속 IP와 자기신고 라벨(`X-KG-Client`, `X-KG-Agent`)뿐이다. 새 변경 기록에는 `principal`이 없다(기존 기록은 유지).

### 작업지시서 영향

- WO-01: "읽기 전용 세션 등록 거절"은 서버에서 보장하지 않는다. 쓰기 성공과 다른 공간 쓰기 가능 여부를 개방 계약으로 다시 정의한다.
- WO-06: `SPACE_ACCESS_DENIED`는 발생하지 않는다. LAN/Origin 거부(HTTP 403)와 도구 오류를 구분한다.
- WO-08: 읽기 세션 B는 "쓰기 도구를 쓰지 않는 세션"으로 정의한다.

### 완료 기준

- 자격 없이 `/mcp`의 모든 도구와 `/api`의 모든 동작이 성공한다(Authorization 헤더가 있어도 무시).
- LAN 밖 클라이언트 403, `/mcp`의 Origin 헤더 403, `/api`의 잘못된 Host/Origin 403이 유지된다.
- 웹은 로그인 없이 공간 목록·검색·편집·그래프가 동작한다.
- 변경 기록 actor는 `{ip, client, agent}`이고 이력·감사 조회가 동작한다.
- `dev.py verify`, `storage.sandbox verify` 통과.

## 2. 에셋

| 에셋 | 파일 | 내용 |
|---|---|---|
| 개방 상태 배지 | `web/src/main.css` `.open-access` | 상단 바의 "편집 가능/읽기 전용" 대신 주황 테두리 배지 "인증 없음 · LAN 개방". 노출 상태를 항상 보이게 한다. |
| 비LAN 서버 픽스처 | `test_studio.py` (설계 3.3) | `KG_LAN=10.0.0.0/8`로 띄운 두 번째 격리 서버. 루프백 클라이언트가 LAN 밖으로 취급되는지 확인한다. |

시각 아이콘·데모 데이터 추가는 없다(기존 `seed_demo.py` 사용).

## 3. 설계

### 3.1 서버 (`server.py`)

- 삭제: `load_credentials`, `credentials`, `access` ContextVar, `allowed`, `check`, 모든 도구의 `check(...)` 호출, `knowledge_metrics`의 관리자 검사, `access.json` 필수 로드. `KG_HOME`은 벡터·`external-spaces.json` 위치로 계속 쓴다.
- `guarded` 요청 처리 순서: lifespan → 클라이언트 IP ∉ `KG_LAN`이면 403 → `/mcp`는 Origin 헤더가 있으면 403 → 그 외 경로는 Host가 `KG_HOST:KG_PORT`가 아니면 403, 정적 파일 제공, `/api/*` POST·정확한 Origin·`application/json`이 아니면 403 → 라벨 형식(`[A-Za-z0-9_.:-]{1,64}`) 위반 400 → 용량 슬롯(`/api/changes`는 리스너 슬롯) → 처리. `Authorization` 헤더는 읽지 않는다.
- actor: `{ip, client, agent}`. `principal` 키를 넣지 않는다.
- `space_list`는 모든 공간을 반환한다.

### 3.2 Studio (`studio.py`)·웹

- `Studio(store, engine, tools)`: `allowed` 인자 제거. `spaces` 응답은 `{name, cursor}`. 다른 메서드의 403 분기 제거(공간 인자 누락은 400).
- `main.tsx`: 로그인 폼·토큰·로그아웃 제거. 앱 시작 시 `spaces`를 불러오고 실패하면 오류와 다시 시도 버튼. 변경 구독이 403/409를 받으면 "새로고침하세요" 안내 후 중지. 상단은 공간 선택·`인증 없음 · LAN 개방` 배지·실시간 상태.
- `EditorPanel`: `writable` 속성 제거(삭제된 항목만 읽기 전용). `GraphPanel`의 `writable`은 "선택한 지식이 삭제되지 않음"으로 계속 받는다.
- `types.ts` `actor.principal`은 선택 필드(기존 기록 호환).

### 3.3 CLI·개발 도구

- `kg.py`: `load_token`, `DEFAULT_TOKEN_FILE`, `KG_TOKEN_FILE`, Authorization 헤더 제거. HTTP 403은 "LAN/Origin 거부"로 안내.
- `dev.py`: 토큰·`access.json` 생성과 `KG_TOKEN_FILE` 제거. 준비 출력 `<url>/  |  dev sandbox ready (no auth)`.

### 3.4 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| A1 | MCP (`test_live.py`) | 헤더 없이 세션 열고 생성·쓰기·결정·이력·감사·링크·지표 전체 흐름 | 성공. 이력 actor `{client, agent, ip}` |
| A2 | MCP | 임의 `Authorization: Bearer x` 포함 요청 | 무시되고 성공 |
| A3 | MCP | Origin 헤더 포함 `/mcp` | 403 |
| A4 | MCP | 모든 공간 쓰기(`personal`, `project:alpha`, `gamestudio`), `space_list`가 전 공간 반환 | 성공 |
| A5 | HTTP (`test_studio.py`) | `KG_LAN=10.0.0.0/8` 서버에 루프백 `/mcp`·`/api/spaces`·`/` | 403 |
| A6 | 웹 (`web/test.mjs`) | 잘못된 Origin `/api` | 403 |
| A7 | 웹 | 로그인 없이 목록·새 지식·충돌·링크·삭제·복원·검색·그래프 | 통과, 토큰 입력란 없음, 배지 표시 |
| A8 | 부하 (`test_concurrency.py`) | 헤더 없는 50 클라이언트 CAS | 승자 1, actor `ip=127.0.0.1` |
| A9 | 라이브 | LAN 개발 서버에서 다른 PC 주소로 Chrome 접속·편집, `kg` CLI(개발 `kg.py`)·raw MCP 호출 | 자격 없이 성공 |

## 4. 검증 결과 (개발)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| 구현 전 실패 | 확인 | 테스트 교체 후 `dev.py verify`가 `test_live.py`에서 실패(자격 없는 MCP 세션 거부) |
| A1–A4 | 통과 | `test_live.py`: 개방 흐름, Authorization 무시, Origin 403, 전 공간 쓰기, actor `{client, agent, ip}` |
| A5 | 통과 | `test_studio.py`: `KG_LAN=10.0.0.0/8` 서버에서 `/`, `/mcp`, `/api/spaces` 모두 403 |
| A6–A7 | 통과 | `web/test.mjs` PASS(로그인 입력란 없음, 배지, 기존 편집·충돌·링크·삭제·복원·검색·그래프) |
| A8 | 통과 | `test_concurrency.py` 1/5/10/20/50 클라이언트, CAS 승자 1, actor ip |
| 회귀 | 통과 | `dev.py verify` 종료 코드 0, 단위 10/10, unittest 46 OK, `storage.sandbox verify` PASS |
| A9 | 통과 | LAN 개발 서버에서 개발 `kg.py`가 토큰 없이 기록(감사 actor `192.168.219.105 · ubuntu-dev · kg42-live`), 헤더 없는 raw MCP 호출 성공, Origin 포함 `/mcp`·잘못된 Origin `/api` 403. Chrome: 로그인 화면 없음, 배지 표시, 생성·수정·이력 actor `192.168.219.105 · browser · knowledge-studio`(`evidence/kg42-open.png`) |

남은 관찰: 노드 하나뿐인 그래프에서 `맞춤`이 최대 배율(4)까지 확대한다(KG-41 표시 문제, 기능 영향 없음).

## 5. 운영 반영 (사용자 승인 2026-12-25)

KG-41(그래프 점진 확장)과 KG-42를 함께 반영했다. 두 과제가 `studio.py`·웹을 공유해 분리 배포하지 않았다.

| 단계 | 결과 |
|---|---|
| 운영 코드 변동 확인 | `~/PROJECTS/knowledge-service`가 `upstream.sha256` 57개 파일과 일치. 수동 병합 불필요 |
| 운영 백업·격리 복원 | `knowledge-backup.service` 수동 실행 성공: 스냅샷 `knowledge-20261225T114312157664Z`, 공간 26, Claim 17,903, 벡터 17,522, 격리 복원 검증 통과 |
| 롤백 사본 | `~/.local/share/knowledge-backups/rollback-kg41-42-20261225T204342.tar.gz`(교체 전 코드·`web/dist`, 0600). `backup.py prune`은 `knowledge-*` 스냅샷만 정리한다 |
| 배포 파일 | `server.py`, `studio.py`, `kg.py`, `skills/knowledge/SKILL.md`, `web/src/`, `web/package.json`, `web/tsconfig.json`, `web/test.mjs`, `test_live.py`, `test_concurrency.py`, `test_studio.py`, `test_graph_expand.py`, `seed_demo.py`. 운영 디렉터리에서 `npm run build` 후 `knowledge-service` 재시작(단일 writer) |
| 점검 | 웹 200, 자격 없는 `/api/spaces` 26개·MCP `tools/list` 15개, Origin 포함 `/mcp`·잘못된 Origin `/api` 403, 전역 `kg space-list` 26·`kg doctor` 연결(누락 공간 없음)·`kg recall` 로컬 결과, Chrome 읽기 전용 확인(로그인 없음, 배지, `gamestudio` 그래프 노드 22) |
| OMP | 전역 `~/.omp/agent/mcp.json`의 `knowledge` Authorization 헤더 제거(라벨 헤더 유지). 적용은 MCP reload 후 |

- 운영 데이터 쓰기 점검은 하지 않았다(테스트 기록을 운영 그래프에 남기지 않기 위해). 쓰기 경로는 개발 격리 검증으로 확인했다.
- 운영 `access.json`과 토큰 파일은 더 이상 읽지 않지만 지우지 않았다. 다른 PC의 이전 `kg`가 보내는 Authorization 헤더는 무시된다.
- 타이머(`knowledge-incremental.timer`, `knowledge-backup.timer`)는 이전부터 중지 상태이며 그대로 두었다(WO-02).
- 롤백: 서비스 중지 → 롤백 tar를 `~/PROJECTS/knowledge-service`에 풀기 → 서비스 시작. 데이터 형식 변경은 없다(새 기록 actor에 `principal`이 없을 뿐).

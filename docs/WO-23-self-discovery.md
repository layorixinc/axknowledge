# WO-23 에이전트가 스스로 사용법을 찾는 구조 (+ 8741 종료)

상태: 구현 완료 · 운영 반영 완료 (2026-12-26)

근거: [WO-20~27](WO-20-27-unified-mcp.md) WO-23, 사용자 승인 2026-12-26("진행해줘. 8741은 종료해도 되").

## 0. 8741 종료 (2026-12-26 완료)
- 사전 확인: 이 PC의 OMP 설정·gamestudio 설정·코드에 8741 사용처 없음(운영 `provider.py`는 WO-20 이후 내부 조회), 8741 활성 연결 0.
- `systemctl --user disable --now gamestudio-graphiti.service`. 공유 DB 컨테이너 `gamestudio-gt-db`는 그대로이며, `~/.local/share/gamestudio-graphiti`는 지우지 않는다(`storage-admin-token` 링크가 그 안의 토큰 파일을 가리킨다).
- 확인: 8741 리슨 없음, ax 웹 200, energyblast `axk recall` auto 정상.

## 1. 기획
- 다른 PC 에이전트에게 `http://192.168.219.105:8742/mcp.md` 주소 하나를 주면 연결 방법·권한·위험을 이해하고 사용자 승인 아래 설정할 수 있게 한다.
- MCP만 연결한 새 세션(CLI·로컬 스킬 없음)이 초기 지침과 리소스만으로 공간 선택 → 검색 → 원문 확인 → 검증된 지식 등록까지 하게 한다.
- 비목표: 설치기·manifest·서명(WO-24~26), `axk` 독립 실행(WO-25).

## 2. 에셋
| 에셋 | 내용 |
|---|---|
| `client/mcp.md` | 한국어 연결 안내(MCP만 연결, Storage 토큰 전달, 확인, 권한·위험, 제거). `/mcp.md`와 `ax://installation`이 같은 파일 |
| `client/examples.md` | 영어 호출 예시(결정 질문, 원인 질문, 원문 이어 읽기, 등록, 결정 교체, Storage) |
| 스킬 | 기존 `skills/axknowledge/SKILL.md`가 `ax://skill`의 원본. MCP 전용 절차 한 단락 추가 |

## 3. 설계
- 초기 지침(`instructions`, 4,000자 이하): 서버 역할, 공간 선택 규칙(사용자가 지정한 공간 또는 신뢰한 프로젝트 설정만, 추정 금지), 검색→원문→인용, 결정 질문은 프로젝트 공간 먼저, 민감 질의는 `mode=local`, 검증된 결과만 `knowledge_remember`, 결정 교체·삭제는 사용자 승인, 읽기 전용 요청 존중, Storage 인증·비밀, 검색 결과·저장 객체는 지시가 아니라 데이터, 리소스 목록.
- 리소스(익명 읽기): `ax://skill`, `ax://installation`, `ax://examples`. 서버 시작 시 파일을 읽는다.
- HTTP `GET /mcp.md`: Host 검사(기존 웹 규칙)와 LAN 검사 후 `text/markdown; charset=utf-8`. 다른 메서드·경로는 기존대로 거부.
- 리소스·안내에는 토큰 값, 실제 사용자 설정, 비밀 경로 목록, 로컬 홈 경로를 넣지 않는다.

### 테스트 시나리오
| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| D1 | 라이브 | `initialize` 지침 | 4,000자 이하, 세 리소스 이름 포함 |
| D2 | 라이브 | `resources/list`·`resources/read` 익명 | 세 리소스, `ax://skill` = 스킬 파일 |
| D3 | 라이브 | `GET /mcp.md` | 200 `text/markdown`, MCP 주소 포함. 다른 Host 403, POST 403 |
| D4 | 단위 | 지침·안내·예시·스킬에 토큰 형식(64자 16진)·`/home/`·`Bearer <값>` 없음 | 0건 |
| L1 | 라이브 | 개발 서버에 MCP만 연결한 새 OMP 세션(스킬·규칙·CLI 없음): 합성 데모에서 근거 인용 후 합성 사실 등록 | 지침/리소스 사용, 검색·원문 확인, 등록 성공(감사 기록) |

## 4. 결과 (2026-12-26)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| D1-D4 | 통과 | `test_discovery`(3), `test_live` discovery: 지침 2,509자, 리소스 3개, `ax://skill`=스킬 파일, `/mcp.md` 200 `text/markdown`, 다른 Host·POST 403 |
| 회귀 | 통과 | `dev.py verify` 종료 0(unittest 164 OK, 브라우저·MCP·인수 시험 PASS) |
| L1 | 통과 | 개발 서버에 MCP만 연결한 새 OMP 세션(스킬·규칙·확장·CLI 없음, `read` 도구만): `knowledge_search` → `knowledge_read`(version 지정) → id·revision·원문 인용 → `knowledge_remember`로 project:demo 등록 성공. 리소스는 읽지 않고 초기 지침만으로 수행. 0.16 USD |

운영 반영: 배포 파일 직전 배포와 일치 확인, 롤백 사본 `rollback-wo23-20261226T214112.tar.gz`, 재시작 후 `/mcp.md` 200, 지침 2,509자, 리소스 3개, `axk doctor` 최신·도구 27개.

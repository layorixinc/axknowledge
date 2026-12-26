# WO-20·21 Storage를 `ax` MCP로 통합 (요청별 인증·2등급 토큰)

상태: 기획 확정 · 설계 확정 · 구현 미착수

근거: [WO-20~27](WO-20-27-unified-mcp.md) WO-20·WO-21, 검토 보완(토큰 2등급, 요청별 본문 상한), 사용자 승인 2026-12-26("3번으로 진행").

## 1. 기획

### 현황
- Storage 8개 도구는 `gamestudio-graphiti.service`(8741 `/storage`, 서버 이름 `gamestudio-storage`)가 제공한다. 토큰 하나가 모든 경로(비밀 포함)를 읽고 지운다. 같은 프로세스가 구형 연구 검색 `/mcp`도 제공하므로 이번에 끄지 않는다.
- 데이터: 지식과 같은 FalkorDB(Redis, 127.0.0.1:16379 db 0)의 `studio:storage:v1:<path>` HASH(`meta`, `data`)와 ZSET `studio:storage:v1:paths`.
- 외부 검색 키: `provider.credential()`이 8741에 HTTP로 `storage_get(global/secret/OPENROUTER_API_KEY)`.
- OMP 전역 설정: `ax`(8742, 인증 없음)와 `storage`(8741, Bearer).

### 목표
- `ax`(8742 `/mcp`) 하나가 지식 19개 + `storage_*` 8개 = 27개 도구를 제공한다. 표시: `mcp__ax_storage_get`.
- 같은 키 형식을 그대로 읽고 쓴다(데이터 이전·재인코딩 없음). 8741과 같은 키를 함께 써도 충돌 검사(`WATCH`)가 유지된다.
- 외부 검색 키는 서버 내부 함수로 직접 읽는다(자기 자신·8741로 HTTP 없음).

### 권한 (요청마다 판정)
| 요청 | 지식 도구 | Storage 일반 경로 | Storage `secret/` 경로 |
|---|---|---|---|
| Authorization 없음 | 허용 | `AUTH_REQUIRED` | `AUTH_REQUIRED` |
| 형식 오류·틀린 토큰·헤더 2개 이상 | HTTP 401 | HTTP 401 | HTTP 401 |
| 일반 토큰(`storage-general-token`) | 허용 | 허용 | `FORBIDDEN`, 목록에서도 제외 |
| 관리자 토큰(`storage-admin-token`) | 허용 | 허용 | 허용(값 조회는 `reveal_secret=true` 필요) |
| 서버 토큰 파일 없음·무효 | 허용 | 해당 등급 거절(401) | 거절 |

- 본문 상한: 익명 128KB(기존과 같음), 인증 2MiB. 객체는 디코딩 후 1MiB.
- 비목표: 8741 종료(WO-22), `axk storage`·설치기(WO-24~26), 리소스·`/mcp.md`(WO-23).

## 2. 에셋
| 에셋 | 내용 |
|---|---|
| 개발 토큰 | `dev.py`가 임시 데이터 폴더에 `storage-admin-token`, `storage-general-token`(0600)을 만들고 경로만 출력 |
| 합성 객체 | 테스트 안에서 만드는 한글 텍스트·JSON·1MiB 바이너리·합성 `global/secret/X` |

## 3. 설계
- `storage/storage_mcp.py`: `Storage(db)` 서비스(put/get/info/exists/list/delete/copy/move, 내부 전용 `secret(path)`)와 `register(tool, storage, authorize)` 등록부. 서버 인스턴스를 만들지 않는다. `storage.sandbox`는 같은 등록부를 별도 서버에 붙인다.
- `server.py`: `Redis` 클라이언트로 `Storage` 생성, 공통 `tool` 래퍼로 8개 등록(오류 JSON 계약 공유). `guarded`가 `/mcp` 요청의 Authorization을 검사해 등급을 `ContextVar`에 넣고, 본문을 등급별 상한까지 읽어 넘긴다. 등급은 요청이 끝나면 초기화한다.
- `errors.py`: `AuthRequired`(`AUTH_REQUIRED`), `Forbidden`(`FORBIDDEN`), 둘 다 재시도 불가.
- `provider.py`: `Provider(credential=...)` 주입. 서버는 `storage.secret("global/secret/OPENROUTER_API_KEY")`를 넘긴다. 키가 없거나 DB 오류면 기존처럼 `Unavailable` → local 결과. 독립 실행 스크립트용 `credential()`은 8742 `/mcp`에 관리자 토큰으로 접속한다.
- `server_info`: `storage: {admin, general}`(설정 여부만, 값 없음).

### 테스트 시나리오
| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| S1 | 격리 DB | 기존 형식으로 손으로 쓴 객체를 새 코드로 읽기, 새 코드로 쓴 객체의 HASH·ZSET 형식 | 동일 |
| S2 | 격리 DB | 동시 덮어쓰기, 이동 원자성, secret↔일반 복사 금지, 1MiB 경계 | 기존 동작 유지 |
| S3 | 격리 DB | `secret()` 내부 조회, 없는 키 | 값 / `ValueError` |
| S4 | 단위 | 등급별 권한 판정, 일반 토큰 목록에서 secret 제외 | 표와 같음 |
| L1 | 라이브(`test_live`) | 익명 Storage 8종 `AUTH_REQUIRED`, 지식 정상 | |
| L2 | 라이브 | 틀린 토큰·`Basic`·헤더 2개 → 401 | |
| L3 | 라이브 | 일반: 한글·바이너리 왕복, secret 쓰기·읽기·삭제·이동 `FORBIDDEN`, 목록 제외 | |
| L4 | 라이브 | 관리자: secret 쓰기, reveal 없이 거절, reveal 시 값 | |
| L5 | 라이브 | 익명 128KB 초과 413, 관리자 1MiB 객체 성공, 1MiB+1 거절 | |
| L6 | 라이브 | `tools/list` 27개, `server_info.storage` | |
| R1 | 회귀 | `dev.py verify`, `storage.sandbox verify` | 통과 |

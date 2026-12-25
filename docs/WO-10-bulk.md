# WO-10 일괄 등록·일괄 연결 MCP 도구

상태: 기획 확정 · 설계 확정 · 구현 완료 · 라이브 검증 완료(개발) · 운영 반영 완료 (2026-12-26)

## 1. 기획

### 현황

- 지식 1건은 `(주체, 관계, 대상)` 하나다. 주체 하나에 대상이 여러 개면 지식 여러 건이다.
- MCP 등록 도구 `knowledge_write`·`knowledge_remember`와 연결 도구 `knowledge_link`는 호출 1번에 1건이다. 서버 내부의 `Knowledge.batch()`(한 문장 UNWIND, 멱등)는 오프라인 이관(`migrate.py`)만 쓴다.

### 사용자 결정 (2026-12-26)

1. 일괄 요청은 **항목별로 반영**하고 항목마다 결과를 알려 준다. 전체 취소는 하지 않는다. 같은 요청을 다시 보내도 안전해야 한다(멱등).
2. Decision·Preference도 일괄 등록에 넣되 **충돌 검사를 하고 실패를 알려 준다.** 기존 결정을 대체하지 않는다.

### 검토: 충돌 검사 방식

`knowledge_remember`(`workflow.remember`)가 이미 정책 경로다.

- Decision·Preference는 주체당 하나만 허용하고, 다르면 `conflict`(기존 ID·revision)를 돌려준다. 예외가 아니다.
- 다른 관계는 같은 주체·관계·대상이 있으면 `duplicate`(본문 같음)나 `conflict`(본문 다름)를 돌려주고, 대상이 다르면 새로 등록한다.
- 삭제된 같은 사실은 되살리지 않고 `deleted`를 돌려준다. 민감정보 의심은 거절한다.

그래서 일괄 등록의 모든 항목을 같은 `remember` 경로로 처리한다(정책 하나). 일괄 요청에서는 `replaces`·`revision`을 받지 않는다. 대체는 사용자가 확인한 뒤 `knowledge_remember` 단건으로만 한다. 같은 요청 안의 앞 항목도 기존 기록으로 취급한다(같은 주체의 결정이 두 개면 둘째는 `conflict`).

### 완료 기준

- 항목별 상태가 단건 `knowledge_remember`와 같다. 실패 항목이 있어도 나머지는 반영된다. 같은 요청을 다시 보내면 모두 `duplicate`.
- 일괄 연결은 링크마다 `linked`/`exists`/오류를 돌려주고, 다시 보내도 링크·감사 기록이 늘지 않는다.
- 감사·이력·검색 색인·벡터 동기화·변경 알림이 단건과 같게 남는다.

## 2. 설계

| 도구 | 입력 | 항목 결과 |
|---|---|---|
| `knowledge_remember_many(space, items)` | `items`: 1–50개 `{subject, relation, target, fact, source}` | `{index, status, id?, revision?, ids?, code?, message?}`. status: `created`·`duplicate`·`conflict`·`ambiguous`·`deleted`·`error`(코드는 WO-06의 `INVALID_ARGUMENT` 등) |
| `knowledge_link_many(space, id, links)` | `links`: 1–50개 `{relation, target_id}` | `{index, status, relation, target_id, code?, message?}`. status: `linked`·`exists`·`error`(`NOT_FOUND`: 기록·대상 없음 또는 삭제, `INVALID_ARGUMENT`: 자기 연결·관계 이름) |

- 응답: `{space, results:[…], counts:{status: n}}`. 요청 자체 오류(항목 0개·50개 초과, 없는 공간)만 도구 오류로 낸다.
- 공간별 쓰기 잠금(`mutate`) 하나 안에서 항목을 순서대로 처리한다. 새로 생긴 기록마다 벡터 동기화, 요청당 변경 알림 1회.
- `Knowledge.link`는 새로 만든 링크인지 `created`를 함께 돌려준다(기존 동작에 필드 추가).
- MCP 요청 본문 상한 128KB는 그대로다.

### 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| B1 | 격리 DB `test_bulk.py` | 주체 하나에 ValidatedBy 대상 3개 | 3건 `created`, 재요청 3건 `duplicate` |
| B2 | 격리 DB | 같은 주체 Decision 두 항목, 기존 결정과 다른 결정 | 첫째 `created`(또는 기존과 `conflict`), 둘째 `conflict`에 첫째 ID·revision |
| B3 | 격리 DB | 민감정보 항목, 너무 긴 필드, 삭제된 사실 | 각각 `error`(INVALID_ARGUMENT)·`error`·`deleted`, 나머지는 반영 |
| B4 | 격리 DB | 일괄 연결: 새 링크 2, 이미 있음 1, 없는 대상 1, 자기 연결 1 | `linked`×2·`exists`·`error`(NOT_FOUND)·`error`(INVALID_ARGUMENT), 재요청 시 감사 기록 불변 |
| B5 | 단위 | 항목 0개·51개 | 요청 오류 |
| B6 | MCP `test_live.py` | 두 도구 계약, 감사 작성자, 검색에 반영 | 표대로 |
| L1 | 라이브 | 개발 서버에서 `kg knowledge_remember_many`·`knowledge_link_many` | 항목별 결과 |

## 3. 검증 결과 (2026-12-26)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| B1–B5 | 통과 | `test_bulk` 5(격리 FalkorDB) |
| B6 | 통과 | `test_live.bulk`: 항목 6개 → created 4·conflict 1·error 1, 재전송 duplicate, 검색 반영, 이력 작성자, 일괄 연결 linked·exists·error, 빈 요청 `INVALID_ARGUMENT` |
| 회귀 | 통과 | `dev.py verify` 종료 0(unittest 117) |
| L1 | 통과 | 개발 서버 `kg knowledge_remember_many`: ValidatedBy 2 created, 같은 주체 Decision 두 개 중 둘째 conflict, 민감정보 error → 재전송 duplicate 3·conflict 1·error 1. `kg knowledge_link_many`: linked 2·없는 대상 NOT_FOUND → 재전송 exists 2 |

구현 중 발견·수정: `kg` CLI의 자동 옵션이 객체 배열(`--items`, `--links`)을 문자열로 보내 서버가 거절했다. 객체 배열 옵션은 JSON(배열 하나 또는 옵션마다 객체 하나)으로 받는다. 문자열 배열(`--spaces`)은 그대로다. 일반 경로 `kg call TOOL --json '{…}'`도 쓸 수 있다.

## 운영 반영 (사용자 승인 2026-12-26)

WO-10과 KG-43을 함께 반영했다.

- 사전 점검: 운영 배포 파일이 직전 배포본과 일치. 백업 `knowledge-20261225T171200205771Z` 성공·격리 복구 검증(공간 26, Claim 17,929, 버전 17,997, 벡터 17,523).
- 롤백 사본 `~/.local/share/knowledge-backups/rollback-wo10-kg43-20261226T021237.tar.gz`(교체 전 파일, `web/package*.json`, `web/dist`, 0600). 새 파일: `test_bulk.py`, `web/src/graphForce.ts`, `web/src/graphForce.test.ts`.
- 배포: `graph.py`, `kg.py`(권한 0711 유지), `server.py`, `workflow.py`, 스킬 문서, 웹 소스·의존성 목록, 테스트. 운영 `web`에서 `npm ci`(d3-force 설치) → 빌드 → 웹 단위 15 통과, Python 단위 테스트 OK → `knowledge-service` 재시작.
- 점검(쓰기 없음): 서비스 active, 웹 200, MCP 도구 18개(`knowledge_remember_many`, `knowledge_link_many`), `kg doctor` 정상. 전역 `kg`로 빈 일괄 요청 → `INVALID_ARGUMENT`(아무것도 쓰지 않음). 운영 웹 실제 Chrome(읽기만): "Spine 몸통 울렁임" 검색 개요 34노드 겹침 0·화면 밖 0, 기록 열기와 자동 정리 겹침 0, 페이지 오류 0(`evidence/kg43-prod.png`).

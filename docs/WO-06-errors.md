# WO-06 에이전트가 조치할 수 있는 MCP 오류

상태: 기획 확정 · 설계 확정 · 구현 완료 · 라이브 검증 완료 · 운영 반영 완료 (2026-12-25)

## 1. 기획

### 현황

도구가 `ValueError`를 내면 MCP SDK가 이를 예상하지 못한 오류로 취급해 모델에게 `Error executing tool knowledge_update` 한 줄만 보낸다. 서버 안에는 "Revision conflict; read current record first" 같은 설명이 있지만 에이전트와 `kg` CLI에는 전달되지 않는다. 그래서 에이전트는 충돌·없는 기록·인자 오류·과부하를 구분할 수 없고, 재시도할지 판단할 근거가 없다.

### 목표

예상한 실패는 MCP 오류 상태(`isError`)를 유지하면서 고정 코드·짧은 설명·재시도 가능 여부·다음 동작을 JSON으로 전달한다. `kg` CLI는 같은 내용을 stderr JSON으로 내고 종료 코드 1을 유지한다. 예상하지 못한 오류는 지금처럼 일반 메시지만 보낸다(내부 경로·스택 비노출).

### 범위와 비범위

- 범위: `errors.py`(오류 분류), `graph.py`·`workflow.py`의 예외 종류, `server.py` 도구 래퍼, `kg.py` 출력, 스킬 문서 안내.
- 비범위: 권한 거부(`SPACE_ACCESS_DENIED`)는 KG-42로 인증·공간 권한이 없어 발생하지 않는다. LAN 밖·Origin 거부는 MCP 이전의 HTTP 403이다. HTTP 429(요청 상한)는 기존대로 `Retry-After`. 웹 API의 상태 코드는 바꾸지 않는다.

### 완료 기준

MCP와 CLI 양쪽에서 코드와 다음 행동을 식별할 수 있다. 충돌·실패 후 기록과 revision이 변하지 않는다. 서버는 어떤 오류도 자동 재시도·자동 덮어쓰기하지 않는다.

## 2. 설계

오류 본문: `{"code", "message", "retryable", "next"}`. `message`는 서버가 직접 만든 고정 문장만 담는다. MCP SDK가 오류 문장 앞에 `Error executing tool <name>: `을 붙이므로 MCP 응답 텍스트는 `Error executing tool <name>: {JSON}`이다. `kg` CLI는 이 JSON을 꺼내 stderr에 `{"error": message, "tool", "code", "retryable", "next"}`로 낸다.

| code | 발생 | retryable | next |
|---|---|---|---|
| `INVALID_ARGUMENT` | 이름·길이·범위·조합 오류(`replaces`만 전달, 자기 링크, 잘못된 공간 이름, 민감정보 의심 등) | false | 인자를 고쳐 다시 호출. 같은 인자로 재시도 금지 |
| `REVISION_CONFLICT` | 기대 revision이 현재와 다름 | false | `knowledge_read`로 최신본을 읽고 비교한 뒤, 의도가 유지될 때만 그 revision으로 다시 요청. 추측한 revision 금지 |
| `NOT_FOUND` | 없는 공간·기록·버전·링크, 바꿀 대상 없음 | false | 공간과 ID를 확인하고 검색으로 다시 찾기. 대체 기록을 자동 생성하지 않음 |
| `DELETED` | 삭제된 기록·버전에 대한 조회·변경·링크 | false | `knowledge_history`로 확인하고, 의도한 경우에만 `knowledge_restore` |
| `OVERLOADED` | 동시 검색 상한 초과 | true | 약 1초 후 한 번 재시도. 계속되면 중단하고 보고 |

구현: `errors.py`에 `ValueError` 하위 클래스 `Conflict`·`NotFound`·`Deleted`(기존 `except ValueError`와 웹 API 매핑은 그대로 동작). `server.py`의 모든 도구를 래퍼로 등록해 `ValueError`·`hybrid.Busy`를 `ToolError(JSON)`로 바꾼다. 그 밖의 예외는 SDK 기본 처리(일반 메시지).

### 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| E1 | 단위 `test_errors.py` | 분류: 각 하위 클래스, 일반 `ValueError`, `Busy`, 그 밖 예외(분류 안 함) | 표대로 |
| E2 | MCP `test_live.py` | 오래된 revision 수정 | `REVISION_CONFLICT`, 기록 revision·본문 불변 |
| E3 | MCP | 없는 ID 조회, 없는 공간 검색 | `NOT_FOUND` |
| E4 | MCP | 삭제된 기록 수정·링크 | `DELETED` |
| E5 | MCP | `knowledge_remember`에 `replaces`만 전달, 범위 밖 limit | `INVALID_ARGUMENT`, 기록 생성 없음 |
| E6 | CLI(`kg.py`, 격리 서버) | 오래된 revision 수정 | 종료 1, stderr JSON에 `code`·`retryable`·`next` |
| E7 | 회귀 | 웹 409·400 응답, 기존 테스트 | 변화 없음 |

## 3. 검증 결과 (2026-12-25)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| E1 | 통과 | `test_errors` 4 |
| E2–E5 | 통과 | `test_live.errors`: 충돌 후 revision 2·본문 불변, 없는 ID·없는 공간 `NOT_FOUND`, 삭제 기록 수정 `DELETED`·링크 `NOT_FOUND`, `replaces`만 전달 `INVALID_ARGUMENT`(기록 생성 없음), 범위 밖 limit `INVALID_ARGUMENT` |
| E6 | 통과 | 격리 서버에 `kg.py knowledge_update` 오래된 revision: 종료 1, stderr `{"error","tool","code":"REVISION_CONFLICT","retryable":false,"next"}` |
| E7 | 통과 | `dev.py verify` 종료 0(unittest 96 OK, 브라우저 충돌·복원 PASS, 50 클라이언트) |
| 라이브 | 통과 | 개발 서버(LAN 18743): 원시 MCP `tools/call`이 `isError:true`와 `NOT_FOUND`·`INVALID_ARGUMENT` 본문을 반환. `kg` CLI 충돌 출력 확인, 기록 revision 불변 |

구현 중 발견: `kg.py`의 `fail(message, code, **extra)`가 추가 항목 `code`와 이름이 겹쳐 오류 출력 대신 `TypeError`로 끝났다(기존 MCP 프로토콜 오류 경로도 같은 문제). 매개변수를 `exit_code`로 바꿨다.

남은 점: 운영 OMP 세션에서의 표시는 운영 반영 후 확인한다. 웹 API 상태 코드(409/400)는 바꾸지 않았다.

## 4. 운영 반영 (2026-12-25)

WO-05와 함께 반영했다(백업·롤백 사본은 [WO-05](WO-05-dedupe.md) 5절). 운영 확인: 원시 MCP `knowledge_read` 없는 ID → `isError:true`, `NOT_FOUND` 본문. 전역 `kg knowledge_update` 없는 ID → 종료 1, stderr `code: NOT_FOUND`, `retryable: false`. `kg doctor` 정상.

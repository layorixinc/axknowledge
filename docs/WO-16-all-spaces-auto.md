# WO-16 외부 검색 허용을 전체 공간으로, 기본 방식 auto

상태: 구현 완료 · 운영 반영 완료 (2026-12-26)

근거: [WO-15](WO-15-search-modes.md) 6절 "남은 제약", 사용자 결정 2026-12-26("허용공간을 전체로 넓혀줘. 기본값은 auto로 해줘").

## 1. 기획

- **허용 공간:** 지금 `gamestudio`만 허용돼 있어서, 여러 공간을 함께 검색하는 `kg recall`이 항상 local로 실행됐다. **모든 공간**을 외부 검색(임베딩·Jev 판정)에 허용한다. 나중에 만들어질 공간(`kg init`, `space_create`)도 자동으로 포함한다.
- **전송 범위:** 사용자가 승인했다.
  - 임베딩: 각 기록의 요약(`compact`, 640자, URL·경로·긴 토큰 제거)과 질의가 OpenRouter로 간다.
  - auto 판정: 질의와 후보 기록 발췌(최대 8건)가 Jev로 간다.
  - 민감해 보이는 질의(`redact`·`sanitize`가 바꾸는 질의)는 지금처럼 local로 처리한다.
- **기본값:** MCP `knowledge_search`, `kg knowledge_search`, `kg recall` 모두 `auto`. 웹 UI는 `local`을 유지한다.
- **비용:**
  - 새로 허용되는 공간의 기록 약 410건을 처음 한 번 임베딩한다. 0.01 USD/1M 토큰이라 무시할 수준이다.
  - 질의당 약 0.00004 USD(WO-15 실측).

## 2. 설계

- 정책 파일 `external-spaces.json`에 `["*"]`를 쓰면 전체 공간을 뜻한다. 다른 이름과 섞으면 거부한다.
- 순수 함수 `hybrid.allowlist(policy) -> (spaces, everything)`.
- `server.py`의 동작:
  - `everything`이면 시작할 때 `engine.sync.spaces`를 현재 모든 공간으로 채운다. 그다음 `sync.start()`의 재조정이 벡터가 없는 기록을 임베딩한다.
  - `space_create` 뒤에 그 공간을 추가한다.

### 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| A1 | 단위 | `allowlist(["*"])`, `allowlist(["gamestudio"])`, `allowlist(["*","a"])`, `allowlist("x")` | 전체 / 목록 / 거부 / 거부 |
| A2 | 회귀 | `dev.py verify` | 통과(정책 파일 없음 → local) |
| L1 | 운영 | 재시작 후 | 벡터 = 전체 현재 기록, `kg recall`이 `mode=auto` |

## 3. 결과 (2026-12-26)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| A1 | 통과 | `test_flight` `Allowlist` |
| A2 | 통과 | `dev.py verify` 138 OK(정책 파일 없음 → local) |
| L1 | 통과 | 아래 운영 점검 |

### 반영 중 발견한 결함: 벡터 동기화 작업이 조용히 멈춤
- **증상:** 정책을 `["*"]`로 바꾸고 재시작했다. 그런데 새로 허용된 공간 기록 중 38건(`development` 24, `research:benchmarks` 14)이 끝내 임베딩되지 않았다.
- **원인:** 어떤 기록 본문에 `http://localhost:PORT/...` 같은 자리표시 포트가 있었다. 이때 `import_studio.redact()`의 `_url`이 `ValueError`를 냈다(`urlsplit(...).port`가 지연 평가된다). `Sync.run`은 `Unavailable`만 잡는다. 그래서 동기화 작업 전체가 예외로 끝났고 **이후 모든 벡터 갱신이 멈췄다.** 로그도 남지 않았다.
- **같은 위험:** 같은 함수가 auto 판정 발췌(`redact(state)`)와 질의 검사에도 쓰인다. 그런 기록이 판정 후보에 오르면 검색이 실패할 수 있었다.
- **수정:**
  - `_url`이 포트를 `try` 안에서 읽는다. 잘못된 포트면 `<url>`로 치환한다.
  - `Sync.run`이 예상 밖 예외를 로그(`Vector sync failed`)로 남기고 60초 뒤 재시도한다.
  - 회귀 테스트 `test_search.test_redact_tolerates_placeholder_ports`를 추가했다(수정 전 실패 확인).
  - 운영 전체 공간의 현재 기록 17,946건이 모두 `compact()`를 오류 없이 통과한다(읽기 전용 확인).

### 운영 반영 (사용자 승인 2026-12-26)

- **사전 점검:** 차이 없음.
- **백업:** `knowledge-20261226T063820482359Z`(격리 복구 검증 통과).
- **롤백 사본:**
  - `rollback-wo16-20261226T153820.tar.gz`(코드 + 이전 `external-spaces.json` `["gamestudio"]`)
  - `rollback-wo16b-20261226T154234.tar.gz`(동기화 수정 전 파일)
- **정책:** `~/.local/share/knowledge-service/external-spaces.json` = `["*"]`(0600).
- **배포 파일:** `server.py`, `hybrid.py`, `kg.py`, `skills/knowledge/SKILL.md`, `import_studio.py`, `sync_vectors.py`, `test_flight.py`, `test_search.py`.
- **점검:**
  - 27개 공간의 현재 기록 17,946건 = 벡터 17,946건. 없는 것 0, 낡은 것 0.
  - 웹 200.
  - gamestudio 루트에서 `kg recall`(검색 범위 `gamestudio, development, common`)이 `mode=auto`, `evidence=selected_first`로 동작했다.
  - `projects/kg-handoff-trial`에서 `kg recall`의 1위가 세션 A 결정 `91dd5933`이었다.
  - `project:energyblast`에서 "고도 4.8로 개발하는 거 맞지?"의 1위가 현재 결정 `db381cd6` r2였다.
  - 외부 호출 카운터: 임베딩 3, 판정 3, 오류 0, 실패 0.

### 전체 공간 허용 후 측정

`eval_modes.py --external <27개 공간>`. 요청 132회, 0.0019 USD.

| 세트 | local | hybrid | auto |
|---|---|---|---|
| 기존 공개 (Hit@1/3/5, MRR) | 5/7/8, 0.760 | 5/6/8, 0.744 | **6/7/8, 0.844** |
| 기존 별도 | 5/8/8, 0.792 | **8/8/8, 1.000** | **8/8/8, 1.000** |
| 공개 변형 | 1/1/1, 0.250 | 1/2/3, 0.438 | **3/3/3, 0.750** |
| 독립 v1 | 10/13/16, 0.604 | 12/19/19, 0.758 | **16/19/19, 0.867** |
| 지연 중앙값 | 23–46 ms | 0.9–1.5 s | 1.1–1.5 s |

`gamestudio`만 허용했을 때(WO-15) auto의 독립 결과는 14/18/19, MRR 0.796이었다. 전체 허용 후 16/19/19, 0.867이다.

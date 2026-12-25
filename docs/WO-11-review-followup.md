# WO-11 GameStudio 검수 반영: 평가 지표·스킬 문구·Q 관계·에이전트 재검색 시험

상태: 기획 확정 · 에셋 완료 · 설계 확정 · 구현 미착수 · 라이브 검증 미착수

근거: [검수 회신](GameStudio-review-20261226-response.md) R1·R2·R4·R5. R3(검색 개선)은 [WO-12](WO-12-search-normalization.md).

## 1. 기획

### 1.1 평가 실행기 (R1, R4 지표 보완)

`eval_search.py`의 문제를 코드에서 확인했다(2026-12-26).

| 문제 | 위치 | 결과 |
|---|---|---|
| 정답 판정이 ID 앞부분만 비교한다 | `direct()` | revision이 다른 기록도 정답으로 센다. 정답 판정 이후 기록이 바뀌어도 알 수 없다 |
| AUC를 모든 질문에 걸쳐 합산한다 | `totals()` | 점수는 같은 검색 안에서만 비교할 수 있는데, 질문 간 점수 범위 차이가 AUC를 왜곡한다 |
| `delivered`가 첫 페이지에 정답 ID만 있어도 성공이다 | `evaluate()` | 본문이 잘려 근거 문장이 빠져도 성공으로 센다 |

완료 기준:
- 정답 객체에 `revision`이 있으면 ID와 revision이 모두 같아야 관련으로 센다.
- 정답 ID의 현재 revision을 판정한 정답 항목이 없거나 기록이 삭제됐으면, 그 문항은 자동 채점하지 않는다. 대신 `recheck`로 표시하고 분모에서 뺀다.
- AUC는 질문마다 계산해 단순 평균을 낸다. 계산할 수 없는 질문 수를 함께 보고한다.
- 전달은 두 가지로 나눈다. `delivered_record`(첫 페이지에 정답 기록이 있음)와 `delivered_evidence`(첫 페이지 응답 본문에 그 정답의 `evidence` 문장이 실제로 있음)다.
- 비교 조건(`limit`=5, `depth`=10, `budget`=16000)을 고정하고 보고서에 남긴다.

### 1.2 독립 세트 v1 (R1)

- 질문은 유지한다. 판정은 관련/무관 두 가지다.
- 회신 표에 따라 G01·G05·G10의 누락 관련 기록을 재검토한다. 같은 오류·현상임을 식별할 수 있는 기록은 원인 설명이 없어도 관련으로 추가한다. 다른 실패 사례는 제외한다. 각 추가 항목의 ID·revision·인용 문장을 운영 그래프에서 읽기로 대조한다.
- G08은 답안에 "시험 빌드용 임시 수치"라는 조건을 넣는다.
- G11·G12·D11·D12는 답 없음으로 유지한다. D11 답안에는 "실험하지 않았다고 단정하지 않는다"를 넣는다.
- 전체 정답의 ID·revision·`evidence`가 운영 현재본과 일치하는지 대조한다. 결과를 `version: v1`, `confirmed` 날짜와 함께 기록한다.
- 확정 후 같은 조건으로 기준선을 다시 측정한다. 독립 세트는 측정에만 쓰고 튜닝에는 쓰지 않는다.

### 1.3 스킬 문구 (R5)

`skills/knowledge/SKILL.md`에는 두 가지 모순이 있다.
- 19행의 "A failed call changed nothing"은 일괄 요청에 맞지 않는다.
- 21행의 "one at a time… Never link in bulk"는 `knowledge_link_many`와 충돌한다.

회신 문구로 바꾸고, `knowledge_remember`·`knowledge_remember_many` 선택 기준과 상태별 후속 조치를 넣는다.

### 1.4 Q 관계 6건 운영 등록 (R2, 사용자 승인 2026-12-26)

출발점은 Spine-A-BF.md:217 Q 절(`821e92f7`)이다.

| 관계 | 대상 |
|---|---|
| BuildsOn | N |
| BuildsOn | P |
| Explains | O |
| Explains | P |
| ComparedWith | N |
| ComparedWith | P |

- 등록 직전에 `knowledge_suggest_links`로 후보 ID·revision·근거 문장을 다시 확인한다. 후보와 다른 항목은 원문 근거를 읽고 판단한다. 근거가 없으면 등록하지 않고 보고한다.
- `knowledge_link_many`로 한 번에 등록한다. 결과를 항목별로 확인한다.
- `knowledge_neighbors`(방향·중복)와 `knowledge_audit`(작성자 `wo11-r2`)로 확인한다.
- N 선호, T1의 N 재사용, BB의 BA 제약은 등록하지 않는다.

### 1.5 WO-09 B 에이전트 재검색 1차 시험 (R4, 사용자 승인 2026-12-26)

공개 변형 4문항([wo09-public](../eval/wo09-public.json))을 각각 **새 OMP 세션**에서 실행한다.

| 항목 | 설정 |
|---|---|
| 세션 | `omp -p --no-session --no-rules --no-context-files --no-skills --skill <시험 스킬> --only-mcp kb --tools ""`. 빈 임시 작업 폴더에서 실행해 기존 대화·정답표·저장소를 볼 수 없게 한다 |
| 도구 | 시험용 읽기 전용 MCP 프록시 `kb`(운영 8742로 전달) 하나만 둔다. 노출 도구는 `knowledge_search`·`knowledge_read`·`knowledge_neighbors`·`knowledge_suggest_links`다. 검색은 `mode="local"`로 강제하고, 쓰기 도구는 없다 |
| 상한 | 질문당 검색 3회(최초 포함), 원문 조회 8회, 관계 조회 2회. 프록시가 초과 호출을 거절한다 |
| 비용 | 세션당 `--max-cost 1`(USD), `--max-time 10m`. 1차 최대 4 USD. 실측 비용·토큰·호출 수를 보고한 뒤, 나머지 40세션의 예산은 따로 결정한다 |
| 시험 스킬 | `eval/wo09b/SKILL.md`. 전역 스킬에 배포하지 않는다. 내용은 WO-09 B 규칙이다: 근거 확인 → 부족할 때만 재작성(한영·숫자·동의어 → 확인한 대상명) → `segment.previous/next`·직접 링크 → 근거 ID·revision·확인 범위를 붙여 답변. 점수만으로 답 없음을 판정하지 않는다 |
| 출력 | `--output-schema`로 `{answer, evidence:[{id, revision, quote}], scope, unanswered}`를 받는다 |

채점:
- **최종 근거 확보:** 답변 근거 ID·revision이 정답과 일치하는지(1.1과 같은 방식)를 본다.
- **답변:** 정답 핵심 주장과 대조한다. 과거와 현재 결정을 구분했는지, 근거 없는 단정이 없는지도 본다.
- **호출:** 호출 수·바이트·지연은 프록시 기록에서 얻는다.

스킬 개선으로 얻은 성과를 서버 순위 개선으로 보고하지 않는다.

## 2. 에셋

| 파일 | 내용 |
|---|---|
| `eval/wo09b/SKILL.md` | 시험 스킬 |
| `eval/wo09b/proxy.py` | 읽기 전용·상한·계측 MCP 프록시(stdio) |
| `eval/wo09b/run.py` | 문항마다 빈 임시 폴더에 프록시 설정을 만들고 `omp -p`를 실행해 결과를 수집한다 |

## 3. 설계

- `direct(doc, item)` → `gold_hit(doc, item)`: 정답 문자열은 접두사로, 객체는 `id`+`revision`으로 비교한다. `evidence` 문장 일치 판정은 정답 ID 목록이 비어 있지 않은 문항에도 유지한다(기존 공개 세트 호환).
- `recheck(store, item)`: 객체 정답의 ID별 현재 revision을 읽는다. 그 revision을 담은 정답 항목이 없거나 기록이 없거나 삭제됐으면 True를 반환한다.
- `auc_per_question(rows)`: 질문마다 `auc()`를 계산해 평균과 `n`(계산 가능 문항 수)을 낸다.
- `delivered_evidence`: 첫 페이지(`page(found, 0, budget-256)`) 결과 중 정답 기록의 응답 본문에 해당 정답의 `evidence`가 들어 있는지 본다(글자·숫자만, 대소문자 무시).

### 3.1 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| E1 | 단위 | 객체 정답 r2, 결과 같은 ID r1 | 무관 |
| E2 | 단위 | 문자열 접두사 정답 | 기존처럼 관련 |
| E3 | 단위 | 정답이 현재 revision을 담지 않음, 또는 삭제 | `recheck` |
| E4 | 단위 | 질문 A(점수 높음)·B(점수 낮음) 각각 완벽 분리 | 질문별 AUC 1.0. 합산 방식이면 1.0 미만 |
| E5 | 단위 | 첫 페이지에서 정답 본문이 잘려 근거 문장이 없음 | `delivered_record`=1, `delivered_evidence`=0 |
| P1 | 단위 | 프록시: 4번째 검색, 쓰기 도구 호출, `mode` 변경 시도 | 거절 / 도구 없음 / local로 강제 |
| L1 | 라이브 | R2 등록 후 이웃·감사 | 6링크, 작성자 `wo11-r2`, 재실행 시 `exists` |
| L2 | 라이브 | 1차 4세션 | 세션별 비용 ≤ 1 USD, 상한 준수, 보고서 |

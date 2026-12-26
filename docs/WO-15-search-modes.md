# WO-15 검색 방식별 품질·비용 비교(WO-09 F)와 벡터 동기화 점검

상태: 측정 완료 · 권고 1·2 운영 반영(2026-12-26) · 혼합 공간 검색의 hybrid 적용은 정책 결정 대기

근거: [WO-09](WO-09-agentic-search.md) F, 사용자 승인 2026-12-26(유료 호출 포함).

## 1. 기획

### 1.1 벡터 동기화 점검
- **의심:** 백업 기록의 벡터 수(17,522–17,523)가 기록 수(17,903 → 17,934)를 따라가지 못하는 것처럼 보였다.
- **확인할 것:**
  1. 운영 벡터 색인(`~/.local/share/knowledge-service/vectors.sqlite`, 모델 `qwen/qwen3-embedding-8b`)이 외부 허용 공간(`external-spaces.json` = `gamestudio`)의 현재 기록과 ID·revision 단위로 일치하는가.
  2. 변경 시 재임베딩(`Sync.changed` → `flush`)이 실제로 동작하는가.
- 운영 데이터는 쓰지 않는다. 색인은 읽기 전용으로 연다.

### 1.2 검색 방식 비교
| 방식 | 동작 | 외부 호출 |
|---|---|---|
| `local` | FTS·점수·그래프 | 없음 |
| `hybrid` | local + 질의 임베딩 벡터 검색, 순위 융합 | 임베딩 1 |
| `auto` | hybrid + Jev 1.16이 근거 하나를 맨 앞으로. 근거 부족이면 빈 결과(`insufficient`) | 임베딩 1 + 판정 1 |

- **세트:** 기존 공개 8, 별도 8, 공개 변형 4, 독립 v1 24(답 없음 4)를 모두 쓴다. 외부 호출은 `gamestudio` 공간 질문에만 일어난다. 다른 공간 질문은 `space_policy`로 local이 되며 따로 표시한다.
- **지표:**
  - 순위: Hit@1·3·5, MRR@5.
  - 지연: 중앙값·p95.
  - 외부 호출: 횟수, OpenRouter `usage.cost` 합계.
  - auto 판정의 기권: 답 없음 문항의 올바른 기권(`insufficient`)과 답 있는 문항의 잘못된 기권.
- **조건:** 운영 코드와 같은 `Engine`을 별도 프로세스에서 실행한다. 운영 DB는 읽기만 하고, 벡터 색인은 임시 복사본을 쓴다. 캐시 없이 각 방식을 한 번씩 실행한다. limit 5.
- **비용 예상:**
  - 임베딩 단가는 0.01 USD/1M 토큰이다. 질의 88회로 사실상 0에 가깝다.
  - Jev 판정은 44회 이하다. 단가는 응답의 `usage.cost`로 측정한다.
- **완료 기준:** 방식별 표와 함께 품질 대비 비용, 개선·악화 문항을 낸다. 품질 목표를 만족하는 가장 단순한 기본 정책을 권고한다. 자동 전환과 운영 적용은 별도 승인이다.

## 2. 설계

- `eval_modes.py`: `Engine(store, 임시 폴더, {"gamestudio"}, MeteredProvider())`를 만든다. `MeteredProvider`는 `Provider.request` 응답의 `usage.cost`와 지연을 누적한다. `Sync.start()`(재조정·쓰기)는 부르지 않는다.
- 문항별 기록: 방식, 실제 `mode`, `reason`, `evidence`, 상위 5 ID, 정답 순위, 지연, 비용.
- 순수 함수 `summarize(rows)`: Hit·MRR·지연 분위·비용·기권 통계.

### 2.1 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| M1 | 단위 | 답 없음 문항에서 auto가 빈 결과 | 올바른 기권 1 |
| M2 | 단위 | 답 있는 문항에서 빈 결과 | 잘못된 기권 1, 미적중 |
| M3 | 단위 | space_policy로 local이 된 문항 | 외부 비교 대상에서 분리 |
| L1 | 측정 | 44문항 × 3방식 | 표·비용 보고 |

## 3. 벡터 동기화 점검 결과

- **결론: 정상이다.** `gamestudio`의 현재 기록 17,524건과 벡터 17,524건이 ID와 revision까지 모두 일치한다. 없는 벡터 0, revision이 낡은 벡터 0, 남는 벡터 0. 모델은 `qwen/qwen3-embedding-8b` 하나다.
- WO-03에서 revision 2가 된 레거시 절 56건도 새 revision으로 다시 임베딩돼 있다. 변경 시 재임베딩(`Sync.changed` → `flush`)이 실제로 동작했다는 증거다. 색인 파일은 2026-12-26 05:02(증분 수집 이후)에 마지막으로 갱신됐다.
- **이전 경고는 잘못된 비교였다.** 백업의 `claims`는 26개 공간 전체 합계다. 벡터는 외부 허용 공간(`gamestudio`)에만 만든다. 다른 공간(`development`, `project:*`, `research:benchmarks` 등)에는 원래 벡터가 없다.

## 4. 방식 비교 결과 (운영 데이터 읽기 전용, 2026-12-26)

`eval_modes.py` 1회 실행에 OpenRouter 요청 93회, **총 0.0015 USD**를 썼다(임베딩 88, Jev 판정 44, 응답 `usage.cost` 합계).

| 세트 | 방식 | Hit@1 | Hit@3 | Hit@5 | MRR | 지연 중앙값 | 외부 대상 |
|---|---|---|---|---|---|---|---|
| 기존 공개 (8) | local | 5 | 7 | 8 | 0.760 | 45 ms | 0 |
| | hybrid | 5 | 6 | 8 | 0.744 | 2.0 s | 8 |
| | auto | 6 | 7 | 8 | 0.844 | 2.5 s | 8 |
| 기존 별도 (8) | local | 5 | 8 | 8 | 0.792 | 21 ms | 0 |
| | hybrid | 7 | 8 | 8 | 0.917 | 0.8 s | 5 |
| | auto | 7 | 8 | 8 | 0.917 | 1.0 s | 5 |
| 공개 변형 (4) | local | 1 | 1 | 1 | 0.250 | 21 ms | 0 |
| | hybrid | 1 | 2 | 3 | 0.438 | 0.9 s | 4 |
| | auto | 3 | 3 | 3 | 0.750 | 1.0 s | 4 |
| 독립 v1 (20+답 없음 4) | local | 10 | 13 | 16 | 0.604 | 32 ms | 0 |
| | hybrid | 10 | **18** | **19** | 0.688 | 0.8 s | 14 |
| | auto | **13** | 15 | 16 | **0.704** | 1.0 s | 14 |

- 독립 local 1위가 이번 실행에서는 10이다(`eval_search.py`는 9). 점수가 거의 같은 기록 사이의 순서 차이다(D10).
- **외부 대상:** 다른 공간 질문은 `space_policy`로 local로 실행된다. 독립 24문항 중 10문항, 별도 8문항 중 3문항이 여기에 해당한다. 이 문항들은 세 방식의 결과가 같다.
- **hybrid:** 독립 세트에서 상위 3이 13→18, 상위 5가 16→19로 오른다. 벡터 쪽에서만 찾은 문항은 G04(트라이포SR), G05(--scale), D08(허깅페이스 캐시)이다. 기존 공개 세트는 상위 3이 7→6으로 한 건 내려간다.
- **auto:** Jev가 근거를 골라 1위로 올리므로 1위가 가장 높다(독립 13, 공개 변형 3/4). 그러나 Jev가 "근거 없음(U)"이라고 판정하면 **결과를 모두 비운다**(`evidence=insufficient`).
  - 답 없는 문항: 4문항 중 3문항을 올바르게 비웠다. local은 1문항이다.
  - **답 있는 문항: 20문항 중 4문항을 잘못 비웠다.** G01, G10, D08, Huihui이고, 그중 G10과 Huihui는 local에서 1위였다. 이 때문에 auto의 상위 5는 hybrid보다 낮은 16이다.
- **지연:** local 20–45 ms, hybrid·auto 약 0.8–2.5 s.
- **비용:** 질의당 hybrid 약 0.000002 USD, auto 약 0.00004 USD. 품질 판단에서 비용은 무시할 수준이다.

## 5. 권고 (운영 적용은 별도 승인)

1. **에이전트 기본 방식 → `hybrid`:** 허용 공간에서 상위 3·5 재현율이 크게 오르고, 비용은 무시할 수준이며, 지연은 약 1초다. 운영 스킬과 `kg recall`의 local 안내를 바꿔야 한다. 웹 UI는 빠른 local을 유지해도 된다.
2. **`auto` 수정 후 재측정:** Jev가 U라고 판정해도 결과를 지우지 않는다. `evidence=insufficient` 표시만 남기면 1위 향상은 유지하면서 잘못된 기권(4/20)을 없앨 수 있다. 에이전트는 이 표시를 "근거 부족 가능성"으로 읽는다. 코드 변경이 필요하다.
3. **외부 허용 공간 확대 검토:** 독립 문항의 42%가 다른 공간이라 지금은 효과가 없다. `development`·`project:*`를 허용하면 해당 기록 본문(요약)이 OpenRouter로 전송된다. 그래서 공간별 민감도 판단이 먼저 필요하다(사용자 결정).
4. WO-14(긴 기록 문단 검색)는 local과 hybrid 모두의 1차 후보를 개선하므로 그대로 유효하다.

## 6. 권고 1·2 적용 (사용자 승인 2026-12-26)

### 기획
1. **에이전트 기본 방식을 `hybrid`로:** MCP `knowledge_search`의 기본값 `auto` → `hybrid`. CLI `kg knowledge_search` 기본값 `auto` → `hybrid`. `kg recall`은 `local` → `hybrid`. 웹 UI는 `local`을 유지한다. 허용 공간이 아니거나 민감해 보이는 질의는 지금처럼 자동으로 local이 된다. 공급자 장애 때도 local로 대체한다(`reason`에 표시).
2. **`auto`가 결과를 지우지 않게:** Jev가 근거 없음(U)으로 판정하면 결과는 hybrid 순서 그대로 두고 `evidence="insufficient"`만 표시한다. 근거를 고른 경우는 지금처럼 그 결과를 맨 앞으로 옮긴다(`selected_first`).
3. **스킬:** `kg recall`과 `knowledge_search` 안내를 hybrid로 바꾼다. `evidence=insufficient`는 "판정기가 직접 근거를 찾지 못했다는 신호"일 뿐 부재의 증거가 아니다.

### 테스트 시나리오
| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| H1 | 단위 (`test_flight`) | auto에서 판정이 None | 결과 유지, `evidence=insufficient`, 순서는 hybrid와 같음 |
| H2 | 단위 | MCP 기본값 | `knowledge_search` 기본 mode가 hybrid |
| H3 | 측정 | `eval_modes.py`로 auto 재측정 | 잘못된 기권 0, Hit@5 ≥ hybrid |
| H4 | 회귀 | `dev.py verify` | 통과 |

### 결과 (2026-12-26)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| H1 | 통과 | `test_flight` 11 OK. 판정이 None이어도 결과가 hybrid 순서 그대로 남고 `insufficient`가 붙는다 |
| H2 | 통과(약한 검증) | `test_live`: 기본 호출이 `space_policy`로 local이 된다. 시험 환경에는 허용 공간이 없어 hybrid와 auto를 구분하지 못한다. 운영 점검에서 기본값이 hybrid임을 확인했다(아래) |
| H3 | 통과 | `eval_modes.py --modes hybrid auto` 재측정. 0.0014 USD |
| H4 | 통과 | `dev.py verify` 136 OK |

수정된 `auto` 재측정 (Hit@1/3/5, MRR):

| 세트 | hybrid | auto(수정 후) |
|---|---|---|
| 기존 공개 | 5/7/8, 0.754 | **6/8/8, 0.854** |
| 기존 별도 | 7/8/8, 0.917 | 7/8/8, 0.917 |
| 공개 변형 | 1/3/3, 0.458 | **3/3/3, 0.750** |
| 독립 v1 | 10/18/19, 0.688 | **14/18/19, 0.796** |

- 잘못된 기권이 4에서 0으로 줄었다. 순위 지표는 모든 세트에서 hybrid 이상이다. 지연 중앙값은 hybrid보다 약 0.2초 길다. 비용은 질의당 약 0.00004 USD다.
- `insufficient` 신호의 정확도(외부 판정된 31문항): 답 없음 2/2에 표시됐다. 답 있음 29개 중 4개에도 표시됐다(오경보 14%). 그래서 부재의 증거로 쓸 수 없고, 다시 읽거나 재검색하라는 신호로만 쓴다.

### 운영 반영 (사용자 승인 2026-12-26)

- **사전 점검:** 차이 없음.
- **백업:** `knowledge-20261226T062725420456Z`(격리 복구 검증 통과).
- **롤백 사본:** `rollback-wo15-20261226T152724.tar.gz`.
- **배포 파일:** `server.py`, `hybrid.py`, `kg.py`(실행 권한 유지), `skills/knowledge/SKILL.md`, `test_flight.py`, `test_live.py`. 운영 폴더에서 `test_flight` 통과 후 재시작했다.
- **점검:**
  - 서비스 active, 웹 200.
  - `kg knowledge_search --mode auto`(gamestudio)가 `mode=auto`, `evidence=insufficient`를 반환하면서 결과 4건을 유지했다.
  - 외부 호출 카운터: 질의 임베딩 1, 판정 1. 공급자 오류 0.

### 남은 제약: 혼합 공간 검색은 여전히 local

`Engine`은 검색 공간이 **모두** 허용 공간일 때만 외부 호출을 한다(`sync.spaces.issuperset(spaces)`).
- `kg recall`은 작업 폴더의 전체 범위(gamestudio 루트에서는 `gamestudio, development, common`, 프로젝트에서는 `project:*`까지)를 함께 검색한다.
- 그래서 운영 점검에서도 `kg recall`은 `space_policy`로 local이었다. hybrid는 MCP에서 `spaces=["gamestudio"]`만 지정할 때 적용된다.
- 해결안:
  - (a) 허용 공간만 hybrid로 검색하고 나머지는 local로 검색한 뒤 합친다. 판정(auto)에는 허용 공간 기록만 보낸다.
  - (b) 허용 공간을 넓힌다(권고 3).
- 둘 다 외부 전송 정책을 바꾸는 일이므로 사용자 결정이 필요하다.

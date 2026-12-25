# Knowledge Studio 현재 구현 검토 요청 (GameStudio용)

2026-12-26 · 작성: Knowledge Studio 개발본(`~/PROJECTS/knowledgestudio`) · 대상: GameStudio 검수자

운영 서버(`http://192.168.219.105:8742/`, MCP `/mcp`)에 현재 반영된 기능과 남은 판단을 한곳에 모았다. 세부 설계·검증 기록은 각 문서 링크를 따른다. 이 문서의 수치는 운영 데이터를 읽기만 해서 잰 값이다.

## 1. 한눈에 보기

| 영역 | 상태 | 핵심 |
|---|---|---|
| 조각 이어 읽기 (WO-03) | 운영 | 긴 원문을 나눈 기록에 `segment.previous/next`. 레거시 절 56건 재매핑 |
| 자연어 검색 (WO-04) | 운영 | 조사·어미·질문 표현 정리, 한영 별칭, 원인 질문 우대, 드문 코드 보존 |
| 중복 묶기 (WO-05) | 운영 | 같은 파일의 다른 형태·완전 동일 사본을 대표 1건 + `alternates` |
| 오류 코드 (WO-06) | 운영 | 실패 시 `code`·`retryable`·`next` |
| 관계 추천 (WO-07) | 운영 | `knowledge_suggest_links`(읽기 전용). 운영 링크는 아직 0건 |
| 두 세션 인수 시험 (WO-08) | 개발 시험 | 격리 환경에서 등록·검색·충돌·재시작·Storage 분리 통과 |
| 검색 점수·과거 버전·검색 옵션 (WO-09) | 운영 | `score`·`matched`·`unmatched`, `revisions="all"`, 웹 옵션 |
| 일괄 등록·연결 (WO-10) | 운영 | `knowledge_remember_many`, `knowledge_link_many` |
| 그래프 자동 배치 (KG-43) | 운영 | d3-force 자동 배치, "자동 정리" 버튼 |
| 증분 수집·백업 (WO-02) | 운영 | 매시간 증분, 매일 04:30 백업 재개 |
| 인증·공간 권한 | 없음 (KG-42) | LAN 안에서는 누구나 읽고 쓴다. 보안은 후속 과제 |

## 2. MCP 도구 (운영 18개)

| 도구 | 비고 |
|---|---|
| `space_list`, `space_create` | |
| `knowledge_write`, `knowledge_remember` | 단건 등록. 결정(Decision·Preference)은 주체당 하나, 대체는 `replaces`+`revision` |
| **`knowledge_remember_many`** | 1–50건. 항목마다 `knowledge_remember`와 같은 검사. 결과 `created`·`duplicate`·`conflict`(기존 ID·revision)·`ambiguous`·`deleted`·`error`. 대체 없음. 재전송 안전 |
| `knowledge_read` | `segment`(document, index, total, previous, next). 긴 본문은 `next_offset` |
| `knowledge_search` | 아래 3절 |
| `knowledge_update`, `knowledge_delete`, `knowledge_restore`, `knowledge_history`, `knowledge_audit`, `knowledge_metrics` | |
| `knowledge_link`, `knowledge_unlink` | 결과에 `created`(새 링크 여부) 추가 |
| **`knowledge_link_many`** | 한 기록에서 1–50개 대상. `linked`·`exists`·`error` |
| `knowledge_neighbors` | 직접 링크와 공유 엔티티 |
| **`knowledge_suggest_links`** | 같은 문서 안 절 코드(N, O, P …)가 본문에 언급된 문장을 근거로 관계 후보. 저장하지 않음 |

실패 응답 형식: `Error executing tool <이름>: {"code", "message", "retryable", "next"}`. 코드는 `REVISION_CONFLICT`·`NOT_FOUND`·`DELETED`·`INVALID_ARGUMENT`·`OVERLOADED`(이것만 재시도 가능)다. 전역 `kg`는 같은 내용을 stderr JSON으로 내고 종료 코드 1을 돌려준다.

## 3. 검색 동작

`knowledge_search(query, spaces, limit=8, relation=None, mode="auto", offset=0, budget=12000, revisions="current")`

- **결과 필드:** `score`, `matched`(질문 단어 중 기록에 있는 것), `unmatched`(없는 것). 대체 형태가 있으면 `alternates`, 조각이면 `segment`, 과거 버전이면 `superseded`·`current_revision`.
- **점수의 뜻:** 확률이 아니라 가점의 합이다. 1을 넘을 수 있고 상한이 없다. **같은 검색 안에서만** 비교한다. 구성은 이렇다.
  - 기본: 단어 일치율 + 0.38×개념 일치율, 긴 본문은 밀도로 낮춘다.
  - 가점: 1차 후보 순위 ×0.45, 붙은 단어 쌍 +0.1, 의도·주제 일치 +0.55, 원인 서술 +0.45, 그래프 이웃 +0.12/+0.35.
  - 감점: 색인·요약 페이지, 드문 코드 없음, 과거 버전.
  - 예: "Spine 몸통 울렁임" 1위 `d33f43ca` 1.705 = 일치 1.00 + 개념 0.38 + 후보 0.225 + 붙은 단어 0.10.
- **점수로 "답 없음"을 판정할 수 없다.** 답이 없는 질문의 1위 점수(예: Rokoko 질문 1.12)가 답 있는 질문과 겹친다. 대신 `unmatched`에 핵심 단어(이름·코드)가 있으면 근거가 아닐 가능성이 크다.
- **과거 버전 검색 `revisions="all"`:** 삭제되지 않은 기록의 과거 버전(운영 68건)도 찾는다. 과거본에는 벡터가 없어 항상 로컬 검색이다. 현재 결정으로 쓰지 말고 `knowledge_read(version=…)`로 확인한다. 예: `project:energyblast` "고도 4.8" → 현재 결정 r2(Godot 4.7.2)가 먼저, 과거 결정 r1(Godot 4.8)이 `superseded`로 다음에 나온다.
- **묶기 규칙(보수적):** 같은 파일의 레거시 절과 수집 조각(본문이 정확히 포함될 때), 또는 문자 단위로 완전히 같은 사본만 묶는다. 한 단어라도 다르면 묶지 않는다. 그래서 다른 버전·반대 결론은 따로 남는다. 압축본 `PLAN.md`와 현재 `PLAN.md`는 버전이 달라 묶지 않는다.
- **주의:** 같은 기록이라도 `limit`(요청 개수)에 따라 순위가 바뀔 수 있다. 후보 풀이 `limit`에 따라 커지기 때문이다.

## 4. 웹 화면 (Knowledge Studio)

- **검색 결과 행:** 제목 줄 왼쪽에 점수 알약, 셋째 줄에 일치/없음 단어와 과거본 표시(`이전 r1 · 현재 r2`). "최근 지식"·"휴지통" 목록에는 점수가 없다(검색어가 없으므로). 탭 아래에 안내가 나온다.
- **검색 옵션:** 관계 필터, 결과 수(10/25/50), 이전 버전 포함.
- **그래프:** 검색 개요와 기록 첫 화면을 d3-force로 자동 배치한다. 펼치기는 기존 노드를 움직이지 않는 고리 배치다. "자동 정리"는 전체를 다시 배치한다. 운영 실측에서 겹침 0이다.

## 5. 평가 현황

| 세트 | 문항(답 있음) | 1위 | 상위 3 | 상위 5 | 비고 |
|---|---|---|---|---|---|
| 기존 공개 | 8 | 5 | 7 | 8 | WO-04 기준선 유지 |
| 기존 별도 | 8 | 5 | 7 | 8 | |
| WO-09 공개 변형 | 4 | 0 | 0 | 0 | 첫 검색만. 재검색·이어 읽기(B)는 미구현 |
| 독립 초안 v0 | 24(20) | 12 | 15 | 16 | 첫 검색. 놓친 4문항 중 3개가 원인 질문 |

- 판정은 관련/무관 두 가지다(사용자 결정 2026-12-26). 등급 체계(Complete/Partial …)는 쓰지 않는다. 검색은 관련 결과를 위로 올리고 점수로 구분하는 데까지 책임지고, 답이 완전한지는 결과를 쓰는 쪽이 판단한다.
- 자료: `eval/wo04-questions.json`, `eval/wo09-public.json`, `eval/wo09-independent.json`(초안 v0), 실행기 `eval_search.py`.

## 6. GameStudio에 요청하는 검토

| # | 항목 | 필요한 판단 | 근거 문서 |
|---|---|---|---|
| R1 | 독립 평가 24문항 확정 | 질문이 실제 사용과 맞는지, 정답 기록이 "관련"으로 맞는지(관련/무관만), 답 없음 4문항이 정말 근거가 없는지. 맞지 않는 문항은 고치거나 바꾼다 | [WO-09A-eval](WO-09A-eval.md), `eval/wo09-independent.json` |
| R2 | 실험 관계 등록 (WO-09 E) | Q 절 관계 후보 6건(N 재사용, O·P 원인, N·P 비교 등)의 방향·근거를 보고 등록할 것만 승인한다. 운영 등록은 승인된 항목만 `knowledge_link`(또는 `knowledge_link_many`)로 한다 | [WO-07](WO-07-relations.md) |
| R3 | 검색 빈틈 우선순위 | 일치 정보로 드러난 문제 중 무엇을 먼저 고칠지. ① "뼈가·개야"처럼 떨어지지 않는 조사·어미 ② "고도"(Godot) 같은 한글 표기 별칭 ③ "4.8"이 `4`·`8`로 쪼개지는 버전 숫자 ④ 원인 질문 재현율 | [WO-09A-eval](WO-09A-eval.md) 운영 반영 관찰 |
| R4 | WO-09 B(에이전트 재검색) 진행 방식 | 새 OMP 세션으로 시험하려면 스킬 배포나 시험용 경로 허용이 필요하다. 문항 수 × 세션의 모델 비용 상한도 정해야 한다 | [WO-09](WO-09-agentic-search.md) |
| R5 | 일괄 등록 사용 규칙 | 에이전트가 일괄 등록을 언제 쓸지. 현재 스킬 안내: 주체 하나에 여러 근거, 항목별 결과를 보고 비생성 항목은 개별 처리 | `skills/knowledge/SKILL.md` |
| R6 | 임시 폴더 | `gamestudio/production/kg35-ycefYC/`(출처 불명, 사용자 결정으로 유지)가 증분 수집으로 기록 2건이 됐다. 필요 없으면 삭제를 결정한다 | [WO-02](WO-02-incremental.md) |

## 7. 직접 확인하는 방법

```bash
cd ~/PROJECTS/gamestudio     # 전역 kg는 운영 서버를 쓴다(KG_URL을 설정하지 않은 셸에서)
kg knowledge_search --spaces gamestudio --query "스파인에서 몸통이 울렁거리던 이유가 뭐였지?" --mode local --limit 5
kg knowledge_search --spaces project:energyblast --query "고도 4.8" --mode local --revisions all
kg knowledge_suggest_links --space gamestudio --id <Q 절 ID>
kg knowledge_read --space gamestudio --id <ID>      # segment.next/previous로 이어 읽기
```

웹: `http://192.168.219.105:8742/`에서 공간 `gamestudio` → 검색 → "검색 옵션"과 그래프 "자동 정리". 열려 있던 탭은 새로고침한다.

## 8. 제약과 미검증

- 인증·공간별 권한이 없다(KG-42). 쓰기 통제는 스킬의 승인 정책뿐이다.
- 일괄 등록·연결은 운영에서 쓰기 없이(빈 요청 거절만) 확인했다. 실제 등록 동작은 개발 서버에서 검증했다.
- `hybrid`·`auto`(외부 임베딩·판정)는 이번 변경에서 측정하지 않았다(유료 호출 미승인).
- 재매핑한 56건의 벡터 동기화는 따로 확인하지 않았다.

## 9. 백업·되돌리기

반영할 때마다 운영 백업(격리 복구 검증)과 교체 전 파일 롤백 사본을 `~/.local/share/knowledge-backups/`(0600)에 남겼다. 최신 롤백 사본은 다음과 같다.

| 파일 | 내용 |
|---|---|
| `rollback-ui-pill-left-20261226T021711.tar.gz` | 점수 알약 왼쪽 이동 |
| `rollback-wo10-kg43-20261226T021237.tar.gz` | 일괄 도구·자동 배치 |
| `rollback-wo09-20261226T013936.tar.gz` | 검색 점수·과거 버전 |

절차와 각 반영의 점검 결과는 해당 문서의 "운영 반영" 절에 있다.

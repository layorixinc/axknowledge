# WO-07 실험 간 근거 있는 관계 추천 (KG-40 연계)

상태: 기획 확정 · 에셋 완료 · 설계 확정 · 구현 완료 · 라이브 검증 완료(개발) · 운영 반영 완료 (2026-12-25)

## 1. 기획

### 현황 (2026-12-25, 운영 `gamestudio` 읽기 전용)

- 직접 관계 `LINK`는 0건이다. 같은 보고서의 절(N, O, P, Q …)은 모두 같은 문서 경로 엔티티를 공유한다. 그래서 `knowledge_neighbors`의 공유 엔티티로는 형제 절 전체가 같은 무게로 나오고, Q가 어느 절을 원인으로, 어느 절을 비교 기준으로 삼는지는 알 수 없다.
- 관계는 본문에 이미 적혀 있다. 예를 들어 Q 절에는 "O·P의 외곽 오차 최소화 과정에서 옷깃·벨트가 찌그러졌다", "전신과 몸통 확대는 모두 N·P·Q 순이다", "N의 재생 규칙을 유지한다"가 있다. 운영에서 절 코드(`N`, `BA`, `I-02`, `K0` 등)로 시작하는 제목은 `Spine-A-BF.md` 한 문서에 89건이다.

### 목표

에이전트가 한 기록에 대해 **본문에 근거가 있는** 관계 후보를 받는다. 후보를 검토해 승인한 것만 기존 `knowledge_link`로 만들고, `knowledge_unlink`로 취소하며, 이력은 기존 감사(Audit)로 남긴다. 승인 후에는 Q에서 `knowledge_neighbors`로 원인과 비교 기준을 바로 찾는다.

### 범위

- 읽기 전용 MCP 도구 `knowledge_suggest_links(space, id, limit)`. `kg knowledge_suggest_links`로도 실행된다.
- 후보 근거: 같은 출처 문서 안에서 대상 절의 코드가 현재 기록 본문에 언급된 문장. 문장에 나타난 단서로 관계 종류를 제안한다.
- 각 후보에 양쪽 기록의 ID·revision·출처·제목, 근거 문장, 근거 성격(측정/판단/서술)을 담는다.

### 비범위

- 자동 링크 생성, 운영 대량 링크, 외부 모델 판정, 문서 간(다른 파일) 추천, 웹 UI.
- 실험 이름 순서(N 다음 O)만으로 관계를 만드는 것. 본문 언급이 없으면 후보도 없다.

### 완료 기준

- 격리 DB에서 승인한 관계만 생성되고, 같은 승인을 반복해도 링크와 감사 기록이 하나다. 방향(근거를 말한 기록 → 언급된 기록)과 취소·감사 이력이 일치한다.
- 이미 연결된 후보는 다시 제안하지 않고, 취소하면 다시 제안한다. 삭제된 기록은 후보가 되지 않는다.
- 측정 근거와 사용자 판단 근거가 구분되어 표시된다.
- 승인 후 Q의 `knowledge_neighbors`에 원인(O·P)과 비교 기준(N)이 직접 링크로 나온다.
- 운영에서는 읽기 전용 후보 조회만 시험하고 링크를 만들지 않는다.

## 2. 에셋

| 파일 | 내용 |
|---|---|
| `test_relations.py` 내 `REPORT` | 합성 보고서 한 문서의 절 6개(N, O, P, Q, R, 다른 문서의 N). Q는 운영 Q 절과 같은 구조의 문장(원인·비교·유지·측정·사용자 판단)을 합성 문구로 담는다. R은 본문에 다른 절을 언급하지 않는다. 운영 원문은 복사하지 않는다 |

새 시각 자원은 없다(웹 UI 비범위).

## 3. 설계

### 3.1 순수 함수 `relations.py`

| 함수 | 동작 |
|---|---|
| `label(subject)` | 제목의 `"<접두>: "` 뒤 첫 토큰이 절 코드(`[A-Z][A-Z0-9]{0,3}`, 선택적 `-[A-Z0-9]{1,4}`)이고 뒤에 공백이 오면 코드. 예: `Spine: Q - …` → `Q`, `Spine: I-02 판정 — …` → `I-02`, `Spine: Spine 실험 보고서` → 없음 |
| `segments.source_file(source)` | 출처의 문서 파일. 수집 조각 `gamestudio:<path> chunk=…` → `<path>`, 레거시 `<path>:<line>`·`<path>:<line> part=i/n` → `<path>`. 그 밖은 없음 |
| `sentences(text)` | 줄바꿈·문장 끝(`.`, `!`, `?`)과 ` · `로 나눈다 |
| `mentions(sentence, code)` | 코드 앞뒤가 영문·숫자·`-`가 아닐 때만 언급(`A-BF`는 `A`·`BF` 언급 아님, `N의`·`N·P·Q`는 언급) |
| `kind(sentence)` | 단서 순서대로 `Explains`(원인·때문·탓·과정에서·문제·찌그러·변형·실패) → `ComparedWith`(비교·대조·대비·순이다·`→`) → `BuildsOn`(유지·기준·바탕·같다·재사용·고정) → `References` |
| `basis(sentence)` | `judgment`(사용자·선호·승인·판단·채택) 우선, 아니면 숫자+단위(`%`, `px`, `ms`, `시점`, `개`)면 `measurement`, 그 밖 `text` |
| `suggest(record, siblings, linked, limit)` | 기록 본문의 문장마다 형제 절 코드 언급을 찾아 (대상, 관계)별로 근거(최대 3문장, 문장당 300자)를 모은다. 자기 코드와 이미 같은 방향·관계로 연결된 쌍은 제외. 정렬: 근거 수 내림차순, 관계 순서(Explains, ComparedWith, BuildsOn, References), 대상 ID |

한 코드에 여러 기록(분할 조각)이 있으면 대표는 조각 번호가 가장 작고 출처 줄이 가장 앞선 기록이다.

### 3.2 그래프·MCP

- 검색 색인에 `files(id, file)` 표를 더한다(메모리 SQLite, 기록 추가·수정·삭제 시 `segments`와 같은 경로로 갱신). 운영 데이터·색인 형식 변경 없음.
- `Knowledge.suggest_links(space, id, limit=10)`: 삭제된 기록이면 오류. 같은 파일의 현재 기록을 읽고, 기존 나가는 LINK를 제외해 `relations.suggest` 호출. 응답 `{id, revision, source, file, candidates:[{relation, target:{id, revision, subject, source}, evidence:[{sentence, basis}]}]}`. `limit` 1..20.
- MCP `knowledge_suggest_links(space, id, limit=10)` 읽기 전용. 승인·취소는 기존 `knowledge_link`/`knowledge_unlink`(방향: 근거 기록 → 대상), 감사는 기존 `knowledge_audit`.

### 3.3 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| T1 | 단위 `test_relations.py` | 코드 추출(대시·`판정` 포함, 코드 아님), 파일 추출 3형식 | 표대로 |
| T2 | 단위 | 언급 경계: `A-BF`, `N의`, `N·P·Q`, `IK`(형제 아님) | 표대로 |
| T3 | 단위 | Q 합성 본문 → O·P `Explains`, N `ComparedWith`·`BuildsOn`, 근거 성격 측정/판단 구분 | 후보·근거 일치 |
| T4 | 단위 | R(언급 없음) → 후보 없음. 자기 코드·이미 연결된 쌍 제외, 조각 대표 선택, limit | 표대로 |
| T5 | 격리 DB `test_relations_db.py` | Q 후보에 양쪽 ID·revision·출처·근거 포함, 다른 문서의 N 제외 | 일치 |
| T6 | 격리 DB | 승인 2회 → LINK 1개·감사 1건, 재추천에서 제외, `neighbors(Q)`에 O·P·N | 일치 |
| T7 | 격리 DB | 취소 → 감사 link/unlink 순서·방향 일치, 다시 추천. 대상 삭제 시 후보 제외, 삭제된 기록 조회는 오류 | 일치 |
| T8 | MCP `test_live.py` | `knowledge_suggest_links` 응답 계약 | 후보 반환 |
| L1 | 라이브 | 개발 서버에 합성 보고서 등록 → `kg` CLI로 후보 조회 → 승인 → 이웃 확인 → 취소 → 감사 확인. 운영은 Q 후보 조회만(읽기) | 기대대로 |

## 4. 검증 결과 (2026-12-25)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| T1–T4 | 통과 | `test_relations` 11 |
| T5–T7 | 통과 | `test_relations_db` 4 (테스트마다 새 격리 FalkorDB) |
| T8 | 통과 | `test_live` 안의 `knowledge_suggest_links` 계약·limit 오류 |
| 회귀 | 통과 | `dev.py verify` 종료 0: unittest 92 OK, MCP 흐름, 50 클라이언트, 브라우저 PASS |
| L1 개발 | 통과 | 개발 서버(LAN 18743)에 합성 보고서 7건 등록 후 `kg` CLI: 후보 P·ComparedWith(근거 text·judgment·measurement), P·Explains, O·Explains, N·ComparedWith, N·BuildsOn → `Explains→O` 2회·`ComparedWith→N` 승인 → `neighbors(Q)`에 Q→N, Q→O 두 링크 → 재추천에서 두 쌍 제외 → `Explains→O` 취소 → 감사 link·link·unlink 3건(중복 승인은 1건) → O 다시 추천 |
| L1 운영(읽기) | 확인 | 개발 코드로 운영 DB를 읽기만 함, 링크 생성 없음. Q 절(`821e92f7`): N·BuildsOn(근거 3), P·Explains("[P 원인 대조]", "O·P의 외곽 오차 최소화 과정에서 옷깃·벨트가 찌그러졌다"), P·BuildsOn, O·Explains, N·ComparedWith·P·ComparedWith("N·P·Q 순이다"). Q 2조각(`b0dfb16c`): P·ComparedWith(측정 "IoU는 P 90.19%→Q 86.64%"). 첫 호출은 색인 생성 포함 5.9s, 이후 7ms |

### 남은 점

- 관계 종류는 문장 단서 규칙이라 틀릴 수 있다. 예: 운영 Q의 "P에서 몸통만 N의 고정 형태로 바꾸면 … 겹침이 부족해진다"는 시험 결과지만 `고정` 때문에 BuildsOn으로 제안된다. 그래서 자동 생성 없이 근거를 읽고 승인하는 구조다.
- 같은 문서 안 절 코드 언급만 본다. 문서 간 관계, 코드 없는 제목의 기록은 후보가 없다(운영에서는 `Spine-A-BF.md`의 89건이 대상).
- 운영 반영은 승인 후 별도 진행한다(`relations.py`, `segments.py`, `graph.py`, `server.py`, 스킬 문서; 데이터·색인 형식 변경 없음, 재시작만 필요). 운영 링크 생성은 에이전트가 건별 승인 후에만 한다.

## 운영 반영 (사용자 승인 2026-12-25)

WO-03·04·07을 함께 반영했다.

| 단계 | 결과 |
|---|---|
| 사전 점검 | 운영 배포 파일이 직전 배포(`fec51e3`)와 일치, 변경 없음 |
| 백업 | `knowledge-backup.service` 성공, 스냅샷 `knowledge-20261225T123531700202Z`(공간 26, Claim 17,908, 벡터 17,522), 격리 복구 검증 통과 |
| 롤백 사본 | `~/.local/share/knowledge-backups/rollback-wo030407-20261225T213608.tar.gz`(교체 전 기존 파일, 0600). 새 파일: `segments.py`, `relations.py`, `remap_legacy.py`, 테스트 5개 |
| 배포 | `server.py`, `graph.py`, `retrieval.py`, `vocabulary.json`, `import_studio.py`, `incremental.py`, `segments.py`, `relations.py`, `remap_legacy.py`, `skills/knowledge/SKILL.md`, 테스트와 `fixtures/wo03`. 웹 변경 없음(빌드 생략). 운영 디렉터리에서 `test_search test_segments test_relations test_incremental` OK 후 `knowledge-service` 재시작 |
| 점검 | 서비스 active, 웹 200, MCP 도구 16개(`knowledge_suggest_links` 포함). `kg` 검색: 원인 질문 → Q 절 1위, `FootSoldier 스켈레톤 가이드` → 정답 `d334da48` 3위. Q 관계 후보 6건(읽기), 링크 생성 없음 |

롤백: 서비스를 멈추고 롤백 사본을 운영 디렉터리에 풀고 새 파일 3개(`segments.py`, `relations.py`, `remap_legacy.py`)를 지운 뒤 재시작한다. 재매핑된 기록은 이전 코드에서도 읽히지만(출처 문자열만 다름) 이어 읽기는 사라진다.

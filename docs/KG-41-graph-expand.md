# KG-41 그래프 점진 확장

상태: 기획 확정 · 에셋 완료 · 설계 확정 · 구현 미착수 · 라이브 검증 미착수

## 1. 기획

### 배경

KG-38 그래프는 선택한 지식 하나를 중심으로 **1단계 이웃만** 그린다.

- 서버 `Studio.neighborhood()`는 직접 LINK와 엔티티 공유 이웃(20개씩)만 조회하고 깊이 인자가 없다. 직접 LINK는 페이지 없이 전부 반환한다.
- 그래프 노드를 누르면 그 노드로 중심이 **이동**하고 `GraphPanel`이 다시 생성되어 이전 탐색 결과가 사라진다.
- 동심원 배치는 중심/엔티티/지식 3단계만 표현한다. 엔티티 노드는 누를 수 없다.

### 목표

선택한 지식에서 시작해 사용자가 원하는 노드만 **펼쳐 누적**하며 여러 단계의 관계를 한 화면에서 탐색한다. 큰 허브에서도 화면과 서버가 감당 가능한 범위를 유지한다.

### 사용자 시나리오

1. 목록에서 지식을 고르면 그 지식이 **루트**가 되고 1단계 이웃이 그려진다(지금과 같음).
2. 그래프의 지식 노드를 누르면 편집 패널에 열리고, 아직 펼치지 않은 노드면 그 노드의 이웃이 **기존 그래프에 추가**된다. 루트와 기존 노드는 유지된다.
3. 엔티티 노드를 누르면 그 엔티티를 공유하는 지식들이 추가된다.
4. 이웃이 더 있는 노드는 "더 보기"로 다음 페이지를 추가한다. 직접 LINK도 페이지로 나뉜다.
5. "접기"는 선택한 노드가 펼쳐서 추가한 요소만 제거한다. 다른 경로로도 연결된 노드는 남는다. 그 노드에서 다시 펼친 하위 확장도 함께 정리된다.
6. 노드가 상한(300)을 넘게 되면 추가를 거부하고 접기를 안내한다.
7. 다른 클라이언트가 변경하면(변경 알림) 펼쳐 둔 상태를 유지한 채 다시 불러온다. 삭제된 노드는 사라지거나 삭제 상태로 표시된다.
8. 목록에서 다른 지식을 고르거나 "중심으로"를 누르면 그 지식을 루트로 새로 시작한다.

### 범위

- 웹 Studio API: `neighbors`에 직접 LINK 페이지와 중심 요약 추가, 엔티티 이웃 조회 `entity` 추가.
- 웹 UI: 누적 그래프 모델, 펼치기/접기/더 보기/중심으로, 노드 상한, 변경 알림 시 재구성, 범례.
- 개발 서버 데모 시드: 허브·다단계 체인이 있는 탐색용 데이터.

### 비범위

- MCP `knowledge_neighbors`와 CLI 변경(계약 유지).
- 서버 측 다단계(BFS) 조회(방식 B). 필요 시 별도 과제.
- 전체 그래프 렌더, 새 레이아웃 라이브러리 도입, 그래프 상태 저장/공유.
- KG-39/40(중복·모순 판정, 관계 추천).

### 완료 기준

- 루트에서 2단계 이상 펼친 상태가 화면에 유지되고, 루트는 바뀌지 않는다.
- 같은 노드를 반복해 펼치거나 다시 불러와도 노드·엣지가 중복되지 않는다.
- 접기 후 다른 경로로 연결된 노드는 남고, 고아가 된 하위 확장은 정리된다.
- 직접 LINK 45개인 허브에서 첫 화면은 20개만 받고 "더 보기"로 나머지를 받는다.
- 노드 상한 초과 시 추가하지 않고 안내한다.
- 변경 알림 후 펼친 상태가 유지되고 삭제/수정이 반영된다.
- 권한 없는 공간의 `entity`·`neighbors` 요청은 403.
- 기존 `dev.py verify` 브라우저 시나리오(편집·충돌·링크·삭제·복원·검색)가 계속 통과한다.

## 2. 에셋

| 에셋 | 파일 | 내용 |
|---|---|---|
| 색상 토큰·그래프 스타일 | `web/src/graphStyle.ts` | `COLOR` 토큰과 Cytoscape 스타일. 노드 클래스 `claim`, `entity`, `root`, `expanded`, `more`(펼쳤지만 남은 페이지 있음, 이중 테두리), `selected`(주황 테두리), `unknown`, `deleted`. 엣지 클래스 `link`(직접 연결, 화살표 실선), `member`(엔티티 공유, 점선). |
| 범례 | `web/src/GraphLegend.tsx`, `GraphPanel.css`의 `.gp-legend` | 같은 토큰으로 그린 SVG 견본. 노드 7종과 엣지 2종. 원문/라벨을 HTML로 삽입하지 않는다. |
| 데모 시드 | `seed_demo.py` (`dev.py serve`가 호출) | 기존 보행 3건·링크 1개 유지. 허브 `전투 시스템 설계 결정 턴제`에 직접 LINK 45개(20/20/5 페이지), `전투 시스템` 엔티티 공유 지식 30건, `월드 맵 → … → 전설 보상` 5단계 체인(엔티티 공유와 `다음` LINK). 격리 샌드박스 전용. |

시드 확인(개발 서버): 허브 `neighbors` 응답이 LINK 45개를 한 번에 반환한다. 이것이 이번 과제에서 고칠 무제한 응답이다.

## 3. 설계

### 3.1 Studio API (웹 전용, `studio.py`)

MCP `knowledge_neighbors`(`graph.py` `Knowledge.neighbors`)는 바꾸지 않는다. 권한 검사는 기존 `Studio.api`의 `allowed(space)` 경로를 그대로 쓴다(읽기 동작).

`neighbors(space, id, offset=0, limit=20, link_offset=0)`

| 필드 | 의미 |
|---|---|
| `center` | 중심 지식 요약 `{id, revision, subject, relation, target}`. 삭제됐으면 `null` |
| `links` | 직접 LINK `{id, relation, target_id}` 중 `link_offset`부터 최대 `limit`개. 정렬: `relation, startNode.id, endNode.id` |
| `links_more` | 다음 LINK 페이지 존재 |
| `shared_entities` | 기존과 동일(엔티티 공유, `offset`부터 `limit`개, 정렬 `entity, id`) |
| `more` | 다음 공유 페이지 존재(기존 의미 유지) |
| `nodes` | 이번 페이지에 등장한 다른 활성 지식 요약 |

- 검증: `0 ≤ offset, link_offset ≤ 1,000,000`, `1 ≤ limit ≤ 50`, 위반 시 400.
- 삭제된 중심: `center=null`, 나머지 빈 목록, `more=links_more=false`(기존과 같은 빈 응답 + `center`).
- 존재하지 않는 ID: 기존처럼 `store.read`의 `ValueError` → 400.

`entity(space, name, offset=0, limit=20)` (신규)

- `name`을 주체·대상으로 쓰는 활성 현재 버전 지식 `{claims: [{id, relation}], nodes, more}`. 정렬 `id`. 같은 범위 검증, `name`은 1–512자.
- 엔티티가 없으면 빈 목록(엔티티 존재 여부로 다른 정보가 새지 않는다).

둘 다 `self.store.locks[space]` 안에서 읽어 한 페이지가 같은 시점을 본다.

### 3.2 누적 그래프 모델 (`web/src/graphModel.ts`, 순수 함수)

```ts
type GNode = { id; kind: "claim" | "entity"; label; summary?; unknown?; deleted? };
type GEdge = { id; source; target; kind: "link" | "member"; label };
type Expansion = { kind; pages: Page[]; linkOffset; sharedOffset; linksMore; sharedMore };
type Model = { rootId; nodes: Map; edges: Map; owners: Map<elementId, Set<expansionId>>; expansions: Map<nodeId, Expansion> };
```

- 요소 ID(결정적): 지식 `<claim id>`, 엔티티 `e:<name>`, LINK `l:<from>|<relation>|<to>`, 엔티티 소속 `m:<claim id>|e:<name>`. 기존 `c:`/`s:` 두 종류는 방향과 무관한 `m:` 하나로 합쳐 같은 쌍의 중복 엣지를 없앤다.
- 소유권: 루트 노드는 `@root`가 소유한다. 확장 X가 추가하거나 다시 언급한 요소는 소유자에 X를 더한다. **X 자신의 노드에는 X를 소유자로 넣지 않는다**(접힌 상위 경로가 사라지면 X도 사라지게 하기 위해).
- `expandClaim(model, id, response, page)`, `expandEntity(model, entityId, response, page)`: 새 노드 수가 `MAX_NODES=300`을 넘으면 모델을 바꾸지 않고 `{refused: true}`. 응답의 `nodes`로 기존 노드 라벨·`unknown`을 갱신한다. `center=null`이면 노드를 `deleted`로 표시한다.
- `collapse(model, id)`: X 확장 기록과 X 소유권을 제거한 뒤, 소유자가 없는 노드·엣지와 끝점이 사라진 엣지를 지운다. 지워진 노드의 확장도 같은 방식으로 연쇄 제거한다. 루트는 남는다.
- `toElements(model, selectedId)`: Cytoscape 요소와 클래스(`claim/entity/root/expanded/more/selected/unknown/deleted`, `link/member`).
- `replayPlan(model)`: 변경 알림 때 다시 받을 `(노드, 페이지)` 목록. 삽입 순서(루트 먼저)로 재생하며, 재생 중 사라진 노드의 페이지는 건너뛴다.

### 3.3 UI 동작

- `main.tsx`: `root` 상태(`Summary | null`)를 둔다. 목록 선택, 개요(검색 결과) 그래프 클릭, 새 지식 생성이 루트를 바꾼다. 그래프 안의 노드 선택은 편집 패널만 바꾼다. `GraphPanel` `key`는 `root.id`(없으면 `overview`). 선택 해제/새 지식 시작은 루트를 비운다.
- `GraphPanel`: 마운트 시 루트를 1페이지 펼친다. 지식 노드 탭 → `onSelect(id)`, 펼치지 않았으면 펼침. 엔티티 노드 탭 → 펼침. 도구: 확대/축소/맞춤, 선택 노드 `더 보기`(남은 페이지)·`접기`(루트 제외), `중심으로`(선택 노드를 새 루트로), 상태 표시 `노드 n/300 · 펼침 m`.
- 배치: 첫 화면은 기존 동심원. 이후 확장은 새 노드만 확장한 노드를 중심으로 한 동심원(`boundingBox`를 그 노드 위치에 맞춤)으로 놓고 기존 노드 위치는 유지한다. 변경 알림 재구성 시 남아 있는 노드의 위치를 보존한다.
- 명시적 연결 목록: 선택한 지식에 닿는 모델의 `link` 엣지. 연결 추가/삭제 후 `onChanged` → 변경 알림 재구성으로 반영된다.
- 동시성: 요청마다 순번을 두고 늦게 도착한 이전 응답은 버린다. 재구성 중에는 펼치기/접기 버튼을 잠근다. 실패(403/400/네트워크)는 모델을 바꾸지 않고 오류만 표시한다.

### 3.4 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| S1 | 서버 | 직접 LINK 45개 허브, `link_offset` 0/20/40 | 20/20/5, `links_more` T/T/F, 합집합 45, 중복 0 |
| S2 | 서버 | `center` 요약, 삭제 후 `center=null` | 삭제 전 요약 일치, 삭제 후 빈 응답 |
| S3 | 서버 | `entity` 30건 공유, offset 0/20 | 20/10, `more` T/F, 정렬·중복 없음, 삭제된 지식 제외 |
| S4 | 서버 | 범위 위반 `limit=0/51`, 음수 offset, 빈 이름 | 400 |
| S5 | 서버 | 읽기 전용 토큰으로 허용 안 된 공간 `entity`/`neighbors` | 403 (`web/test.mjs`) |
| U1 | 모델 | 루트 펼침 → 자식 펼침 | 루트 유지, 노드 누적, 같은 응답 재적용 시 요소 수 불변 |
| U2 | 모델 | 두 경로로 연결된 노드에서 한쪽 접기 | 노드 유지, 접은 쪽 전용 노드만 제거 |
| U3 | 모델 | A 펼침 → A의 자식 B 펼침 → A 접기 | B 하위 확장까지 연쇄 제거, 루트 유지 |
| U4 | 모델 | 상한 초과 응답 | `refused`, 모델 불변 |
| U5 | 모델 | `center=null` | 노드 `deleted` 표시 |
| U6 | 모델 | 엔티티 펼침, `m:` 엣지 방향 무관 중복 제거 | 같은 쌍 엣지 1개 |
| U7 | 모델 | `replayPlan` | 루트 먼저, 페이지 순서 보존 |
| L1 | 라이브 | 개발 서버 허브에서 펼치기/더 보기/접기/엔티티/중심으로 | 노드 수 변화가 기대값과 일치, 콘솔 오류 없음 |
| L2 | 라이브 | 두 브라우저: B가 펼친 노드를 A가 수정·삭제 | B의 펼침 유지, 라벨 갱신·삭제 반영 |
| L3 | 회귀 | `web/test.mjs` 기존 흐름(편집·충돌·링크·삭제·복원·검색) | 통과 |

테스트 실행: 서버 `.venv/bin/python -m unittest test_graph_expand`(임시 FalkorDB), 모델 `npm --prefix web run unit`(Node 내장 테스트, 타입 제거 실행), 회귀 `dev.py verify`.

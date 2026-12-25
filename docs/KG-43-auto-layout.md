# KG-43 지식 그래프 자동 배치

상태: 조사 완료 · 후보 선정 · 설계 확정 · 구현 완료 · 라이브 검증 완료(개발) · 운영 반영 완료 (2026-12-26)

## 1. 기획

### 현황

| 화면 | 배치 | 문제 |
|---|---|---|
| 검색 결과 개요 | Cytoscape 기본 `cose` | 실데이터 개요 3개에서 노드 겹침 12–20쌍 |
| 기록 첫 화면(이웃) | `concentric` | 겹침은 없지만 고리가 매우 넓어(면적 대비 노드 비율 0.027) 화면 맞춤 시 글자가 작다 |
| 펼치기 | KG-41 고리 배치(`graphLayout.ts`) | 기존 노드를 움직이지 않고 새 노드만 빈 곳에 둔다. 유지 |

### 조사: 그래프 시각화 프로젝트와 배치 방식 (GitHub stars, 2026-12-26 GitHub API)

| 프로젝트 | stars | 라이선스 | 기본/대표 배치 |
|---|---:|---|---|
| d3 (`d3-force` 2,022) | 114,259 | ISC | 힘 기반(Barnes–Hut 반발, 링크 스프링, 충돌 반경). force-graph·3d-force-graph(6,716)가 사용 |
| Apache ECharts | 68,041 | Apache-2.0 | graph 시리즈 `force`·`circular` |
| xyflow (React Flow) | 39,494 | MIT | 내장 배치 없음. dagre·ELK·d3-force 연동 권장 |
| AntV G6 | 12,442 | MIT | force·fruchterman·forceAtlas2·dagre·radial·concentric |
| sigma.js (+ graphology 1,784) | 12,289 | MIT | ForceAtlas2(`graphology-layout-forceatlas2`) |
| Cytoscape.js (현재 사용) | 11,347 | MIT | cose·concentric·breadthfirst, 확장 fcose(190)·cola(171)·dagre(291)·elk(57) |
| Gephi | 6,742 | GPL-3.0 | ForceAtlas2·Fruchterman–Reingold·OpenOrd |
| dagre | 5,897 | MIT | 계층(Sugiyama) — 방향 비순환 그래프용 |
| vis-network | 3,657 | Apache-2.0 | Barnes–Hut·forceAtlas2Based 물리, 계층 |
| elkjs | 2,968 | EPL | 계층·stress·force |
| WebCola | 2,101 | MIT | 제약 기반(겹침 방지) |

지식 그래프는 순환이 있는 일반 그래프(LINK, 공유 엔티티)라 계층 배치(dagre·ELK)는 맞지 않는다. 주요 프로젝트의 일반 그래프 기본값은 힘 기반(d3-force, ForceAtlas2, Barnes–Hut)이다. 렌더러를 바꾸지 않는 범위에서 후보를 골랐다: Cytoscape 확장 `fcose`·`cola`, 렌더러와 무관한 `d3-force`·`ForceAtlas2`.

### 실측 (운영 데이터 모양, 읽기 전용 추출)

운영 `gamestudio`에서 화면과 같은 방식으로 그래프를 만들었다. 검색 결과 50건의 개요 3개(노드 57–62, 엣지 49–50)와 Q 절의 이웃 1개(노드 42, 엣지 41)다. 노드 크기는 `graphStyle`의 라벨 크기(10px, 최대 150px, 여백 8px)로 근사했다. 헤드리스로 3회 실행한 중앙값이다. 겹침은 노드 상자 쌍 수, 교차는 끝점을 공유하지 않는 엣지 쌍 교차 수, edgeCV는 엣지 길이 변동계수, fill은 배치 면적 대비 노드 면적 비율(클수록 촘촘하다)이다.

| 배치 | 개요 겹침 | 개요 교차 | 개요 fill | 이웃 겹침 | 이웃 fill | 시간 |
|---|---|---|---|---|---|---|
| cose (현재 개요) | 12–20 | 0 | 0.11–0.17 | 19 | 0.37 | 47–86ms |
| concentric (현재 첫 화면) | – | – | – | 0 | 0.027 | 21ms |
| fcose | 0 | 0–3 | 0.25–0.33 | 13–18 (간격 확대 2) | 0.40–0.50 | 15–52ms |
| cola | 0–1 | 0–2 | 0.22–0.25 | 0 | 0.25 | 395–1,641ms |
| ForceAtlas2 | 4–7 | 236–306 | 0.26–0.27 | 0 | 0.14 | 8–27ms |
| **d3-force (조정: 반발 −60, 링크 70, 중심 0.15, 충돌)** | **0** | **0–1** | **0.20–0.22** | **0** | **0.15** | 94–175ms |

펼치기(이웃 그래프의 한 노드에 새 노드 15개 추가, 기존 노드 고정): 현재 고리 배치는 1ms에 새 겹침이 없고 기존 노드를 움직이지 않는다. fcose 고정 제약은 겹침·교차가 늘었다(38ms). d3-force 고정은 고리 배치와 같은 결과를 181ms에 냈다.

### 결정

- 검색 결과 개요와 기록 첫 화면: **d3-force**(조정값). 네 그래프 모두 겹침이 없고 교차는 1 이하다. 첫 화면은 concentric보다 5배 촘촘하다. 가장 널리 쓰이는 힘 기반 방식이고 의존성 하나(ISC, 작은 크기)로 두 경우를 덮는다. fcose는 개요가 더 촘촘하지만 허브 이웃에서 겹쳤다.
- 펼치기: 현재 고리 배치 유지(즉시, 기존 노드 불변, 새 겹침 없음).
- **자동 정리** 버튼 추가: 펼치기를 거듭해 복잡해진 그래프 전체를 현재 위치에서 출발해 d3-force로 다시 배치한다. 사용자가 누를 때만 기존 노드가 움직인다.

### 완료 기준

자동 배치와 자동 정리 후 노드 겹침 0. 같은 입력이면 같은 배치(결정적). 펼치기는 기존 노드를 움직이지 않는다(KG-41 유지). 실제 Chrome에서 개요·첫 화면·자동 정리 확인.

## 2. 설계

- `web/src/graphForce.ts`: `forceLayout(nodes:{id,w,h,x?,y?}[], edges:{source,target}[]) → Map<id, Point>`. d3-force 헤드리스 400틱(반발 −60, 링크 70, x/y 0.15, 충돌 반경 = 상자 대각선/2 + 6, 3회 반복). 난수를 쓰지 않는다(초기 위치는 주어진 좌표 또는 d3의 결정적 나선 배치).
- `GraphPanel.tsx`: 개요(`cose`)와 첫 화면(`concentric`)을 `forceLayout`으로 교체. 노드 크기는 렌더된 상자에서 읽는다. 도구 막대에 "자동 정리"(`graph-relayout`) 버튼.
- 의존성: `d3-force` 3.0.1, `@types/d3-force`(개발).

### 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| T1 | 단위 `graphForce.test.ts` | 허브 1 + 잎 40(긴 라벨) | 겹침 0 |
| T2 | 단위 | 공유 엔티티로 묶인 결과 50 | 겹침 0 |
| T3 | 단위 | 같은 입력 두 번 | 같은 좌표 |
| T4 | 단위 | 기존 좌표를 출발점으로 | 좌표가 유한하고 겹침 0 |
| T5 | 브라우저 `web/test.mjs` | 검색 결과 개요·자동 정리 후 화면 노드 상자 | 겹침 0, 기존 펼치기 시나리오 유지 |
| L1 | 라이브 | 개발 서버 데모(허브 45 링크·체인) Chrome | 첫 화면·자동 정리 겹침 0, 스크린샷 |

## 3. 검증 결과 (2026-12-26)

| 시나리오 | 결과 | 근거 |
|---|---|---|
| T1–T4 | 통과 | `web/src/graphForce.test.ts` 5개(허브 40·결과 50 겹침 0, 결정적, 한 점에 몰린 상태에서 정리, 빈 그래프·노드 1) |
| T5 | 통과 | `web/test.mjs`: 첫 화면·펼친 뒤·자동 정리 후 화면 노드 상자 겹침 0, 노드 수 유지, 검색 개요 겹침 0 |
| 회귀 | 통과 | `npm run unit` 15, `dev.py verify` 종료 0(unittest 117, 브라우저 PASS) |
| L1 | 통과 | 개발 서버(LAN) 실제 Chrome, 데모 데이터: 검색 개요 32노드·첫 화면(허브) 42·더 보기 2회 77·자동 정리 77에서 겹침 0, 화면 밖 노드 0, 페이지 오류 0. `evidence/kg43-overview.png`, `kg43-first.png`, `kg43-tidy.png` |

구현 중 발견·수정:
- 첫 화면을 맞춘 뒤 아래 연결 목록이 늦게 나타나 캔버스가 줄면 그래프 아래가 잘렸다(KG-41 이전부터 있던 동작). 자동 배치 직후에는 사용자가 화면을 움직이기 전까지 크기 변화 때 다시 맞춘다.
- 결과 그래프가 쓰던 `level` 데이터(concentric 전용)를 지웠다.
- 개발 서버 재시작 시 LAN 브라우저 연결이 TIME_WAIT로 남아 18743 포트를 못 잡던 문제: `dev.py`가 `SO_REUSEADDR`로 포트를 확인한다.

의존성: `d3-force` 3.0.1(ISC), `@types/d3-force`(개발). 웹 번들 713.0 → 728.6KB(gzip 227.2 → 233.3KB).

## 운영 반영 (사용자 승인 2026-12-26)

WO-10과 KG-43을 함께 반영했다.

- 사전 점검: 운영 배포 파일이 직전 배포본과 일치. 백업 `knowledge-20261225T171200205771Z` 성공·격리 복구 검증(공간 26, Claim 17,929, 버전 17,997, 벡터 17,523).
- 롤백 사본 `~/.local/share/knowledge-backups/rollback-wo10-kg43-20261226T021237.tar.gz`(교체 전 파일, `web/package*.json`, `web/dist`, 0600). 새 파일: `test_bulk.py`, `web/src/graphForce.ts`, `web/src/graphForce.test.ts`.
- 배포: `graph.py`, `kg.py`(권한 0711 유지), `server.py`, `workflow.py`, 스킬 문서, 웹 소스·의존성 목록, 테스트. 운영 `web`에서 `npm ci`(d3-force 설치) → 빌드 → 웹 단위 15 통과, Python 단위 테스트 OK → `knowledge-service` 재시작.
- 점검(쓰기 없음): 서비스 active, 웹 200, MCP 도구 18개(`knowledge_remember_many`, `knowledge_link_many`), `kg doctor` 정상. 전역 `kg`로 빈 일괄 요청 → `INVALID_ARGUMENT`(아무것도 쓰지 않음). 운영 웹 실제 Chrome(읽기만): "Spine 몸통 울렁임" 검색 개요 34노드 겹침 0·화면 밖 0, 기록 열기와 자동 정리 겹침 0, 페이지 오류 0(`evidence/kg43-prod.png`).

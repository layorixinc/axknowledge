# axknowledge 인수인계 · KG-41 기준 (KG-38 인계 + 개발본 진행)


> **2026-12-26 이름 변경:** 프로젝트 `axknowledge`, MCP 서버 이름 `ax`(도구는 도메인 접두사: `knowledge_search`, `knowledge_read` …, 클라이언트 표시 `mcp__ax_knowledge_search`; Storage 통합 후 `storage_get` → `mcp__ax_storage_get`), CLI `axk`(구 `kg`), 스킬 `skill://axknowledge`, 개발 폴더 `~/PROJECTS/axknowledge`, 운영 폴더 `~/PROJECTS/axknowledge-service`, 데이터 `~/.local/share/axknowledge`, 백업 `~/.local/share/axknowledge-backups`, systemd `axknowledge*.service/timer`, Git 원격 `git@github.com:layorixinc/axknowledge.git`(공개, 운영 기반 평가 데이터·캡처 제외). `KG_*` 환경 변수, `X-KG-*` 헤더, 그래프 키 `knowledge:v1:`, `.omp/knowledge.json`, 백업 스냅숏 이름 `knowledge-<시각>`은 데이터·통신 계약이라 유지했다. 이전 이름 문서(docs/)는 기록으로 남긴다.
>
> **WO-20·21(2026-12-26):** Storage 8개 도구(`storage_*`)가 `ax`(8742 `/mcp`)에 통합됐다. 토큰 없음=지식만, `storage-general-token`=secret 제외 Storage, `storage-admin-token`=전체. 본문 상한 익명 128KB·인증 2MiB. 외부 검색 키는 서버 내부에서 읽는다. [docs/WO-20-21-storage-merge.md](docs/WO-20-21-storage-merge.md)
>
> **WO-23~26(2026-12-26):** 연결 시 초기 지침, 리소스 `ax://skill|installation|examples`, `GET /mcp.md`. 클라이언트 릴리스는 GitHub 태그(`v0.1.1`)가 신뢰 기준이고 서버는 `/client/*`로 같은 파일을 제공한다. 독립 `axk`(storage 명령, doctor 릴리스·저장소 점검)와 설치기 `client/install.py`(install/update/uninstall). 8741 서비스는 중지. [docs/WO-24-26-client-release.md](docs/WO-24-26-client-release.md) 2026-12-26 v0.2.0에서 Windows·macOS 지원([docs/WO-28-cross-platform-client.md](docs/WO-28-cross-platform-client.md), CI 3-OS). 2026-12-27 v0.3.0에서 단일 실행 파일 axk(Rust, `rust/`, [docs/WO-29-rust-axk.md](docs/WO-29-rust-axk.md)): GitHub Release로 배포, `axk install/uninstall/self-update`, Python 클라이언트와 같은 버전 번호(`release.py`가 `rust/Cargo.toml` 확인), `dev.py verify`가 두 클라이언트 출력을 대조. Rust 1.89+ 필요.
## 먼저 구분할 것

이 폴더는 다음 에이전트가 수정할 독립 개발본이다. `~/PROJECTS/axknowledge-service`의 KG-38 원본 57개 파일을 복사했다. `upstream.sha256`은 인수 시점의 상대 경로와 SHA-256이다. 새 개발본은 자동 배포되지 않는다. 기존 systemd·CLI·OMP·DB와 LAN 서비스는 이전 경로를 계속 사용한다. 이 폴더는 Git 저장소(`main`, 원격 없음)이며 첫 커밋 `KG-38 인계 기준선`이 인계 시점 상태다. 소스 동기화는 구성하지 않았다. 시작은 README.md(공개 개요)와 docs/DEVELOPMENT.ko.md(개발 안내), 작업 규칙은 AGENTS.md, 과제별 기획·설계·검증 기록은 `docs/` 참조.

목표: 개인 메모, 개발 지식, 게임 프로젝트별 실험·판단과 근거를 여러 PC의 에이전트와 사람이 공유하되 공간별 권한과 수정 이력을 지키는 것. Graphify 로컬 소스 분석, 과거 Graphiti 실험, 별도 Storage MCP는 이 서비스와 다르다. Knowledge의 현재 쓰기·검색 경로는 Graphiti 서버를 필요로 하지 않는다. Storage는 유료 검색 자격 조회에만 필요하다. 개발용 데이터에 실제 계정·운영 DB를 복제할 이유가 없다.

## Storage MCP 추가 인계

- [storage/README.md](storage/README.md)에 8개 도구 명세·제약·로컬 실행·운영 연결·복구 절차를 정리했다. `storage/storage_mcp.py`에 운영과 동일한 구현, `storage/legacy/`에 실제 공동 호스트·구형 검색 의존 코드·systemd 참조·버전 자료와 기존 운영 테스트가 있다. 새 실행기와 테스트는 `storage/sandbox.py`, `storage/check_storage.py`다.
- 최초 57개 파일 기준과 별도로 `storage/upstream.sha256`을 관리한다. 원본 경로, 전역 설정, 실제 인증키, 운영 DB와 LAN 서비스는 이전하지 않았다. Storage 변경은 개발본에서 먼저 수행하고 운영 전환은 승인 후 별도 진행한다.
- (이전) 8741의 `/storage`와 구형 `/mcp`는 `gamestudio-graphiti.service`가 제공했고 2026-12-26 중지했다. Storage는 이제 8742 `ax`가 같은 키로 제공하고, `provider.py`는 서버 안에서 외부 검색 키를 읽는다. 정기 Knowledge 백업에는 Storage가 없다.

## 구현 지도

| 범위 | 파일과 동작 |
|---|---|
| 저장·이력 | `graph.py`: FalkorDB `knowledge:v1:<space>`별 Claim → HAS → Version → SUBJECT/OBJECT → Entity. 현재본은 `c.rev=v.rev`, 일반 조회 대상은 미삭제 버전. 최초 내용 기반 UUID로 같은 등록을 멱등 처리한다. 변경은 기존 ID에 새 revision을 추가한다. 복원도 과거 버전을 새 revision으로 복사한다. |
| 명시적 관계 | Claim 간 방향성 LINK와 별도 Audit. 동일 Entity 공유는 유사 탐색 근거이지 직접 관계가 아니다. 링크 수정과 본문 수정의 이력 모델은 다르다. |
| 검색 · KG-17~22 | `retrieval.py`, `vocabulary.json`, `graph.py`: 메모리 SQLite FTS5, 한글 토큰·동의어·그래프 이웃. `vectors.py`, `sync_vectors.py`, `hybrid.py`, `provider.py`: 벡터 영속화·변경 동기화, Qwen3 Embedding 8B, 순위 융합, Jev 근거 선택. local은 외부 호출 없음, hybrid는 판정 제외, auto는 판정 포함. 허용되지 않은 공간·민감 검색·장애는 로컬로 전환. `paging.py`의 검색 미리보기는 완전한 원문이 아니다. |
| 에이전트 · KG-23~30 | `axk.py` CLI, `workflow.py` 결정 중복·충돌, `enrollment.py` 프로젝트 등록/연결/재시도, `axknowledge-policy.ts`, `skills/axknowledge/SKILL.md`. GameStudio의 프로젝트 생성 호출부는 별도 `~/PROJECTS/gamestudio/bin/studio.ts`. 경로 매핑과 서버 권한은 별개다. |
| 수집·복구 | `import_studio.py` → `migrate.py` 초기 이관, `incremental.py` 변경분 처리와 수동 변경 보호, `backup.py` 그래프와 벡터 스냅샷·격리 복구. `bench_jev.py`, `bench_hybrid.py`, JSON들은 이전 평가용이며 원본 운영 스냅샷·외부 비용이 필요한 실험은 일반 테스트가 아니다. |
| 동시성 · KG-31~34 | `server.py`의 작성자 ContextVar·공간별 쓰기 직렬화·취소 보호, `capacity.py` 요청 상한, `hybrid.py` 동일 요청 병합·5분 캐시·세대 무효화. `axk metrics`는 프로세스 통계. `axk audit -s SPACE`와 history로 작성자 조회. 접속 IP와 자기신고 라벨을 구분한다(KG-42 이전 기록에는 principal도 있다). |
| 웹 · KG-35~38 | `web/src/main.tsx` 공간·검색·휴지통·변경 구독(KG-42부터 로그인 없음), `GraphPanel.tsx` Cytoscape 탐색/연결·해제, `EditorPanel.tsx` 본문·이력·복원·충돌 비교, `types.ts` 공통 계약. `web/package-lock.json` 고정. `studio.py`는 ASGI 어댑터, 빌드한 `web/dist`를 `server.py`와 같은 포트에서 제공한다. |
| 조각 이어 읽기 · WO-03 | [docs/WO-03-segments.md](docs/WO-03-segments.md). `segments.py`, `knowledge_read`의 `segment`(document·index·total·previous·next), `import_studio.py` 무손실 분할(`import_studio/2`), `incremental.py`는 추출기만 바뀐 파일을 건드리지 않음, `remap_legacy.py`로 레거시 절 조각에 `part=i/n` 부여. 2026-12-25 운영 반영·재매핑 56건 완료 |
| 자연어 검색 · WO-04 | [docs/WO-04-search.md](docs/WO-04-search.md). `retrieval.py` 질의 정규화·원인 의도·드문 코드 보존·단어 일치율·인접 가산, `vocabulary.json` 한영 별칭, 평가 `eval_search.py` + `eval/wo04-questions.json`(운영 읽기 전용). 2026-12-25 운영 반영 |
| 관계 추천 · WO-07 | [docs/WO-07-relations.md](docs/WO-07-relations.md). `relations.py`, MCP `knowledge_suggest_links`(읽기 전용, 같은 문서 절 코드 언급 근거), 승인·취소는 기존 `knowledge_link`/`knowledge_unlink`. 2026-12-25 운영 반영, 운영 링크는 아직 0건 |
| LAN 개방 접근 · KG-42 | [docs/KG-42-open-lan-access.md](docs/KG-42-open-lan-access.md). Knowledge의 Bearer 토큰·`access.json`·공간별 권한·관리자 검사를 제거했다. LAN 대역(`KG_LAN`), Host/Origin, 라벨 형식, 용량 제한은 유지. 새 변경 기록 actor는 `{ip, client, agent}`(기존 기록의 `principal`은 남음). 웹 로그인·`axk.py` 토큰 제거. Storage 토큰은 유지. 보안 강화는 후속 과제. |
| 그래프 점진 확장 · KG-41 | [docs/KG-41-graph-expand.md](docs/KG-41-graph-expand.md). `studio.py` `neighbors`(직접 LINK 페이지 `link_offset`·`links_more`, 중심 요약 `center`)와 `entity`(엔티티 공유 지식 페이지). `web/src/graphModel.ts` 소유권 기반 누적 모델(펼치기·더 보기·접기 연쇄·노드 상한 300·변경 알림 재생), `graphLayout.ts` 충돌 없는 고리 배치, `graphStyle.ts`/`GraphLegend.tsx` 스타일·범례. `main.tsx`의 그래프 루트는 목록·개요 그래프·새 지식에서만 바뀐다. MCP `knowledge_neighbors`는 바꾸지 않았다. 테스트 `test_graph_expand.py`, `npm --prefix web run unit`. 개발 데모 시드 `seed_demo.py`. |

## 요청 흐름과 변경 시 주의점

- LAN 접근은 `KG_HOST:KG_PORT`에 해당하는 정확한 Host와 HTTP Origin을 사용한다. KG-42부터 자격이 없다. LAN 밖 클라이언트는 403. `/mcp`는 Origin을 거부한다. 브라우저는 같은 출처의 `/api/<method>`에 POST JSON으로 요청하며 Origin이 정확히 일치해야 한다. localhost 별칭이나 별도 Vite 포트로 접속하면 Origin 검사가 맞지 않는다.
- `spaces` → name/cursor 목록. `browse` → 최신 또는 삭제본 25개씩. `search` → 단일 공간 최대 50개 요약. `neighbors` → 공유 관계(`offset`)와 직접 LINK(`link_offset`) 각 20개씩, 중심 요약 `center`(삭제 시 `null`)와 관련 노드. `entity` → 엔티티를 주체·대상으로 쓰는 활성 지식 20개씩. `read`는 전체 본문 최대 12,000자. `write/update/delete/history/restore/link/unlink/audit`는 기존 서비스 도구를 사용한다. CLI/MCP와 웹 검색 기본 모드가 다르다(웹 local, MCP auto).
- `server.mutate`에서 커밋 후 인덱스·캐시 세대를 변경하고 공간별 Feed에 알린다. `changes`는 최대 15초 대기하는 롱폴링이다. 폴링 중 변경 시 즉시 응답하고 새 cursor로 재구독한다. 다중 워커 간 공유 이벤트 버스는 없다. 편집 중 다른 클라이언트가 저장하면 초안을 유지한다. 오래된 버전 저장은 409, LAN 밖·Host/Origin 불일치는 403, 과부하는 429. 클라이언트에서 임의로 최신 revision을 붙여 재시도하지 않는다.
- KG-35 조사 당시 gamestudio 활성 Claim 17,522건, Entity 18,026개, 직접 LINK 0개였다. 현재 수치로 간주하지 말 것. 대량 조회는 10,000행 제한을 만났으므로 ID 정렬·페이지 처리·중복 및 누락 검사가 필요하다. `evidence/kg35-renderers.png`는 좌 Cytoscape.js, 우 Sigma.js, 위 150개 노드, 아래 전체 익명화 연결 구조. `evidence/kg38-studio.png`는 당시 운영 화면 예시다. 전체 렌더보다 검색·이웃 중심 탐색을 택했다. FalkorDB Browser가 직접 DB를 수정하면 서비스 이력·인덱스·권한을 우회한다.

## 운영 경계 (참고용, 자동 전환하지 말 것)

- 웹 `http://192.168.219.105:8742/`, MCP `/mcp`, 허용망 `192.168.219.0/24`. HTTP 평문이므로 신뢰 LAN 한정. FalkorDB `gamestudio-gt-db`는 로컬 16379. 별도 Storage `:8741/storage`의 키를 `provider.py`에서 필요할 때 읽는다. 비밀값을 출력하거나 소스에 두지 않는다.
- 운영은 2026-12-25 KG-41·KG-42가 반영됐다(롤백 사본과 점검 결과는 `docs/KG-42-open-lan-access.md` 5절). 운영 `~/.local/share/axknowledge/`: `access.json`과 자격 파일(KG-42 이후 Knowledge는 읽지 않음), `projects.json`, `external-spaces.json`, `vectors.sqlite`, `incremental-state.json`. `KG_DB_PORT`를 명시하면 벡터와 허용 목록은 `KG_HOME/db-<port>/`에 위치한다. 개발 환경은 빈 허용 목록으로 시작한다. 운영 데이터·키·로그·평가 캐시는 이 폴더에 포함하지 않았다.
- `systemctl --user is-active axknowledge axknowledge-backup.timer axknowledge-incremental.timer`로 상태만 확인 가능. 매시 증분 이관(최대 5분 지연), 매일 04:30 백업(최대 15분 지연), 최근 7개 `~/.local/share/axknowledge-backups/`. 백업 대상은 지식 그래프와 벡터뿐이다. 토큰·접근 설정·Storage·증분 상태의 백업은 별도다.
- `~/.local/bin/axk`, 사용자 systemd 유닛 링크, 복사본의 서비스 파일 및 `axk.py`·`incremental.py` 첫 줄은 기존 `axknowledge`를 가리킨다. 이 파일들은 배포 기준 원본으로 보존했다. 개발본에서는 항상 `.venv/bin/python`을 명시하고 `dev.py`로 격리한다. `server.py`를 그대로 실행하면 운영 기본값이 사용된다.
- 향후 배포 요청 시에만: 원본 변경분과 개발본의 차이를 각각 기준 해시와 비교 → 수동 병합 → 격리 검증 → 운영 백업과 격리 복구 확인 → 기존 운영 코드·dist 롤백 사본 확보 → 단일 writer 유지하며 승인 범위만 배포 → `axk doctor`, HTTP, 검색, 타이머 확인. 단순 재시작만으로 이 개발본이 배포되지는 않는다. 경로 자체를 바꿀 때에는 링크·실행기·가상환경·스킬/확장 경로까지 별도 전환 계획이 필요하다.

## 다음 세션의 후보 (미구현, 사용자 지시 후 진행)

1. 실제 사용 피드백 우선. 큰 허브에서 그래프 라벨 가독성(KG-41 이후에도 노드가 많으면 전체 맞춤 화면 라벨이 작다), 운영 규모 허브의 응답 시간·300노드 렌더 성능, 네트워크 단절 후 재접속과 초안 보호를 확인한다. 직접 LINK 페이지 처리는 KG-41에서 완료.
2. KG-39 의미 중복·모순 후보 판정: 기존 `remember`의 단일값 충돌과 구분. 출처·버전·근거 문장을 나란히 제시하고 오탐·미탐을 평가한다. 자동 덮어쓰기 금지.
3. KG-40 기존 지식의 관계 추천: 공유 엔티티와 직접 LINK를 혼동하지 않는다. 상위 후보만 제안하고 승인·멱등성·취소·감사 기록을 검증한다. 운영 대량 변경이나 유료 호출은 별도 합의한다.

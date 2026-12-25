# Storage MCP 인계서

Knowledge Studio의 지식과 별도로 작은 파일·텍스트·JSON·인증값을 경로로 저장하는 서비스다. 별도 암호화 없이 저장하며 `secret`은 조회 사고를 줄이는 구분일 뿐 암호화나 ACL이 아니다. **운영 인스턴스나 실제 데이터를 옮긴 것이 아니라 개발·유지보수 자료를 이관했다.**

## 개발 시작

루트 `~/PROJECTS/knowledgestudio`에서 수행한다. 루트 `.venv`가 있으면 설치를 건너뛴다. Python 3.12.10, uv, Docker가 필요하다. Storage만 개발하면 npm이나 Chrome이 필요 없다.

```bash
cd ~/PROJECTS/knowledgestudio
uv venv --python 3.12.10 .venv
uv pip sync --python .venv/bin/python requirements.txt
.venv/bin/python -m storage.sandbox verify
.venv/bin/python -m storage.sandbox serve
```

- `verify`: 루프백 랜덤 포트에서 실제 Streamable HTTP MCP와 임시 Redis/FalkorDB를 띄운다. 인증 실패, Origin, 8개 도구, 한글 JSON, 1 MiB 바이너리, 초과·잘못된 입력, 비밀 경계, 페이지, 동시 신규 작성, 합성 데이터 DUMP/RESTORE를 검증한다. `python -O` 금지. 루트 `dev.py verify`와는 독립이다.
- `serve`: `http://127.0.0.1:18741/storage`. `--lan 192.168.219.105/24`를 주면 그 주소에 바인딩하고 해당 네트워크만 허용한다(DB는 루프백 유지). 출력된 임시 파일을 로컬 클라이언트에서만 읽어 `Authorization: Bearer <파일 값>`으로 전달한다. 키를 CLI 인자·채팅·URL·로그에 복사하지 않는다. 브라우저 Origin 요청은 거부한다. 종료는 Ctrl+C. 토큰과 DB는 매번 새로 생성되며 종료 시 폐기된다. 실키를 넣지 않는다.
- `dev.IMAGE`에 고정한 Docker 이미지를 `backup.ephemeral()`로 새로 실행한다. 호스트 디렉터리 마운트나 운영 DB 접속 없음. 기존 Knowledge의 `provider.py` 주소·경로를 자동으로 바꾸지 않는다. 개발 검색에는 외부 허용 공간을 만들지 않는다.

## 출처와 실행 경계

| 파일 | 역할 |
|---|---|
| `storage_mcp.py` | 8개 도구, 경로·크기 검증 및 Redis 연산. `~/PROJECTS/gamestudio/tools/studio-knowledge/storage_mcp.py`와 `~/.local/share/gamestudio-graphiti/storage_mcp.py`의 인계 시점 동일 원본. 수정 대상은 이 개발본이다. |
| `sandbox.py`, `check_storage.py` | 신규 로컬 실행기와 독립 검증. 루트의 MCP 2.2.0, Redis 8.2.1, httpx2, uvicorn을 사용한다. |
| `legacy/check_storage.py.reference` | GameStudio의 원래 `tools/studio-knowledge/check_storage.py`. **운영에 쓰고 지우는** 검사이며 기존 Graphiti 질의까지 포함한다. 그대로 실행하지 않는다. |
| `legacy/{lan,memory,store}.py.reference` | 운영 디렉터리 `~/.local/share/gamestudio-graphiti`의 공동 호스트와 구형 검색 구현. `lan.py`는 import 시 즉시 서버를 실행한다. `memory.py`와 `store.py`는 Graphiti·Ollama 검색용이며 Storage 코어의 의존성이 아니다. |
| `legacy/gamestudio-graphiti.service.reference` | 실제 `~/.config/systemd/user/gamestudio-graphiti.service`의 참조본. 운영 경로를 가리킨다. 설치하지 않는다. |
| `legacy/pyproject.toml`, `legacy/uv.lock`, `legacy/runtime.freeze`, `legacy/Graphiti-LICENSE` | 구형 Graphiti `upstream/mcp_server` 패키지 정의·잠금 및 실제 venv 패키지 버전. freeze의 로컬 graphiti-core 경로만 [getzep/graphiti](https://github.com/getzep/graphiti/tree/2019b9229f3a7a32ffe1d760da53235dc66ad4f4) 기준 커밋 URL로 치환했다. 전체 외부 저장소 및 venv는 복제하지 않았다. 구형 환경 재구성 시 해당 체크아웃의 `mcp_server`에서 별도 uv 환경을 사용한다. |
| `upstream.sha256` | `storage/` 기준 원본과 참조 자료 인계 해시. `(cd storage && sha256sum -c upstream.sha256)`로 수정 전 확인한다. 루트 인계 해시와 별개다. |

## 경로와 데이터 형식

- `global/<category>/<name>` 또는 `projects/<project>/<category>/<name>`. 하위 경로 추가 가능. `/`로 구분하고 각 조각은 유니코드 단어 문자, 마침표, 하이픈만 허용한다. 빈 조각·`.`·`..` 불가. 전체 UTF-8 최대 512바이트. 프로젝트 이름은 네임스페이스이지 권한 경계가 아니다.
- 정확히 `global/secret/...`, `projects/<project>/secret/...`만 비밀 취급한다. 이름은 목록과 메타데이터로 노출되므로 값이나 개인정보를 경로에 넣지 않는다. 같은 Storage 토큰으로 모든 경로의 조회·변경·삭제·명시적 공개가 가능하다.
- `text`: UTF-8 문자열(기본). `json`: JSON 값, 직렬화 시 NaN 불가. `binary`: 표준 base64 문자열. 저장 바이트 기준 최대 1,048,576바이트. HTTP 요청 전체는 2 MiB라 이스케이프가 많은 입력은 더 일찍 거부될 수 있다.
- 메타데이터: `path`, `kind`, `size`(바이트), `created_at`, `updated_at`(UTC). 대상 덮어쓰기는 기존 대상의 `created_at` 유지. 복사·이동으로 새 대상이 생기면 대상 생성 시각을 사용한다.

| 도구 | 인자 | 반환·주의점 |
|---|---|---|
| `storage_put` | `path, value, kind='text', overwrite=false` | 메타데이터. 기존 대상은 명시적 덮어쓰기 필요 |
| `storage_get` | `path, reveal_secret=false` | 메타데이터와 `value`. 비밀은 명시적으로 true 필요, 평문 반환 |
| `storage_info` | `path` | 값 없는 메타데이터 |
| `storage_exists` | `path` | `exists` 불리언 |
| `storage_list` | `prefix='', after='', limit=100` | 디렉터리 하위 `paths`, `next`. 1~200개, 같은 prefix의 다음 요청 `after`에 `next` 사용. `null`이면 종료 |
| `storage_copy` | `source, destination, overwrite=false` | 메타데이터. 같은 경로 및 비밀↔일반 경계 통과 금지 |
| `storage_move` | 위와 동일 | 복사와 원본 제거를 한 트랜잭션으로 처리 |
| `storage_delete` | `path` | `deleted` 불리언. 단일 객체 즉시 삭제, 휴지통 없음 |

샌드박스 MCP 클라이언트 호출 예시 (`session.initialize()` 이후):

```python
args = {'path': 'projects/demo/settings/ui', 'kind': 'json', 'value': {'locale': 'ko'}}
result = await session.call_tool('storage_put', args)
if result.is_error:
    raise RuntimeError('저장 실패')
info = await session.call_tool('storage_info', {'path': args['path']})
```

실제 클라이언트 초기화와 반환 파싱은 `check_storage.py` 참조. `tools/call`은 HTTP 200이어도 `is_error`를 확인한다. 동시 변경 오류는 재조회 후 판단한다. `WATCH`는 트랜잭션 중 충돌을 검출하지만 Knowledge의 revision·감사·이력 복원을 제공하지 않는다.

## 운영 · 연동

- 사용자 systemd `gamestudio-graphiti.service` → `~/.local/share/gamestudio-graphiti/upstream/mcp_server/.venv/bin/python -B lan.py`. `192.168.219.0/24`만 허용, 프록시 헤더 비신뢰, HTTP 평문. LAN 밖에 노출하지 않는다. `/storage`만 `storage-token`, 같은 포트 `/mcp`는 별도 `token`으로 구형 `search_research`를 제공한다. 둘은 32바이트 이상, 서로 다른 값이어야 한다. Storage만 수정해도 공동 호스트 재시작은 구형 검색에 영향을 준다.
- `http://192.168.219.105:8741/storage`와 현재 Knowledge `http://192.168.219.105:8742/mcp`는 서로 다른 서비스다. `../provider.py`의 `credential()`은 Storage 전용 토큰으로 `global/secret/OPENROUTER_API_KEY`를 명시적 공개 조회한다. 과거 `~/PROJECTS/.env`의 등록은 일회성이며 파일 변경과 자동 동기화되지 않는다. 기존 키 재등록·교체는 별도 관리자 승인 후에만 한다. 키 회전 후에는 이미 생성된 Provider 클라이언트의 재생성도 고려한다.
- 상태 확인은 `systemctl --user is-active gamestudio-graphiti.service` 및 인증 없는 `/storage` 요청의 401로 시작한다. 403이면 LAN/Origin, 401이면 토큰 종류, 연결 실패면 서비스와 Redis 상태를 구분한다. 운영에서 기능 확인이 필요하면 `tools/list`까지만 우선 사용한다. 사용자 허락 없이 실제 키를 읽거나 원본 테스트를 돌리지 않는다.

## 백업·복구 원칙

Redis는 `127.0.0.1:16379`의 기존 FalkorDB와 공유한다. 객체는 `studio:storage:v1:<path>` HASH(`meta`, `data`), 목록은 `studio:storage:v1:paths` ZSET(점수 0)이다. **Knowledge의 `backup.py run`에는 Storage가 포함되지 않는다.** 운영용 Storage 예약 백업은 이 인계에서 만들지 않았다.

1. 승인된 유지보수 구간에 Storage 쓰기를 중지하고 `SCAN MATCH studio:storage:v1:*`로 키 집합을 수집한다. `DUMP` 바이트를 키와 함께 바이너리 안전 형식으로 보존하고 크기·체크섬을 확인한다. 목록 인덱스와 모든 객체를 함께 저장한다. 파일은 비밀값과 같은 등급으로 취급하고 운영자 전용 디렉터리(0700)와 파일(0600)에 제한한다. 저장소·채팅·일반 로그에 남기지 않는다.
2. 먼저 호환 버전의 빈 격리 Redis에 `RESTORE key 0 payload`로 복원한다. `REPLACE` 없이 대상 충돌 시 중지한다. ZSET 멤버 집합과 HASH 경로 집합, 각 meta.path·kind·size 및 실제 바이트를 비교한다. 샌드박스 검증은 합성 객체로 이 직렬화 경로를 메모리에서 시험하며 운영 백업 파일 복구 인증은 아니다.
3. 실제 복구는 별도 승인과 현재 상태 백업 후 진행한다. 공동 DB의 전체 RDB 덮어쓰기나 `FLUSHDB`는 Knowledge 및 타 서비스를 손상시킨다. 경로 단위로 충돌을 검토하고 인덱스와 HASH를 일관되게 반영한다. 토큰과 systemd 설정은 별도 관리한다. 재개 후 값 노출 없는 `exists/info/list` 결과와 권한 분리를 확인한다.

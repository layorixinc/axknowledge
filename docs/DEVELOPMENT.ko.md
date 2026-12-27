# axknowledge 개발 안내 (한국어)

FalkorDB 기반 프로젝트 지식 서비스, MCP/CLI와 React 그래프 관리 화면의 독립 개발본. 구조·운영 경계·다음 과제는 [HANDOFF.md](../HANDOFF.md), 에이전트 작업 규칙은 [AGENTS.md](../AGENTS.md).

## 다른 PC에서 사용하기

사내 LAN(`192.168.219.0/24`)의 PC에서 연결하는 방법은 **[client/mcp.md](../client/mcp.md)** 에 있다(서버의 `http://192.168.219.105:8742/mcp.md`와 같은 내용).

| 방법 | 요약 |
|---|---|
| MCP만 연결 (설치 없음) | OMP `mcp.json`에 `"ax": {"type": "http", "url": "http://192.168.219.105:8742/mcp"}` 추가 |
| 실행 파일 하나로 설치 (Windows·macOS·Linux, Python 불필요) | [Releases](https://github.com/layorixinc/axknowledge/releases/latest)에서 OS별 `axk` 파일과 `SHA256SUMS`를 받아 해시 확인 후 `axk install` (저장소 권한: `--storage-token-file`) |
| Python 설치본 | `client/install.py` (Python 3.11+) |

설치 후 `axk doctor`로 확인한다. 업데이트는 `axk self-update`, 제거는 `axk uninstall`. 실행 파일은 서명이 없어 첫 실행 때 SmartScreen·Gatekeeper 경고가 뜬다(처리 방법은 안내 문서 4번).

## Storage MCP

[Storage 개발·API·운영·복구 안내](../storage/README.md)와 `storage/legacy/` 공동 호스트 참조본을 포함한다. 루트 가상환경을 공유하되 데이터와 인증은 분리한다. 다음 명령은 **각각 독립**이다.

```bash
.venv/bin/python -m storage.sandbox verify
.venv/bin/python -m storage.sandbox serve
```

로컬 MCP는 `http://127.0.0.1:18741/storage`이다. 아래 Knowledge 웹 서버와 테스트는 Storage를 자동 실행하지 않는다.

### 개발 서버를 LAN에 공개

`serve`에만 `--lan 주소/프리픽스`를 붙인다. 그 주소에 바인딩하고 해당 네트워크의 클라이언트만 허용한다. DB 컨테이너는 계속 루프백에만 열린다. `verify`는 항상 루프백이다.

```bash
.venv/bin/python dev.py serve --lan 192.168.219.105/24              # http://192.168.219.105:18743/
.venv/bin/python -m storage.sandbox serve --lan 192.168.219.105/24  # http://192.168.219.105:18741/storage
```

HTTP 평문이고 Knowledge는 인증이 없다(KG-42, LAN 안의 모든 기기가 읽고 쓸 수 있음). Storage 샌드박스 토큰은 매 실행마다 새로 생성된다. 신뢰 LAN에서만 사용한다. 웹은 Origin 검사 때문에 출력된 주소 그대로 접속해야 한다.

## 이 PC에서 시작

```bash
cd ~/PROJECTS/axknowledge
.venv/bin/python dev.py serve
```

`http://127.0.0.1:18743/`을 연다. 로그인 없이 바로 공간 목록이 열린다(KG-42). `gamestudio`에서 `보행`을 검색하고 관계 노드, 편집 및 변경 기록을 확인한다. 그래프 확장(KG-41)은 `전투 시스템 턴제`(직접 연결 45개 허브)와 `월드 맵`(5단계 체인)으로 확인한다. 그래프 노드를 누르면 열고 이웃을 펼치며, `더 보기`·`접기`·`중심으로`를 쓴다. 데모 데이터는 `seed_demo.py`. `project:demo`는 비어 있다. **Ctrl+C로 종료하면 개발 데이터·토큰·컨테이너가 사라진다.** 코드 변경 후에는 종료하고 다시 시작한다. 운영 주소와 다르며 기본값은 이 PC에서만 접속된다. 다른 PC에서 접속하려면 위 `--lan`을 사용한다.

## 새 환경 준비

Linux, uv, Python 3.12.10, Node 24와 npm 11, Docker 실행 권한, Google Chrome 필요. Chrome 경로가 `/usr/bin/google-chrome`이 아니면 `CHROME` 환경변수에 실행 파일 절대 경로 지정. Docker는 `dev.py`에 고정된 FalkorDB 이미지가 없으면 내려받는다. 운영 DB나 Storage 서버는 필요 없다.

```bash
uv venv --python 3.12.10 .venv
uv pip sync --python .venv/bin/python requirements.txt
npm --prefix web ci --no-audit --no-fund
.venv/bin/python dev.py verify
```

`verify`는 TypeScript 검사·Vite 빌드, 루프백 임시 DB/MCP에서 등록·조회·이력·공간 격리, 1/5/10/20/50 클라이언트 부하, 별도 임시 DB의 Playwright Chrome 편집·충돌·복원 및 Python 단위/복구 테스트를 수행한다. 성공 기준은 명령 종료 코드 0, 브라우저 PASS, unittest OK 및 예기치 않은 skip 없음. 증분 충돌 테스트의 의도된 `Revision conflict` 출력은 실패가 아니다. 외부 임베딩/판정과 운영 자동 배포는 테스트하지 않는다.

빠른 확인:

```bash
.venv/bin/python -m unittest test_search test_capacity test_flight test_graph_expand
npm --prefix web run unit
npm --prefix web run build
```

인수 시점 파일 일치 검사는 수정 전 루트에서 `sha256sum -c upstream.sha256`. 이후 변경 파일은 당연히 해시가 달라진다. `web/dist`, `web/node_modules`, `.venv`는 재생성 대상이다.

다른 에이전트에 전달할 첫 요청 예시:

> axknowledge의 HANDOFF.md와 docs/DEVELOPMENT.ko.md를 보고 KG-41 상태에서 이어가자. 운영 서버는 그대로 두고 로컬 격리 환경에서 다음 요구사항을 구현·검증해 줘.

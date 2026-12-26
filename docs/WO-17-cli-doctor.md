# WO-17 CLI 옵션 통일과 `kg doctor` 버전·스키마 정보

상태: 기획 확정 · 설계 확정 · 구현 미착수

근거: GameStudio 제안(2026-12-26) P1 "CLI 명령어 일관성", P1 "MCP 버전과 도구 목록 동기화", 사용자 승인.

## 1. 기획

### 1.1 CLI 옵션 (코드 확인 결과)

| 명령 | 지금 | 바꿀 것 |
|---|---|---|
| `kg recall` | `--offset`, `--budget`만 | `--limit/-n`(8), `--mode`(auto), `--revisions`(current), `--relation` 추가 |
| `kg remember` | 기본 공간에만 쓰고 `-s`가 없다. WO-13 시험 4회 모두 첫 시도가 `-s`로 실패 | `-s/--space`를 받는다. 기본 공간과 다르면 **거절**(USAGE)하고 기본 공간을 알려 준다 |
| `kg search` | 수동 별칭, `--revisions` 없음 | `--revisions` 추가 |
| `kg knowledge_search` | 스키마 기반이라 모두 지원 | 그대로 |

공통 검색 옵션을 헬퍼 하나(`add_search_options`)로 정의해 `search`와 `recall`이 함께 쓴다.

### 1.2 `kg doctor`

지금 출력은 `{status, primary, unavailable}`뿐이고, 서버에는 버전 개념이 없다. 새 MCP 도구 `server_info`(읽기 전용)를 추가한다.

| 항목 | 값 |
|---|---|
| `code` | 서버가 시작할 때 계산한 배포 코드 해시. `*.py`와 `vocabulary.json`의 SHA-256 앞 12자 |
| `cli` | 서버 폴더 `kg.py`의 해시. 클라이언트 `kg.py` 해시와 비교하면 다른 PC의 CLI가 낡았는지 알 수 있다 |
| `skill` | 서버 폴더 `skills/knowledge/SKILL.md`의 해시. 설치된 전역 스킬과 비교한다 |
| `tools` | 도구 수와 이름·입력 스키마 전체의 해시(`schema`). 세션이 아는 도구 목록과 다르면 MCP를 재연결해야 한다 |
| `search` | 기본 모드(`auto`)와 외부 허용 정책(`["*"]`이면 all) |
| `started` | 서버 시작 시각 |

`kg doctor`는 기존 매핑 검사 뒤에 `server_info`를 불러 다음을 붙인다.
- `server`(위 값).
- `cli_current`: 로컬 `kg.py` 해시가 서버의 `cli`와 같은가.
- `skill_current`: `~/.omp/agent/skills/knowledge/SKILL.md` 해시가 서버의 `skill`과 같은가. 설치되지 않았으면 null.
- `advice`: 불일치 항목별 조치 문장.

해시는 서버 코드에서 계산하므로 배포 절차를 바꾸지 않아도 된다.

## 2. 테스트 시나리오

| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| C1 | 단위 | `kg recall q --limit 3 --mode local --revisions all` 파싱 | 통과, 인자 전달 |
| C2 | 단위 | `kg remember -s project:x ...`에서 기본 공간이 `project:x`이면 통과, 아니면 | USAGE 오류, 기본 공간 안내 |
| C3 | 단위 | `kg search --revisions all` | 인자 전달 |
| D1 | 단위 | `server_info` 해시 함수: 파일 내용이 바뀌면 해시가 바뀌고, 순서는 결정적 | 통과 |
| D2 | 격리 | `test_live`: `server_info`의 `tools.count`가 실제 도구 수와 같고, 스키마 해시가 2회 호출에서 같음 | 통과 |
| D3 | 라이브 | 개발 서버에서 `kg doctor` | `server`, `cli_current`, `skill_current`, `advice` 출력 |

# WO-24·25·26 클라이언트 릴리스·독립 `axk`·설치기

상태: 기획 확정 · 설계 확정 · 구현 미착수

근거: [WO-20~27](WO-20-27-unified-mcp.md) WO-24~26, 검토 보완(신뢰 기준은 GitHub 태그), 사용자 승인 2026-12-26("다음 진행해줘").

## 1. 기획

### 목표
- 다른 Linux PC에서 서버 소스·운영 가상환경 없이 `axk` CLI, 스킬, OMP 정책 확장, MCP 설정을 설치·업데이트·제거한다.
- 설치 파일의 신뢰 기준은 **GitHub 공개 저장소의 태그**(HTTPS)다. LAN 서버(평문 HTTP)는 큰 파일 전달만 맡고, 받은 파일은 GitHub의 manifest SHA-256과 대조한다. `curl | sh`는 쓰지 않는다.
- 설치 전 바꿀 항목을 보여 주고 승인받은 뒤에만 적용한다. 기존 설정은 백업·보존하고, 이름 충돌은 덮어쓰지 않는다. 토큰은 패키지·Git·MCP JSON·채팅에 넣지 않는다.

### 범위·비목표
- 지원: Linux, Python 3.10 이상. Windows·macOS는 검증 전이므로 지원을 선언하지 않는다(`/mcp.md`의 MCP만 연결 절차 안내).
- 비목표: 서명 키 운영, 자동 업데이트(알림 후 승인만), 서버 데이터 변경.

## 2. 에셋
| 에셋 | 내용 |
|---|---|
| `client/manifest.json` | 커밋되는 릴리스 명세: 버전, 최소 호환 버전, 지원 OS, 태그, 파일별 크기·SHA-256 |
| `client/requirements-client.txt` | CLI 의존성(mcp, httpx2와 고정 버전) |
| `client/CHANGELOG.md` | 호환성 변경과 복구 절차 |
| `client/install.py` | 표준 라이브러리만 쓰는 설치기 |
| 시험 픽스처 | 임시 HOME, 로컬 HTTP 서버, 변조 zip, 깨진 릴리스 |

## 3. 설계

### WO-25 독립 `axk`
- 클라이언트 묶음: `axk.py`, `enrollment.py`, `workflow.py`, `version.py`, `errors.py`(서버 전용 모듈은 함수 안에서만 import), 스킬, 정책 확장. `#!/usr/bin/env python3`.
- `axk storage put|get|info|exists|list|copy|move|delete`: 값은 `--file` 또는 표준입력, CLI 인자로 받지 않는다. 토큰은 `KG_STORAGE_TOKEN_FILE`(기본 `~/.config/ax/storage-token`, 다른 사용자가 읽을 수 있으면 거부). `secret/` 값 조회는 `--reveal-secret`과 `--output 파일`(0600 새 파일)이 모두 있어야 한다. 토큰은 설정된 `KG_URL`에만 보내며 리다이렉트를 따르지 않는다.
- `axk doctor`: 매핑이 없어도 서버·CLI·스킬·도구 목록·릴리스 버전·Storage 설정 여부와 접근(`storage_exists` 합성 경로, 값 없음)을 보고한다.

### WO-24 릴리스
- `release.py manifest --version X --tag vX`: 현재 트리로 결정적 zip(정렬, 고정 시각·권한)을 만들어 `client/manifest.json`을 쓴다. 커밋 후 태그를 push한다.
- `release.py build`: 배포 폴더에서 `client/dist/`를 만들고 커밋된 manifest와 해시가 같은지 검사한다.
- 서버 `GET /client/{manifest.json, axk-client.zip, install.py, SKILL.md, CHANGELOG.md}`: 허용 목록만, 시작 시 dist를 읽어 manifest와 대조(불일치·심볼릭 링크면 제공하지 않음). `server_info.release`에 버전·최소 호환 버전·manifest·안내 위치.

### WO-26 설치기 (`install.py`)
- `install --tag vX`: GitHub `raw.githubusercontent.com/layorixinc/axknowledge/vX/client/manifest.json`(HTTPS, 시험용 `file://`만 추가 허용) → LAN에서 zip → SHA-256 대조 → 변경 계획 출력 → 승인(`--yes` 없으면 질문) → `~/.local/share/axk-client/releases/<버전>`에 풀기 → 가상환경·의존성 → 점검(`axk --help`, 컴파일) → 통과 시에만 `current` 전환·실행기·링크·MCP 항목.
- 소유 기록 `~/.local/share/axk-client/installed.json`. 같은 버전 재실행은 변경 없음. MCP 설정은 백업 후 `ax` 항목이 없을 때만 추가(같으면 유지, 다르면 중지·보고). 기존 링크·실행기가 설치기 소유가 아니면 건드리지 않고 보고.
- `--mode mcp`: MCP 항목(+토큰 헤더)만. `--storage-token-file`: `~/.config/ax/storage-token`(0700/0600)으로 복사하고 헤더는 파일을 읽는 명령만 넣는다.
- `uninstall`: 기록된 소유 항목 중 아직 설치기 상태 그대로인 것만 지운다. 프로젝트 매핑·사용자 파일·서버 데이터는 보존, 토큰 파일은 `--remove-token`일 때만.

### 테스트 시나리오
| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| R1 | 단위 | 같은 트리로 zip 두 번 | 해시 동일, manifest와 일치 |
| R2 | 단위 | dist 파일 변조·심볼릭 링크 | 검사 실패 |
| C1 | 단위 | `axk storage` 인자: 값은 파일/표준입력, secret 조회는 `--reveal-secret`+`--output` | 규칙대로 거절·허용 |
| C2 | 단위 | 토큰 파일 권한 0644 | 거부 |
| I1 | 격리 | 새 HOME 설치 2회 | 두 번째 변경 없음, 소유 기록 1벌 |
| I2 | 격리 | 기존 MCP 설정(다른 서버 포함) | 백업, 다른 항목 보존, `ax`만 추가 |
| I3 | 격리 | `ax` 항목이 이미 다름 | 덮어쓰지 않고 실패 보고 |
| I4 | 격리 | 변조 zip | 거절, 아무것도 바뀌지 않음 |
| I5 | 격리 | 깨진 새 릴리스로 업데이트 | 점검 실패, 이전 버전 유지 |
| I6 | 격리 | 제거 | 소유 항목만 삭제, 매핑·토큰 보존 |
| I7 | 격리 | `--mode mcp --storage-token-file` | 토큰 0600 복사, 헤더는 파일 읽기 명령 |
| L1 | 라이브 | `axk storage` 일반·관리자 토큰 왕복, `doctor` 매핑 없음·Storage 보고 | dev 서버 |
| L2 | 라이브 | 실제 가상환경+pip로 새 HOME 설치 → `axk doctor`·검색 → 제거 | dev 서버 |
| L3 | 라이브 | 서버 `/client/*` 제공과 GitHub 태그 manifest 일치 | 운영 반영 후 |

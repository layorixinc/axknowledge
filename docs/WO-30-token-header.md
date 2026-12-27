# WO-30 저장소 토큰을 MCP 설정의 헤더 명령으로 통일 (Windows 환경 변수 제거)

상태: 기획 확정 · 에셋 없음 · 설계 확정 · 구현 미착수 · 라이브 검증 미착수

근거: 사용자 결정 2026-12-27("토큰 주입 방식을 env에서 omp mcp 설정에 넣는 방식으로 변경", 검토 결과 B안 "그래 진행해줘").

## 1. 기획

### 현황
- Linux·macOS: `mcp.json`의 `ax.headers.Authorization` = `!printf 'Bearer %s' "$(cat "$HOME/.config/ax/storage-token")"`.
- Windows: 같은 자리에 `"AX_STORAGE_AUTHORIZATION"`(환경 변수 이름)을 쓰고, 설치기가 사용자 환경 변수(HKCU\Environment)에 `Bearer <토큰>`을 넣는다. 그 사용자의 모든 프로그램이 토큰을 상속하고, 교체하려면 OMP를 완전히 재시작해야 한다.
- 확인한 사실(2026-12-27): OMP는 `!` 값을 OS 셸이 아니라 내장 brush 셸(`pi-natives` `executeShell`, bash 호환)로 실행한다(`pi-coding-agent/src/config/resolve-config-value.ts`). PATH가 비어도 `cat`·`$(<f)`·`read`가 동작했다(Linux). `pi-natives-win32-x64` 패키지가 있다.

### 목표
- 세 OS 모두 같은 형식의 헤더 명령을 `mcp.json`에 쓴다. 토큰은 권한 600 파일에만 있다. 교체는 파일 교체 + `/mcp reload`.
- 기존 Windows 설치본은 업데이트(`axk self-update` → 새 설치기의 `install --yes`) 때 설치기가 넣은 환경 변수를 지운다.
- `axk doctor`가 MCP 설정의 헤더 형식을 보고하고, 옛 형식이면 고칠 방법을 알려 준다.

### 범위 / 비범위
- 범위: Rust 설치기·doctor, Python 설치기(`client/install.py`)·doctor(`enrollment.py`), 테스트, CI(3 OS에서 brush로 실제 헤더 실행), 안내 문서, 릴리스 0.3.1.
- 비범위: 토큰 값을 설정에 직접 쓰는 방식(A안), 서버 인증 변경, OMP 이외 MCP 클라이언트(이들은 `!` 명령을 실행하지 않으므로 안내 문서의 "MCP만 연결" 절차 그대로).

### 완료 기준
- 설치 후 `mcp.json`에 토큰 값이 없고, 헤더 명령을 brush로 실행하면 `Bearer <토큰>`이 나온다(Linux·macOS·Windows CI, 공백이 든 홈 경로 포함).
- 0.3.0 Windows 형식(헤더 = 환경 변수 이름, 환경 변수 설정됨)에서 업데이트하면 헤더가 명령으로 바뀌고 환경 변수가 지워진다. 사용자가 직접 넣은 다른 값(`Bearer `로 시작하지 않음)은 건드리지 않는다.
- 제거(`uninstall`)는 0.3.0 형식이 남아 있으면 그 환경 변수도 지운다.
- `dev.py verify`·`cargo test` 통과, CI 3 OS 통과.

## 2. 에셋

없음. 화면 변경이 없다. 시험용 토큰은 테스트 안에서 만드는 가짜 값만 쓴다.

## 3. 설계

### 3.1 헤더 문자열
```
!printf 'Bearer %s' "$(cat '<토큰 파일 절대 경로, / 구분>')"
```
- 경로는 설치기가 쓰는 `~/.config/ax/storage-token`의 절대 경로. Windows는 `\`를 `/`로 바꾼다(brush가 `\`를 이스케이프로 해석하지 않도록). 작은따옴표로 감싸 공백·`$`를 그대로 둔다.
- 경로에 작은따옴표 `'`가 있으면 설치를 멈춘다(오류 메시지에 경로를 바꾸거나 MCP만 연결하라고 안내). 이 경우는 인용 규칙을 복잡하게 만드는 대신 거부한다.
- `$HOME`을 쓰지 않는 이유: Windows brush 세션에 `HOME`이 있다는 보장이 없다. 절대 경로는 OS와 무관하다.
- Linux·macOS 기존 설치본도 업데이트하면 `$HOME` 형식에서 절대 경로 형식으로 한 번 바뀐다(설치 계획에 "update MCP server 'ax'"로 표시).

### 3.2 설치기 상태 모델
| 기존 상태(installed.json의 `mcp.entry.headers.Authorization`) | install / self-update | uninstall |
|---|---|---|
| 없음(토큰 없이 설치) | 변화 없음 | 변화 없음 |
| `AX_STORAGE_AUTHORIZATION` (0.3.0 Windows) | 헤더를 명령으로 교체, 환경 변수 값이 `Bearer `로 시작하면 삭제(계획에 표시) | 같은 조건으로 삭제 |
| 명령 형식 | 경로가 같으면 변화 없음 | 환경 변수 없음 |

- 환경 변수가 "우리 것"인지는 OS가 아니라 설치 기록으로 판단한다. 테스트는 `AXK_USER_ENV_FILE` 대체 파일로 모든 OS에서 이 경로를 시험한다.
- 토큰 저장 시 환경 변수를 더 이상 만들지 않는다. "restart OMP so it sees …" 안내도 없앤다.

### 3.3 doctor
`storage.mcp_header`: OMP 전역 `mcp.json`의 `ax` 항목 헤더를 값 없이 분류한다.
- `command`: 3.1 형식이고 경로가 지금 토큰 파일
- `environment`: 0.3.0 Windows 형식 → advice "Run `axk self-update` (or `axk install`) to move the storage token into the MCP setting."
- `none`: 헤더 없음 또는 `ax` 항목 없음
- `other`: 그 밖(사용자가 직접 넣은 값) — 내용은 출력하지 않는다.

### 3.4 테스트 시나리오
| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| H1 | 단위(Rust·Python) | 헤더 생성: Windows식 경로·공백 경로 | `/` 구분, 작은따옴표 인용, 토큰 값 없음 |
| H2 | 단위 | `'`가 든 경로 | 오류, 아무것도 바꾸지 않음 |
| I6/I7 | 통합(모든 OS) | 토큰과 함께 MCP 설치 | 헤더가 명령, 환경 변수 없음, Unix에서 `sh`로 실행하면 `Bearer <토큰>` |
| M1 | 통합(모든 OS, 대체 파일) | 0.3.0 Windows 기록·헤더·환경 변수에서 `install --yes` | 헤더 교체, 환경 변수 삭제, 설정 백업 생성 |
| M2 | 통합 | M1과 같지만 환경 변수가 사용자 값 | 환경 변수 유지 |
| M3 | 통합 | 0.3.0 Windows 기록에서 `uninstall --yes` | 환경 변수 삭제 |
| D1 | 단위 | doctor 헤더 분류 4가지 | `command`/`environment`/`none`/`other`, 값 미출력 |
| C1 | CI(3 OS) | 설치기가 쓴 `mcp.json` 헤더를 `pi-natives` `executeShell`로 실행(공백 홈 포함) | `Bearer <가짜 토큰>` |
| L1 | 라이브 | 이 PC: 빈 HOME에 GitHub 릴리스 0.3.1 설치, 헤더 명령을 brush로 실행, `axk doctor`·`storage exists` | 통과 |
| L2 | 라이브(사용자) | Windows PC에서 `axk self-update` 후 환경 변수 삭제 확인, OMP `/mcp reload`, `mcp__ax_storage_exists` | 성공 |

### 3.5 실패·위험
- C1이 Windows에서 실패하면(brush가 `C:/` 경로를 못 읽음 등) 구현을 멈추고 결과와 함께 대안을 다시 보고한다.
  - 사전 확인(2026-12-27, 임시 브랜치 `wo30-probe` CI 52125959782): ubuntu·macos-15-intel·windows-latest 모두 통과. Windows에서 `D:/a/_temp/home with space/.config/ax/storage-token`(드라이브 문자·공백)을 읽어 `Bearer <가짜 토큰>`을 냈다. `pi-natives`는 `import.meta.dir`을 써서 Bun에서만 로드된다(OMP와 같음).
- 업데이트 중 설정 쓰기 실패: 기존처럼 백업 후 원자적 쓰기. 환경 변수 삭제는 설정을 쓴 뒤에 한다(헤더가 아직 환경 변수를 가리키는 동안 값이 사라지지 않도록).

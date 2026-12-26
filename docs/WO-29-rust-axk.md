# WO-29 단일 실행 파일 axk (Rust)

상태: 구현 완료 · CI 3-OS 통과 · 운영 반영 완료 (2026-12-27) · 릴리스 v0.3.0 (GitHub Release)
근거: 사용자 결정 2026-12-27("진행해줘. 둘 다 유지할게. 코드 서명은 생략").

## 1. 기획
### 목표
Python이나 가상환경 없이 실행 파일 하나(`axk`, Windows `axk.exe`)로 axknowledge 클라이언트를 쓴다. 받은 파일을 한 번 실행(`axk install`)하면 실행기·스킬·OMP 정책 확장·MCP 설정·저장소 토큰이 준비되고, 이후 `axk self-update`로 갱신한다.

### 사용자 시나리오
1. Windows 사용자가 GitHub Release 페이지에서 `axk-windows-x86_64.exe`를 받아 `.\axk-windows-x86_64.exe install --storage-token-file given-token`을 실행한다. 계획을 보고 승인하면 설치되고, OMP를 다시 시작하면 `ax` MCP와 저장소가 동작한다.
2. macOS·Linux 사용자도 같은 절차(`chmod +x` 후 실행).
3. `axk doctor`가 새 릴리스를 알리면 `axk self-update`로 GitHub Release에서 받아 해시를 대조하고 교체한다.

### 범위
- Python `axk`와 같은 명령·옵션·JSON 출력·종료 코드(0/1/2/3): write, read, update, delete, search, link, unlink, neighbors, history, metrics, restore, space-create, space-list, audit, scope, recall, remember, init, attach, detach, projects, doctor, sync, call, tools, storage(put/get/info/exists/list/copy/move/delete), 스키마로 만드는 임의 도구 명령.
- 새 명령: `install`, `uninstall`, `self-update`(`update`는 Python과 같이 `knowledge_update`).
- 릴리스: 태그 push 시 CI가 Linux(x86_64, 정적 musl), macOS(universal), Windows(x86_64) 실행 파일과 `SHA256SUMS`를 GitHub Release에 올린다.

### 비범위
- 코드 서명(사용자 결정으로 생략. SmartScreen·Gatekeeper 첫 실행 경고는 안내로 대응).
- Python 클라이언트 폐기(둘 다 유지). 한 PC에는 둘 중 하나만 설치한다.
- 서버 변경(`server_info.release`를 그대로 쓴다).

### 완료 기준
- 3개 OS CI에서 Rust 단위·통합 테스트(모의 MCP 서버 포함)와 실제 설치·제거 시험 통과.
- 개발 서버에서 Python `axk`와 Rust `axk`의 출력이 같은 명령 묶음에서 일치(시각·id처럼 매번 다른 값 제외).
- 운영 반영 후 GitHub Release의 실행 파일로 이 PC의 빈 HOME에 설치·doctor·검색·저장소·제거 성공.

## 2. 에셋
없음. 화면 요소가 없고, 시험 데이터는 테스트 안의 합성 값과 개발 서버의 `seed_demo.py`를 쓴다.

## 3. 설계
### 3.1 모듈
`rust/` (Cargo 패키지 `axk`):
| 모듈 | 역할 |
|---|---|
| `main.rs` | 인자 해석(clap), 명령 분기, 출력·종료 코드 |
| `mcp.rs` | Streamable HTTP JSON-RPC(initialize, tools/list 페이지, tools/call). 응답은 JSON 또는 SSE `data:` 줄. 리다이렉트 미추적, 상태 401/403 구분 |
| `cli.rs` | Python과 같은 인자 규칙(space 소문자, `-`는 stdin, 검색 옵션, remember 기본 공간 규칙, 스키마 기반 인자와 타입 맞춤) |
| `storage.rs` | 값은 파일·stdin에서만, secret은 `--reveal-secret`+새 `--output`(600) |
| `scope.rs` | `~/.local/share/axknowledge/projects.json` 경로 규칙, `safe_record`, init/attach/detach/projects/sync, 파일 잠금(std `File::lock`: Linux·macOS flock, Windows LockFileEx — Python `msvcrt.locking`과 같은 바이트를 덮어 서로 배제) |
| `doctor.rs` | 서버·버전·업데이트·스킬·저장소 보고 |
| `install.rs` | install / uninstall / update |

크레이트: `clap`(builder), `ureq`(rustls, 차단 I/O), `serde_json`(`preserve_order`), `sha2`, `base64`, `regex`, `dunce`(Windows 경로 정규화가 Python `resolve()`와 같도록), `self-replace`(실행 중인 Windows 실행 파일 교체·삭제), Windows 전용 `winreg`·`windows-sys`(사용자 환경 변수와 변경 알림).

### 3.2 계약 (Python과 같음)
- 환경: `KG_URL`, `KG_TIMEOUT`(기본 60, 연결 최대 10), `KG_CLIENT`(기본 호스트 이름), `KG_AGENT`(기본 `axk-cli`), `KG_STORAGE_TOKEN_FILE`(기본 `~/.config/ax/storage-token`). 홈은 POSIX `HOME`, Windows `USERPROFILE`.
- 출력: stdout에 JSON(들여쓰기 2, 비ASCII 그대로, 키 순서 유지). 실패는 stderr에 `{"error", ...}`. 종료 코드 1 도구, 2 사용법, 3 연결·설정.
- 도구 오류 본문 `{code, message, retryable, next}`는 Python과 같이 펼친다.
- doctor: Rust 실행 파일은 서버의 `axk.py` 해시와 비교할 수 없으므로 `cli_current`는 "클라이언트 버전 == 서버 릴리스 버전", 보고에 `"implementation": "rust"`를 넣는다. 스킬은 같은 해시 비교.

### 3.3 설치 (`axk install`)
| 항목 | 내용 |
|---|---|
| 실행 파일 | 자기 자신을 `~/.local/bin/axk`(Windows `axk.exe`)로 복사. 이미 그 위치면 그대로 |
| 스킬·확장 | 실행 파일에 포함된 `SKILL.md`, `axknowledge-policy.ts`를 `~/.omp/agent/skills/axknowledge/`, `~/.omp/agent/extensions/`에 복사 |
| MCP | `mcp.json`의 `ax` 항목. Python 설치기와 같은 형식(토큰: POSIX `!printf` 헤더, Windows 사용자 환경 변수 `AX_STORAGE_AUTHORIZATION`) |
| 상태 | `~/.local/share/axk/installed.json`(버전, 소유 파일의 SHA-256, MCP 항목, 토큰 경로) |
| 보호 | 계획 표시 후 승인(또는 `--yes`), `mcp.json` 백업, 다른 `ax` 항목·설치기 것이 아닌 파일이면 중지, Python 클라이언트가 설치돼 있으면 중지(먼저 `install.py uninstall`) |
- uninstall: 소유 항목만 제거(실행 중인 자신은 `self-replace`로 삭제), `ax` 항목은 기록과 같을 때만, Windows 환경 변수, `--remove-token`일 때 토큰 파일.
- self-update: 서버 `server_info.release.tag`(또는 `--tag`)의 GitHub Release에서 이 OS 파일과 `SHA256SUMS`를 HTTPS로 받아 대조 → 자신을 교체 → 새 실행 파일로 `install --yes` 재실행(스킬·확장 갱신). 실패하면 기존 실행 파일 유지.
- 정책 확장: Windows에서 `axk.exe`가 있으면 셸 없이 실행, 없으면 Python 설치본의 `axk.cmd`.

### 3.4 신뢰
GitHub Release(HTTPS)가 기준이다. CI가 태그 커밋에서 빌드해 올리고 `SHA256SUMS`를 함께 둔다. 서명이 없으므로 첫 실행 경고를 문서로 안내한다. MCP 요청은 리다이렉트를 따르지 않는다(토큰 보호). GitHub 다운로드는 GitHub 도메인 리다이렉트만 허용한다.

### 3.5 테스트 시나리오
| # | 계층 | 시나리오 | 기대 |
|---|---|---|---|
| R1 | 단위 | 검색·remember·update 인자 규칙, `-` stdin, 공간 목록 | Python `test_cli`와 같은 결과 |
| R2 | 단위 | storage: secret 규칙, 값 출처, kind, 토큰 파일 권한 | 같은 오류·인자 |
| R3 | 단위 | 경로 규칙·`safe_record`·descriptor 검증 | Python과 같은 판정 |
| R4 | 단위 | 레지스트리 동시 등록 16건 | 손실 없음 |
| R5 | 단위 | doctor 버전 판정 | required/available/None |
| M1 | 통합(모의 서버) | 호출 성공·도구 오류 본문·JSON-RPC 오류·401·403·연결 실패·SSE 응답·한글 | 종료 코드와 출력 |
| I1-I6 | 통합(임시 HOME) | 설치 2회 무변경·다른 설정 보존, 다른 `ax` 항목 중지, Python 클라이언트 있으면 중지, 제거는 소유 항목만, MCP 전용+토큰 헤더(Windows는 환경 변수 대용 파일), 실행 중 자신 삭제 | 각 기대 |
| U1 | 통합 | update: 해시 불일치면 기존 유지, 일치면 교체 후 버전 변경 | 로컬 파일 URL로 시험 |
| L1 | 라이브 | 개발 서버에서 Python·Rust 같은 명령 출력 대조(쓰기 포함) | 일치 |
| L2 | 라이브 | GitHub Release 실행 파일로 빈 HOME 설치·doctor·검색·storage·제거 | 성공 |

## 4. 결과 (2026-12-27)
| 시나리오 | 결과 | 근거 |
|---|---|---|
| R1-R5, M1 | 통과 | `cargo test`: 단위 8, 모의 MCP 서버 통합 16(인자 규칙, 도구 오류 본문, JSON-RPC 오류, 401/403/307/연결 실패, SSE, 한글, 스키마 옵션, storage 규칙, scope·init, doctor) |
| I1-I6, U1 | 통과 | `cargo test`: 설치 2회 무변경·다른 설정 보존, 다른 `ax` 중지, Python 설치본 있으면 중지, 남의 파일 중지, 제거(실행 중 자신 포함), MCP 전용+토큰, self-update 해시 불일치 유지·일치 교체 |
| CI | 통과 | `client.yml` rust: ubuntu, windows, macos-latest(arm64), macos-15-intel. 정책 확장이 실제 실행 파일로 프로젝트 범위를 읽음 |
| 릴리스 | 통과 | `release.yml`: Linux 정적(musl), macOS universal(lipo), Windows 정적 CRT. 각 OS 테스트 후 GitHub Release v0.3.0 + `SHA256SUMS` |
| L1 | 통과 | `dev.py verify`(종료 0, Python 183 tests): `test_live.rust_parity`가 쓰기·읽기·스키마 도구·call·이력·이웃·검색 2종·tools·충돌 오류·없는 도구·없는 기록·storage 4종·secret 거절 2종에서 Python과 출력·종료 코드 일치 |
| L2 | 통과 | 이 PC의 빈 HOME에서 GitHub Release의 Linux 파일을 받아 `SHA256SUMS` 대조 → `install --storage-token-file` → `doctor`(rust, 최신, 도구 27, 스킬 최신, storage ok) → 운영 검색 → storage exists → secret 거절(파일 미생성) → `self-update`(같은 버전 무변경, `--force`는 GitHub에서 받아 교체) → `uninstall`(토큰·설정 백업만 남음) |

운영 반영: 백업 후 롤백 사본 `rollback-wo29-20261227T012944.tar.gz`, Python 클라이언트 0.3.0과 안내(`/mcp.md` 4번 실행 파일 설치)를 배포, `server_info.release.tag` = `v0.3.0`.

미검증: 실제 Windows·macOS PC에서의 첫 실행 경고(SmartScreen·Gatekeeper) 처리와 OMP 재시작 후 환경 변수 헤더 적용. 사용자 시험(WO-27)에서 확인한다.

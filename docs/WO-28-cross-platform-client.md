# WO-28 axk 클라이언트 Windows·macOS 지원

상태: 구현 완료 · CI 3-OS 검증 · 운영 반영 완료 (2026-12-26) · 릴리스 v0.2.0
근거: 사용자 요청 2026-12-26("다른 PC는 윈도우야. 윈도우 환경과 Mac 환경에서도 가능하도록 해주고 검증해줘").

## 1. 기획
WO-24~26 클라이언트(설치기·`axk`·OMP 정책 확장)는 Linux 전용이었다. Windows·macOS에서 같은 신뢰 기준(GitHub 태그 manifest + LAN zip 해시 대조)과 같은 보호 규칙(계획 승인, 백업, 이름 충돌 시 중지, 실패 시 이전 버전 유지, 설치기 것만 제거)으로 설치·업데이트·제거한다.

## 2. 설계
| 항목 | Linux·macOS | Windows |
|---|---|---|
| 실행기 | `~/.local/bin/axk` (sh) | `~/.local/bin/axk.cmd` |
| 스킬·확장 | 복사(0.1.x 링크는 업데이트 시 교체, 제거 시 링크도 인식) | 복사(심볼릭 링크는 관리자/개발자 모드 필요) |
| 저장소 토큰 헤더 | `!printf 'Bearer %s' "$(cat …/storage-token)"` | 사용자 환경 변수 `AX_STORAGE_AUTHORIZATION`(HKCU) 이름을 헤더 값으로. OMP 재시작 필요 |
| 토큰 파일 권한 검사 | 600 강제 | 모드 비트 없음, 프로필 ACL에 의존 |
| 레지스트리 잠금 | `fcntl.flock` | `msvcrt.locking` |
| 정책 확장 | 실행기 직접 실행 | `axk.cmd`를 셸로, 경로 따옴표(공백 대비) |
- 최소 Python 3.11(`httpx2` 요구). 설치기가 변경 전에 버전·venv를 점검한다. 설치기 자체는 표준 라이브러리만 쓴다.
- 파일 I/O는 UTF-8 명시, Windows 콘솔 출력도 UTF-8, `--output` 비밀값 파일은 바이너리 그대로. `.gitattributes`로 줄바꿈 변환 금지(릴리스 해시가 OS와 무관).

## 3. 테스트 시나리오
| # | 계층 | 시나리오 |
|---|---|---|
| I1-I8 | 단위(3 OS) | 기존 설치기 시나리오를 OS 공통으로(`USERPROFILE`, 실행기 이름, 헤더 형식) |
| I7 | 단위 | Windows: 헤더=환경 변수 이름, 값은 사용자 환경에만. POSIX: 헤더 명령 실행 결과가 `Bearer <토큰>` |
| I9 | 단위(POSIX) | 0.1.x 링크 배치에서 업데이트·제거 |
| I10 | CI | 실제 venv+pip 설치, 실행기, 연결 실패 종료 코드 3, 한글 입력 |
| I11 | 단위 | Python 3.10은 변경 전에 거절 |
| E1 | 단위 | 레지스트리 동시 등록 16건 손실 없음 |
| P1 | CI | 정책 확장이 공백 있는 HOME에서 실행기를 실행하고, 실행기가 없으면 범위를 만들지 않음 |

## 4. 결과
| 환경 | 결과 |
|---|---|
| GitHub Actions ubuntu-latest, windows-latest (3.11, 3.13) | 전부 성공(실행 2, 3) |
| macos-15-intel (3.11, 3.13), macos-latest arm64 (3.11) | 성공. macos-latest 3.13 1건은 러너 미할당으로 취소, macos-14는 이 계정에서 미지원 |
| 로컬 `dev.py verify` | 종료 0, 182 tests OK(I10은 CI 전용 skip) |
- 발견·수정: 첫 CI에서 Python 3.10 작업 실패 → 클라이언트 의존성이 3.11+를 요구함을 확인, 문서·manifest·설치기 점검을 3.11로 고침.
- 미검증: 실제 Windows PC의 OMP에서 환경 변수 헤더가 적용되는지(OMP 문서 규칙 기준), macOS Gatekeeper·회사 정책 환경. 사용자 시험(WO-27)에서 확인한다.

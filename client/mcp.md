# ax 연결 안내 (axknowledge)

ax는 팀이 함께 쓰는 기억 장치다. 프로젝트별 결정·실험 결과·근거를 담은 **지식 그래프**(`knowledge_*` 도구)와 설정값·측정값·작은 파일을 경로로 두는 **저장소**(`storage_*` 도구)를 MCP 하나로 제공한다.

- MCP 주소: `http://192.168.219.105:8742/mcp`
- 이 안내: `http://192.168.219.105:8742/mcp.md` (MCP 리소스 `ax://installation`과 같은 내용)
- 웹 화면: `http://192.168.219.105:8742/`

## 에이전트가 먼저 지킬 것
1. 설정을 바꾸기 전에 **사용자에게 변경 내용(파일 경로와 추가할 항목)을 보여 주고 승인**받는다. 기존 MCP 항목을 지우거나 덮어쓰지 않는다. 같은 이름(`ax`)이 이미 있으면 멈추고 묻는다.
2. 토큰 값은 채팅·명령 인자·설정 파일 본문·Git·로그에 넣지 않는다. 설정에는 토큰 파일을 읽는 명령(Windows는 환경 변수 이름)만 둔다.
3. 전역 설정(모든 프로젝트)과 프로젝트 설정(이 폴더만) 중 어디에 둘지 사용자에게 묻는다.

## 접속 조건과 위험
| 항목 | 내용 |
|---|---|
| 네트워크 | 사내 LAN `192.168.219.0/24` 안에서만 응답한다. 밖에서는 403 |
| 암호화 | 없음(HTTP 평문). 신뢰하는 네트워크에서만 사용한다 |
| 지식 | 인증 없이 모든 공간을 읽고 쓸 수 있다. 쓰기 통제는 에이전트 정책(`ax://skill`)뿐이다 |
| 저장소 | 토큰 필요. 일반 토큰은 `secret/` 밖의 모든 경로, 관리자 토큰은 비밀값까지 읽고 지운다 |
| 외부 전송 | 기본 검색(auto)은 질의를 외부 임베딩·판정 API로 보낸다. 민감한 질의는 `mode=local` |

## 1. MCP만 연결 (설치 없음, 권장)
OMP 기준. 전역은 `~/.omp/agent/mcp.json`, 프로젝트는 `<프로젝트>/.omp/mcp.json`의 `mcpServers`에 항목 하나를 **추가**한다.

```json
{
  "mcpServers": {
    "ax": { "type": "http", "url": "http://192.168.219.105:8742/mcp" }
  }
}
```

다른 MCP 클라이언트도 같은 주소의 Streamable HTTP 서버로 등록한다. 서버 이름은 `ax`로 하면 도구가 `mcp__ax_knowledge_search`, `mcp__ax_storage_get`처럼 보인다.

## 2. 저장소 권한 추가 (선택)
1. 관리자에게 토큰 파일을 **채팅이 아닌 경로**(직접 복사, 사내 파일 전달)로 받는다. 기본은 일반 토큰이다.
2. 이 PC의 사용자만 읽는 곳에 둔다: `~/.config/ax/storage-token` (Windows: `%USERPROFILE%\.config\ax\storage-token`).
3. 위 `ax` 항목에 헤더를 추가한다. 전체 설치(4번)를 쓰면 설치기가 이 단계를 대신한다.

**Linux·macOS**: 폴더 `chmod 700`, 파일 `chmod 600`. OMP는 `!`로 시작하는 값을 명령으로 실행해 결과를 헤더로 쓴다.

```json
"headers": { "Authorization": "!printf 'Bearer %s' \"$(cat \"$HOME/.config/ax/storage-token\")\"" }
```

**Windows**: OMP는 값이 환경 변수 이름이면 그 값을 쓴다. 사용자 환경 변수에 `Bearer <토큰>`을 넣고(PowerShell, 값이 화면에 나오지 않는다) OMP를 다시 시작한다.

```powershell
[Environment]::SetEnvironmentVariable("AX_STORAGE_AUTHORIZATION", "Bearer " + (Get-Content -Raw "$HOME\.config\ax\storage-token").Trim(), "User")
```
```json
"headers": { "Authorization": "AX_STORAGE_AUTHORIZATION" }
```
사용자 환경 변수는 이 Windows 계정의 프로그램이 읽을 수 있다. 공용 계정에서는 쓰지 않는다.

토큰이 틀리면 연결 전체가 401로 거절된다(익명으로 바뀌지 않는다). 토큰이 없으면 지식 도구만 쓴다.

## 3. 확인
1. MCP를 다시 불러온다(OMP: `/mcp reload` 또는 새 세션).
2. `server_info`를 호출한다. `tools.count`가 27, 저장소를 쓰는 PC는 `storage_exists`(예: `global/notes/x`)가 오류 없이 `exists` 값을 돌려주면 정상이다.
3. `space_list`로 접근 가능한 공간을 보고, 사용자와 이 작업 폴더가 쓸 공간을 정한다.
4. 사용법은 MCP 연결 시 받는 초기 지침과 `ax://skill`, 호출 예시는 `ax://examples`.

## 4. 실행 파일 하나로 설치 (권장) — Windows·macOS·Linux, Python 불필요
`axk` 명령(검색·등록·`axk storage`·`axk doctor`), 로컬 스킬 `skill://axknowledge`, 프로젝트 폴더에서 지식 범위를 알려 주는 OMP 확장, MCP 항목 `ax`를 실행 파일 하나가 설치한다.

1. GitHub Release(https://github.com/layorixinc/axknowledge/releases/latest)에서 OS에 맞는 파일과 `SHA256SUMS`를 받는다. 현재 태그는 MCP `server_info`의 `release.tag`.
   - Windows: `axk-windows-x86_64.exe` · macOS(Intel·Apple Silicon): `axk-macos-universal` · Linux x86_64: `axk-linux-x86_64`
2. 해시를 확인한다: Windows `Get-FileHash .\axk-windows-x86_64.exe` · macOS `shasum -a 256 axk-macos-universal` · Linux `sha256sum axk-linux-x86_64` 값이 `SHA256SUMS`의 해당 줄과 같아야 한다.
3. 실행한다. 변경 계획을 보여 주고 승인을 묻는다. 저장소 권한도 넣으려면 `--storage-token-file <관리자에게 받은 파일>`을 붙인다.

Windows (PowerShell):
```powershell
.\axk-windows-x86_64.exe install
```
macOS·Linux:
```bash
chmod +x axk-macos-universal          # Linux: axk-linux-x86_64
xattr -d com.apple.quarantine axk-macos-universal   # macOS만, 브라우저로 받은 경우
./axk-macos-universal install
```

- 서명하지 않은 파일이다. Windows SmartScreen이 막으면 "추가 정보 → 실행", macOS는 위 `xattr` 또는 "시스템 설정 → 개인정보 보호 및 보안 → 확인 없이 열기".
- 설치 위치: `~/.local/bin/axk`(Windows `axk.exe`), 스킬 `~/.omp/agent/skills/axknowledge`, 확장 `~/.omp/agent/extensions/axknowledge-policy.ts`, 기록 `~/.local/share/axk/`, MCP 항목 `ax`(설정 파일은 먼저 백업). `~/.local/bin`이 PATH에 없으면 알려 준다.
- Windows 저장소 토큰은 2번의 사용자 환경 변수 방식으로 설정된다. 설치 후 OMP를 다시 시작한다.
- 같은 이름의 기존 MCP 항목·스킬·실행 파일이 axk 것이 아니거나 Python 설치본(5번)이 있으면 아무것도 바꾸지 않고 멈춘다. MCP 항목만 넣으려면 `install --mode mcp`.
- 확인: `axk doctor`. 프로젝트 연결은 그 폴더에서 `axk init --profile development` 또는 `axk attach`.
- 업데이트: `axk self-update`(서버가 알리는 릴리스를 GitHub에서 받아 `SHA256SUMS`와 대조한 뒤 교체, 실패하면 기존 파일 유지). 제거: `axk uninstall`(토큰 파일까지 지우려면 `--remove-token`).

## 5. Python 설치본 (axk.py) — Python 3.11 이상
Python으로 실행하는 같은 기능의 설치본이다. 실행 파일(4번)과 함께 설치하지 않는다.

신뢰 기준은 GitHub 공개 저장소의 **태그**다. 설치기와 릴리스 명세(manifest)는 GitHub에서 HTTPS로 받고, 큰 파일은 이 서버에서 받아 manifest의 SHA-256과 대조한다. `curl | sh`처럼 받은 내용을 바로 실행하지 않는다.

1. 현재 릴리스 태그를 확인한다: MCP `server_info`의 `release.tag` 또는 `http://192.168.219.105:8742/client/manifest.json`의 `tag`.
2. 설치기를 GitHub 태그에서 받아 **내용을 읽어 본 뒤** 실행한다(`<태그>` 예: `v0.3.0`). 실행하면 변경 계획을 보여 주고 승인을 묻는다. 저장소 권한도 넣으려면 `--storage-token-file <관리자에게 받은 파일>`을 붙인다.

Linux·macOS:
```bash
curl -fsSLo /tmp/axk-install.py https://raw.githubusercontent.com/layorixinc/axknowledge/<태그>/client/install.py
less /tmp/axk-install.py
python3 /tmp/axk-install.py install --tag <태그>
```

Windows (PowerShell):
```powershell
curl.exe -fsSLo "$env:TEMP\axk-install.py" https://raw.githubusercontent.com/layorixinc/axknowledge/<태그>/client/install.py
notepad "$env:TEMP\axk-install.py"
py "$env:TEMP\axk-install.py" install --tag <태그>
```

- Python: 3.11 이상. Ubuntu·Debian은 `sudo apt install python3-venv`, macOS 기본 `/usr/bin/python3`(3.9)는 안 되므로 python.org 또는 Homebrew Python, Windows는 python.org 설치본(`py` 실행기). 다른 Python은 `--python <경로>`. 조건이 안 맞으면 아무것도 바꾸지 않고 멈춘다.
- 설치 위치: `~/.local/share/axk-client/`(릴리스별 폴더와 가상환경), 실행기 `~/.local/bin/axk`(Windows `axk.cmd`), 스킬·확장 `~/.omp/agent/skills/axknowledge`, `~/.omp/agent/extensions/axknowledge-policy.ts`, MCP 항목 `ax`(설정 파일은 먼저 백업). `~/.local/bin`이 PATH에 없으면 설치기가 알려 준다.
- Windows 저장소 토큰: 2번의 사용자 환경 변수 방식으로 설정된다. 설치 후 OMP를 다시 시작한다.
- 같은 이름의 기존 MCP 항목·스킬·실행기가 설치기 것이 아니면 아무것도 바꾸지 않고 멈춘다.
- MCP 항목만 넣으려면 `--mode mcp`.
- 확인: `axk doctor`(서버·CLI·스킬·도구 수·릴리스·저장소 접근을 보고). 프로젝트 연결은 그 폴더에서 `axk init --profile development` 또는 `axk attach`.
- 업데이트: 새 태그로 같은 명령을 다시 실행한다. 새 버전 점검이 실패하면 이전 버전이 그대로 남는다. `axk doctor`가 업데이트 필요 여부를 알려 준다.

## 6. 제거
- 실행 파일 설치: `axk uninstall`.
- Python 설치본: `python3 /tmp/axk-install.py uninstall`, Windows는 `py "$env:TEMP\axk-install.py" uninstall`(설치기가 만든 것만 지운다. Windows 사용자 환경 변수도 지운다. 프로젝트 매핑·다른 설정·서버 데이터는 남는다. 토큰 파일까지 지우려면 `--remove-token`).
- MCP만 직접 연결한 경우: 설정 파일에서 `ax` 항목만 지우고 MCP를 다시 불러온다. 토큰 파일 `~/.config/ax/storage-token`(Windows는 사용자 환경 변수 `AX_STORAGE_AUTHORIZATION`도)은 필요 없으면 지운다.

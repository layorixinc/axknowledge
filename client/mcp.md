# ax 연결 안내 (axknowledge)

ax는 팀이 함께 쓰는 기억 장치다. 프로젝트별 결정·실험 결과·근거를 담은 **지식 그래프**(`knowledge_*` 도구)와 설정값·측정값·작은 파일을 경로로 두는 **저장소**(`storage_*` 도구)를 MCP 하나로 제공한다.

- MCP 주소: `http://192.168.219.105:8742/mcp`
- 이 안내: `http://192.168.219.105:8742/mcp.md` (MCP 리소스 `ax://installation`과 같은 내용)
- 웹 화면: `http://192.168.219.105:8742/`

## 에이전트가 먼저 지킬 것
1. 설정을 바꾸기 전에 **사용자에게 변경 내용(파일 경로와 추가할 항목)을 보여 주고 승인**받는다. 기존 MCP 항목을 지우거나 덮어쓰지 않는다. 같은 이름(`ax`)이 이미 있으면 멈추고 묻는다.
2. 토큰 값은 채팅·명령 인자·설정 파일 본문·Git·로그에 넣지 않는다. 설정에는 토큰 **파일**을 읽는 명령만 둔다.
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
2. 이 PC의 사용자만 읽게 둔다: `mkdir -p ~/.config/ax && chmod 700 ~/.config/ax`, 파일은 `~/.config/ax/storage-token`, `chmod 600`.
3. 위 `ax` 항목에 헤더를 추가한다. OMP는 `!`로 시작하는 값을 명령으로 실행해 결과를 헤더로 쓴다.

```json
"headers": { "Authorization": "!printf 'Bearer %s' \"$(cat \"$HOME/.config/ax/storage-token\")\"" }
```

토큰이 틀리면 연결 전체가 401로 거절된다(익명으로 바뀌지 않는다). 토큰이 없으면 지식 도구만 쓴다.

## 3. 확인
1. MCP를 다시 불러온다(OMP: `/mcp reload` 또는 새 세션).
2. `server_info`를 호출한다. `tools.count`가 27, 저장소를 쓰는 PC는 `storage_exists`(예: `global/notes/x`)가 오류 없이 `exists` 값을 돌려주면 정상이다.
3. `space_list`로 접근 가능한 공간을 보고, 사용자와 이 작업 폴더가 쓸 공간을 정한다.
4. 사용법은 MCP 연결 시 받는 초기 지침과 `ax://skill`, 호출 예시는 `ax://examples`.

## 4. 전체 설치 (axk CLI, 스킬, OMP 정책 확장) — Linux, Python 3.10 이상
MCP 연결에 더해 `axk` 명령(검색·등록·`axk storage`·`axk doctor`), 로컬 스킬 `skill://axknowledge`, 프로젝트 폴더에서 지식 범위를 알려 주는 OMP 확장을 설치한다. Windows·macOS는 아직 지원하지 않으므로 1번(MCP만 연결)을 쓴다.

신뢰 기준은 GitHub 공개 저장소의 **태그**다. 설치기와 릴리스 명세(manifest)는 GitHub에서 HTTPS로 받고, 큰 파일은 이 서버에서 받아 manifest의 SHA-256과 대조한다. `curl | sh`처럼 받은 내용을 바로 실행하지 않는다.

1. 현재 릴리스 태그를 확인한다: MCP `server_info`의 `release.tag` 또는 `http://192.168.219.105:8742/client/manifest.json`의 `tag`.
2. 설치기를 GitHub 태그에서 받아 **내용을 읽어 본 뒤** 실행한다(`<태그>` 예: `v0.1.0`).

```bash
curl -fsSLo /tmp/axk-install.py https://raw.githubusercontent.com/layorixinc/axknowledge/<태그>/client/install.py
less /tmp/axk-install.py
python3 /tmp/axk-install.py install --tag <태그>                      # 변경 계획을 보여 주고 승인을 묻는다
python3 /tmp/axk-install.py install --tag <태그> --storage-token-file <관리자에게 받은 파일>   # 저장소 권한 포함
```

- 설치 위치: `~/.local/share/axk-client/`(릴리스별 폴더와 가상환경), 실행기 `~/.local/bin/axk`, 스킬·확장 링크 `~/.omp/agent/skills/axknowledge`, `~/.omp/agent/extensions/axknowledge-policy.ts`, MCP 항목 `ax`(설정 파일은 먼저 백업).
- 같은 이름의 기존 MCP 항목·스킬·실행기가 설치기 것이 아니면 아무것도 바꾸지 않고 멈춘다.
- MCP 항목만 넣으려면 `--mode mcp`.
- 확인: `axk doctor`(서버·CLI·스킬·도구 수·릴리스·저장소 접근을 보고). 프로젝트 연결은 그 폴더에서 `axk init --profile development` 또는 `axk attach`.
- 업데이트: 새 태그로 같은 명령을 다시 실행한다. 새 버전 점검이 실패하면 이전 버전이 그대로 남는다. `axk doctor`가 업데이트 필요 여부를 알려 준다.

## 5. 제거
- 전체 설치: `python3 /tmp/axk-install.py uninstall`(설치기가 만든 것만 지운다. 프로젝트 매핑·다른 설정·서버 데이터는 남는다. 토큰 파일까지 지우려면 `--remove-token`).
- MCP만 직접 연결한 경우: 설정 파일에서 `ax` 항목만 지우고 MCP를 다시 불러온다. 토큰 파일 `~/.config/ax/storage-token`은 필요 없으면 지운다.

# KG-42 Knowledge LAN 개방 접근 (인증 제거, 보안은 후속 과제)

상태: 기획 확정 · 에셋 미착수 · 설계 미착수 · 구현 미착수 · 라이브 검증 미착수

## 1. 기획

### 배경과 결정

Knowledge 서버(웹 `/api`, MCP `/mcp`)는 Bearer 토큰과 공간별 read/write 권한(`access.json`)을 요구한다. 서비스는 신뢰 LAN(`192.168.219.0/24`) 전용이고, 토큰 배포·자격 불일치(작업지시서 WO-01의 `Space access denied`)가 작업을 막고 있다. 2026-12-25 사용자 결정: **안 C — Knowledge 인증·공간별 권한을 제거하고 LAN·Host·Origin 검사는 유지, Storage 토큰은 유지. 보안 강화는 추후 별도 과제.**

### 목표

LAN 안의 클라이언트(웹, OMP MCP, `kg` CLI)가 자격 없이 모든 공간을 읽고 쓸 수 있다. 브라우저 경유 공격(CSRF·DNS 리바인딩)과 LAN 밖 접근은 지금처럼 거부한다.

### 범위

- `server.py`: 토큰 로드·검사, 공간별 권한(`allowed`/`check`), 관리자 전용 검사 제거. LAN 대역·Host·Origin·요청 크기·용량 제한·자기신고 라벨 검증은 유지.
- `studio.py`: 공간 권한 판단 제거.
- 웹: 로그인 화면·토큰·로그아웃·읽기 전용 표시 제거, 상단에 "인증 없음 · LAN 개방" 표시.
- `kg.py`: 토큰 파일 요구 제거.
- `dev.py`: 임시 토큰·`access.json` 생성 제거.
- 테스트: 자격 기반 시나리오를 개방 계약으로 교체, LAN 밖 거부·Origin 거부 회귀 유지.
- 문서: `AGENTS.md`, `README.md`, `HANDOFF.md`, `skills/knowledge/SKILL.md`.

### 비범위

- Storage MCP(`/storage`) 인증. 토큰 유지(유료 API 키 보관).
- 운영 반영(배포, 운영 `access.json`·OMP 전역 MCP 헤더 변경). 별도 승인 후 진행한다. 운영 서버는 배포 전까지 계속 토큰을 요구하므로 OMP 전역 `knowledge` MCP의 Authorization 헤더는 그대로 둔다.
- 새 인증 방식(IP 기반 권한 등)과 TLS.

### 위험(수용)

- 같은 대역의 모든 기기가 모든 공간(`personal` 포함)을 읽고 수정·삭제할 수 있다. 삭제는 soft delete이고 이력·복원·감사가 남는다.
- 읽기 전용 에이전트 세션이 없어진다. 에이전트 쓰기 통제는 `skills/knowledge/SKILL.md` 승인 정책에만 의존한다.
- 작성자 식별은 접속 IP와 자기신고 라벨(`X-KG-Client`, `X-KG-Agent`)뿐이다. 새 변경 기록에는 `principal`이 없다(기존 기록은 유지).

### 작업지시서 영향

- WO-01: "읽기 전용 세션 등록 거절"은 서버에서 보장하지 않는다. 쓰기 성공과 다른 공간 쓰기 가능 여부를 개방 계약으로 다시 정의한다.
- WO-06: `SPACE_ACCESS_DENIED`는 발생하지 않는다. LAN/Origin 거부(HTTP 403)와 도구 오류를 구분한다.
- WO-08: 읽기 세션 B는 "쓰기 도구를 쓰지 않는 세션"으로 정의한다.

### 완료 기준

- 자격 없이 `/mcp`의 모든 도구와 `/api`의 모든 동작이 성공한다(Authorization 헤더가 있어도 무시).
- LAN 밖 클라이언트 403, `/mcp`의 Origin 헤더 403, `/api`의 잘못된 Host/Origin 403이 유지된다.
- 웹은 로그인 없이 공간 목록·검색·편집·그래프가 동작한다.
- 변경 기록 actor는 `{ip, client, agent}`이고 이력·감사 조회가 동작한다.
- `dev.py verify`, `storage.sandbox verify` 통과.

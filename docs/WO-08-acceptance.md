# WO-08 UI 없는 두 세션 인수 시험

상태: 기획 확정 · 설계 확정 · 시험 작성·통과(개발 격리) · 운영 적용 해당 없음(시험만)

## 기획·설계

`test_acceptance.py`가 스스로 임시 FalkorDB·Knowledge MCP·Storage를 루프백에 띄운다. 운영에 접속하지 않는다. `dev.py verify`에 포함했다. 세션은 각자 연결과 `X-KG-Agent`를 갖는 독립 MCP 클라이언트다(KG-42 이후 자격은 없고 작성자 라벨만 구분).

| 단계 | 시나리오 | 확인 |
|---|---|---|
| 1 | 세션 A가 출처 있는 결정(`knowledge_remember`) 등록, 같은 입력 재전송 | `created` 후 `duplicate`, 같은 ID |
| 2 | 새 세션 B가 ID 없이 "몸통이 찌그러진 이유가 뭐였지?"(`local`) | 1위가 A의 기록, `knowledge_read`로 본문·출처 전체 일치 |
| 3 | A가 최신 revision으로 대체(`replaces`·`revision`), B 재검색, 세션 C가 revision 1로 수정 | B가 revision 2·새 본문 확인, C는 `REVISION_CONFLICT`, 기록은 revision 2·A의 본문 유지(이력 작성자 `session-a`) |
| 4 | 같은 임시 DB를 둔 채 MCP 서버만 종료·재시작 | 검색 revision 2, 이력 `update`·`write`, `knowledge_restore`로 version 1 복원(revision 3), Origin 요청 403 |
| 5 | 별도 임시 Storage에 합성값 등록 | 일반 경로 저장, 비밀 경로 응답에 값 없음, `exists` 참, `reveal_secret` 없이 조회 거부, 명시 시에만 조회, 토큰 없으면 401 |
| 5 | Storage 종료 후 B의 로컬 검색 | 결과 있음, `mode: local` |

임시 DB 폐기(샌드박스 종료)는 시험 끝에서만 일어나며, 4단계의 재시작과 구분된다.

## 결과 (2026-12-25)

`dev.py verify` 종료 0: `PASS WO-08 …` 출력, unittest 103 OK, 브라우저·부하·LAN 시험 통과. 시험 후 임시 컨테이너가 남지 않았다.

권한 거부(읽기 전용 세션의 등록 거절, 다른 공간 쓰기 거절)는 KG-42에서 인증을 없앴으므로 서버 시험 대상이 아니다. 보안 작업 때 다시 넣는다.

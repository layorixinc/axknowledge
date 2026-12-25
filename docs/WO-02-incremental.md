# WO-02 백업·복구 검증 후 증분 수집 재개

상태: 완료 · 운영 증분 수집·백업 타이머 재개 (2026-12-25 23:39, 사용자 승인)

## 1. 실행 경로 대조 (2026-12-25, 운영 읽기)

| 항목 | 증분 수집 `knowledge-incremental` | 백업 `knowledge-backup` |
|---|---|---|
| 코드 | `~/PROJECTS/knowledge-service/incremental.py` (운영 디렉터리, 2026-12-25 WO-03 반영본) | `~/PROJECTS/knowledge-service/backup.py run --keep 7` |
| 대상 | 운영 MCP `http://192.168.219.105:8742/mcp`(쓰기는 `knowledge_write/update/delete/restore`만) | FalkorDB `gamestudio-gt-db`(127.0.0.1:16379) 읽기, 스냅샷 `~/.local/share/knowledge-backups/` |
| 소스 루트 | `~/PROJECTS/gamestudio` | - |
| 상태 파일 | `~/.local/share/knowledge-service/incremental-state.json`(0600, 17,340 항목, 공간 `gamestudio`) | - |
| 일정 | 매시간(부팅 15분 후, 지연 최대 5분) · 마지막 실행 18:04 성공(변경 0) · 현재 **꺼짐** | 매일 04:30(지연 최대 15분) · 오늘 수동 실행 2회 성공 · 현재 **꺼짐** |

- 쓰기는 한 서버(`knowledge-service`)로만 들어간다. 증분 수집은 DB에 직접 쓰지 않고 MCP를 거치므로 공간별 쓰기 직렬화·revision 검사·감사를 그대로 따른다. 개발 서버는 별도 임시 DB를 쓴다.
- 증분 서비스 유닛에 `KG_TOKEN_FILE` 환경변수가 남아 있지만 KG-42 이후 `kg.py`가 읽지 않는다(동작 영향 없음, 유닛 수정은 하지 않음).
- WO-03 재매핑한 레거시 절 기록 56건은 `migrate.py`로 들어온 것이라 증분 상태에 없다. 증분 수집이 건드리지 않는다.

## 2. 보호 범위와 복구 책임

| 대상 | Knowledge 백업 포함 | 보호 방법 |
|---|---|---|
| 지식 그래프(Claim·Version·Link·Audit) | 예 | 매일 스냅샷 + 격리 복구 대조(공간·Claim·버전·링크 수). 복구는 빈 격리 DB에서 먼저 확인 |
| 벡터(`vectors.sqlite`) | 예 | 스냅샷 함께 복사·검사 |
| 증분 상태 파일 | 아니오 | 잃어도 `incremental.py --init`으로 현재 그래프와 ID를 맞춰 다시 만든다(쓰기 없음). 운영자 책임 |
| Storage(`studio:storage:v1:*`) | 아니오 | `storage/README.md`의 별도 DUMP/RESTORE 절차. 같은 Redis를 쓰므로 전체 RDB 덮어쓰기·`FLUSHDB` 금지 |
| 접근 설정·토큰 | 해당 없음 | KG-42부터 Knowledge 접근 설정 없음. Storage 토큰은 별도 관리 |

## 3. 격리 시험 (`test_incremental` 17, `test_backup` 7, 모두 통과)

| 요구 | 시험 |
|---|---|
| 문서 추가·수정·삭제·복원, 재실행 변경 0 | `test_add_update_delete_then_idempotent`, `test_returning_file_restores_same_claim`, `test_growing_file_updates_in_place` |
| 수동 편집 보존 | `test_user_edit_is_never_overwritten_or_deleted`, `test_user_tombstone_is_not_resurrected` |
| 잘못된 소스 루트·추출 실패 | `test_wrong_root_cannot_delete_prior_documents`, `test_missing_root_or_failed_extraction_mutates_nothing` |
| 대량 삭제 방지 | `test_mass_delete_guard`, `test_delete_limits` |
| 미리보기(쓰기 없음) | `test_dry_run_touches_nothing` |
| 추출기 변경(WO-03) | `test_new_extractor_leaves_unchanged_files_alone` |
| 복구 무결성 | `test_roundtrip_restores_revisions_links_and_empty_spaces`, `test_tampering_and_structural_damage_are_detected`, `test_vector_copy_is_online_safe_and_checked` |

## 4. 운영 변경 예상표 (적용 안 함)

`incremental.py ~/PROJECTS/gamestudio`(미리보기, `--apply` 없음). 실행 전후 상태 파일 해시가 같아 쓰기가 없었음을 확인했다.

| 추가 | 수정 | 삭제 | 되살림 | 변경 없음 | 사용자 소유 |
|---|---|---|---|---|---|
| 2 | 10 | 1 | 0 | 17,342 | 0 |

- 추가 2건: `production/kg35-ycefYC/` 폴더(18:19 생성, 0700 권한, `renderers.png` 하나)의 파일 목록·단위 요약. 무작위 이름의 임시 폴더로 보이며 출처를 확인하지 못했다. **삭제하지 않았다.** 지우거나 남길지는 사용자 판단이 필요하다. 남겨 두면 다음 수집에서 기록 2건이 생긴다.
- 수정 10건·삭제 1건: `production` 영역 요약(새 폴더 때문에 다시 계산되는 요약 조각).
- 그 밖의 파일 변경 없음. 마지막 정상 실행(18:04) 이후 GameStudio 문서 변경이 없다.

## 5. 재개 절차 (승인 후)

1. 위 임시 폴더 처리 결정.
2. `systemctl --user start knowledge-backup.service` 성공·격리 복구 확인(오늘 21:35 성공분으로 대체 가능).
3. `systemctl --user start knowledge-incremental.service` 1회 수동 실행 → 결과가 예상표와 같은지, 재실행 시 변경 0인지 확인.
4. `systemctl --user enable --now knowledge-incremental.timer knowledge-backup.timer` 후 `systemctl --user list-timers`로 다음 실행 시각 확인.

## 6. 재개 결과 (사용자 승인 2026-12-25)

- 임시 폴더 `production/kg35-ycefYC/`는 사용자 결정으로 남겼다.
- 백업 `knowledge-20261225T143424433786Z` 성공·격리 복구 검증(공간 26, Claim 17,914, 버전 17,971, 벡터 17,522).
- 수동 1회차: 계획·적용 추가 2·수정 10·삭제 1, 충돌·오류 0 (예상표와 일치). 2회차: 변경 0.
- `systemctl --user enable --now knowledge-incremental.timer knowledge-backup.timer`. 활성화 직후 누락분 보충 실행(23:39) 변경 0. 다음 예약: 증분 2026-12-26 00:00, 백업 04:41.

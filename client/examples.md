# ax: typical calls

Spaces below are examples; use the ones the user named or the project maps to (`space_list` shows all).

## What did the project decide?
1. `knowledge_search {"query": "hitstop slow motion handling", "spaces": ["project:demo", "gamestudio"]}`
   - The first space is the project (primary); results carry `space_role` = primary/shared.
   - `priority: "project_decision"` means a relevant project decision was moved first.
2. No primary result? `knowledge_search {"query": "...", "spaces": ["project:demo"], "relation": "Decision"}`
3. `knowledge_read {"space": "project:demo", "id": "<id>", "version": <revision>}` before citing.
4. Answer with id, revision and a short verbatim quote. A shared record is research, not the project's choice.

## Why did something happen?
- `knowledge_search {"query": "몸통이 출렁거린 이유", "spaces": ["gamestudio"]}`; a cause often sits in the next chunk: follow `segment.next` with `knowledge_read`.
- `knowledge_neighbors {"space": "...", "id": "..."}` shows direct links; shared entities are not relations.

## Sensitive or private wording
- `knowledge_search {"query": "...", "spaces": [...], "mode": "local"}` (no external API calls).

## Past decisions
- `knowledge_search {"query": "...", "spaces": [...], "revisions": "all"}`; results with `superseded: true` are past versions, never the current decision.

## Record a verified result
- `knowledge_remember {"space": "project:demo", "subject": "level tile size", "relation": "Decision", "target": "16px", "fact": "Decided 16px for 640x360 internal resolution; reopen if the camera zoom changes. 검색어: 타일 크기, 픽셀", "source": "docs/design.md:12"}`
- Status `duplicate`: already known. `conflict`: an existing decision differs; show both to the user. Only after the user confirms: repeat with `"replaces": "<id>", "revision": <rev>`.
- Several independent facts: `knowledge_remember_many {"space": "...", "items": [{...}, {...}]}` (per-item status).

## Storage (needs a storage token)
- `storage_put {"path": "projects/demo/metrics/run-01", "value": {"fps": 60}, "kind": "json"}`
- `storage_get {"path": "projects/demo/metrics/run-01"}`
- `storage_list {"prefix": "projects/demo"}` (paths only; pass `next` as `after`)
- Cite a stored value from knowledge with `"source": "storage://projects/demo/metrics/run-01"`; write a new path per experiment instead of overwriting.

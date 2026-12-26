import json
import re
from collections import Counter
from pathlib import Path

from errors import Conflict, NotFound, describe

BULK = 50


RULES = Path.home() / '.local/share/axknowledge/projects.json'


def resolve(cwd, rules):
    cwd = cwd.resolve(strict=True)
    for root in (cwd, *cwd.parents):
        if str(root) in rules:
            spaces = rules[str(root)]
            if isinstance(spaces, dict):
                return None
            if not isinstance(spaces, list) or not spaces or not all(isinstance(s, str) for s in spaces):
                raise ValueError('Invalid space mapping')
            return spaces
        if any((root / marker).exists() for marker in ('.git', '.omp/studio.json', '.omp/knowledge.json')):
            break
    return None


def scope():
    return resolve(Path.cwd(), json.loads(RULES.read_text(encoding="utf-8")) if RULES.exists() else {})


def safe_record(fields):
    for value in fields.values():
        if re.search(r'(?i)bearer\s+\S+|-----BEGIN [\w ]*PRIVATE KEY-----|(?:api[_-]?key|token|password|secret)\s*["\x27]?\s*[:=]|\bsk-[\w-]{16,}', value):
            raise ValueError('Possible credential; omit sensitive material')


def remember(store, space, values, replaces, revision):
    from graph import FIELDS, clean, unpack

    fields = {k: clean(k, values[k]).strip() for k in FIELDS}
    safe_record(fields)
    if (replaces is None) != (revision is None):
        raise ValueError('Provide both replaces and revision')
    exclusive = fields['relation'] in ('Decision', 'Preference')
    # The server has one writer. Keep classification and revision CAS together.
    with store.locks[space]:
        rows = store.graph(space).ro_query('''
            MATCH (a:Entity {name:$subject})<-[:SUBJECT]-(v:Version)<-[:HAS]-(c:Claim)
            WHERE c.rev=v.rev AND v.relation=$relation
            RETURN c.id,v.rev,v.deleted,v.at,v.body LIMIT 101''', fields).result_set
        if len(rows) > 100:
            raise ValueError('Too many related facts; narrow the subject')
        claims = [unpack(space, row) for row in rows]
        same = [c for c in claims if exclusive or c['target'] == fields['target']]
        active = [c for c in same if not c['deleted']]
        if len(active) > 1:
            return dict(status='ambiguous', ids=[c['id'] for c in active], instruction='Read and reconcile existing claims first')
        if active:
            old = active[0]
            ref = dict(id=old['id'], revision=old['revision'])
            if replaces is not None and (replaces != old['id'] or revision != old['revision']):
                raise Conflict('Revision conflict; read current record first')
            if old['target'] == fields['target'] and old['fact'].split() == fields['fact'].split():
                return dict(status='duplicate', **ref)
            if replaces is None:
                return dict(status='conflict', **ref, instruction='Read full claim. Only with confirmed supersession pass replaces=id and revision.')
            result = store.change(space, replaces, revision, fields)
            status = 'replaced'
        elif same:
            return dict(status='deleted', ids=[c['id'] for c in same], instruction='Inspect history; explicit restore required')
        elif replaces is not None:
            raise NotFound('No matching current claim to replace')
        else:
            result = store.write(space, fields)
            if result['deleted'] or any(result[k] != v for k, v in fields.items()):
                return dict(status='deleted' if result['deleted'] else 'conflict', id=result['id'], revision=result['revision'])
            status = 'created'
        return dict(status=status, space=space, id=result['id'], revision=result['revision'], changed=result)


def _bulk(entries, kind):
    if not 1 <= len(entries) <= BULK:
        raise ValueError(f'Send 1..{BULK} {kind} per request')


def _failure(index, exc):
    body = describe(exc)
    if body is None:
        raise exc
    return dict(index=index, status='error', code=body['code'], message=body['message'])


def remember_many(store, space, items):
    """WO-10: register each item through `remember` in order; one item's failure never stops the
    rest. Earlier items count as existing records for later ones. No replacement in bulk."""
    _bulk(items, 'items')
    store.graph(space)  # unknown space is a request error, not an item error
    results, changed = [], []
    for index, values in enumerate(items):
        try:
            out = remember(store, space, values, None, None)
        except ValueError as exc:
            results.append(_failure(index, exc))
            continue
        if 'changed' in out:
            changed.append(out.pop('changed'))
        out.pop('space', None)
        results.append(dict(index=index, **out))
    return dict(space=space, results=results, counts=dict(Counter(r['status'] for r in results)),
                changed=changed)


def link_many(store, space, cid, links):
    """WO-10: create directed links from `cid` one by one; existing links are reported, not
    duplicated, and one link's failure never stops the rest."""
    _bulk(links, 'links')
    results = []
    for index, link in enumerate(links):
        relation, target = link['relation'], link['target_id']
        try:
            out = store.link(space, cid, relation, target)
        except ValueError as exc:
            results.append(dict(_failure(index, exc), relation=relation, target_id=target))
            continue
        results.append(dict(index=index, status='linked' if out['created'] else 'exists',
                            relation=relation, target_id=target))
    counts = dict(Counter(r['status'] for r in results))
    return dict(space=space, id=cid, results=results, counts=counts, linked=counts.get('linked', 0))

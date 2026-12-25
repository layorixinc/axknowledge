import base64
import json
import re
from datetime import datetime, timezone
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from redis.asyncio import Redis
from redis.exceptions import WatchError

ROOT = 'studio:storage:v1:'
INDEX = ROOT + 'paths'
MAX_BYTES = 1024 * 1024
Kind = Literal['text', 'json', 'binary']


def validate(path: str, directory=False):
    parts = path.split('/')
    if len(path.encode()) > 512 or any(not re.fullmatch(r'[\w.-]+', p) or p in ('.', '..') for p in parts):
        raise ValueError('Invalid path segment')
    if parts[0] == 'global':
        start = 1
    elif parts[0] == 'projects' and len(parts) >= 2:
        start = 2
    else:
        raise ValueError('Use global/ or projects/<project>/')
    if not directory and len(parts) < start + 2:
        raise ValueError('Supply category and object name')
    return parts[start:start+1] == ['secret']


def encode(value: Any, kind: Kind):
    if kind == 'json':
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    elif not isinstance(value, str):
        raise ValueError('Expected string')
    elif kind == 'binary':
        try:
            raw = base64.b64decode(value, validate=True)
        except ValueError:
            raise ValueError('Invalid base64') from None
    else:
        raw = value.encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('Maximum object size is 1 MiB')
    return raw


def register(db: Redis):
    server = MCPServer('gamestudio-storage')

    async def read(path, include_data=False):
        validate(path)
        fields = ['meta', 'data'] if include_data else ['meta']
        row = await db.hmget(ROOT + path, fields)
        if row[0] is None:
            raise ValueError('Object not found')
        meta = json.loads(row[0])
        if include_data:
            raw = row[1]
            if meta['kind'] == 'json':
                meta['value'] = json.loads(raw)
            elif meta['kind'] == 'binary':
                meta['value'] = base64.b64encode(raw).decode()
            else:
                meta['value'] = raw.decode()
        return meta

    async def write(path, overwrite, *, source=None, move=False, raw=None, kind=None):
        secret = validate(path)
        if source is not None:
            if source == path or validate(source) != secret:
                raise ValueError('Identical paths or crossing secret boundary')
        target = ROOT + path
        async with db.pipeline() as tx:
            await tx.watch(target, *([ROOT + source] if source else []))
            previous = await tx.hget(target, 'meta')
            if previous and not overwrite:
                raise ValueError('Destination exists; specify overwrite=true')
            if source:
                original, raw = await tx.hmget(ROOT + source, ['meta', 'data'])
                if original is None:
                    raise ValueError('Source not found')
                kind = json.loads(original)['kind']
            now = datetime.now(timezone.utc).isoformat()
            meta = dict(path=path, kind=kind, size=len(raw), updated_at=now,
                        created_at=json.loads(previous)['created_at'] if previous else now)
            tx.multi()
            tx.hset(target, mapping={'meta': json.dumps(meta), 'data': raw})
            tx.zadd(INDEX, {path: 0})
            if move:
                tx.delete(ROOT + source)
                tx.zrem(INDEX, source)
            try:
                await tx.execute()
            except WatchError:
                raise ValueError('Concurrent modification; inspect before retrying') from None
            return meta

    @server.tool()
    async def storage_put(path: str, value: Any, kind: Kind = 'text', overwrite: bool = False) -> dict:
        '''Store up to 1 MiB at global/<category>/<name> or projects/<id>/<category>/<name>. Binary uses base64. Plaintext including secret/; use only on trusted networks.'''
        return await write(path, overwrite, raw=encode(value, kind), kind=kind)

    @server.tool()
    async def storage_get(path: str, reveal_secret: bool = False) -> dict:
        '''Read metadata and value. Binary returns base64. Explicit reveal_secret required for secret/; output is plaintext.'''
        if validate(path) and not reveal_secret:
            raise ValueError('Secret requires explicit reveal_secret=true')
        return await read(path, True)

    @server.tool()
    async def storage_info(path: str) -> dict:
        '''Return path, kind, byte size and UTC timestamps, never the value.'''
        return await read(path)

    @server.tool()
    async def storage_exists(path: str) -> dict:
        '''Check one exact object path.'''
        validate(path)
        return {'exists': bool(await db.exists(ROOT + path))}

    @server.tool()
    async def storage_list(prefix: str = '', after: str = '', limit: int = 100) -> dict:
        '''List paths recursively under a directory, without values. Pass next as after for another page.'''
        if not 1 <= limit <= 200:
            raise ValueError('Limit must be 1–200')
        if prefix:
            directory = prefix.removesuffix('/')
            if directory != 'projects':
                validate(directory, directory=True)
            prefix = directory + '/'
        if after:
            validate(after)
            if not after.startswith(prefix):
                raise ValueError('Cursor outside directory')
        lower = '(' + after if after else '[' + prefix
        rows = await db.zrangebylex(INDEX, lower, b'[' + prefix.encode() + b'\xff', start=0, num=limit + 1)
        paths = [p.decode() for p in rows[:limit]]
        return {'paths': paths, 'next': paths[-1] if len(rows) > limit else None}

    @server.tool()
    async def storage_delete(path: str) -> dict:
        '''Delete one object by exact path. No recursive deletion.'''
        validate(path)
        async with db.pipeline() as tx:
            tx.delete(ROOT + path)
            tx.zrem(INDEX, path)
            return {'deleted': bool((await tx.execute())[0])}

    @server.tool()
    async def storage_copy(source: str, destination: str, overwrite: bool = False) -> dict:
        '''Copy one object atomically within the same secrecy class.'''
        return await write(destination, overwrite, source=source)

    @server.tool()
    async def storage_move(source: str, destination: str, overwrite: bool = False) -> dict:
        '''Move one object atomically within the same secrecy class.'''
        return await write(destination, overwrite, source=source, move=True)

    return server

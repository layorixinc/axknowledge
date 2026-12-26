"""Storage service (WO-20): small files, texts, JSON and credentials stored by path in Redis.

`Storage` holds the logic over an injected Redis client; `register` adds the eight `storage_*`
tools to an existing MCP server through its tool decorator. The key layout is the one the 8741
service has always used, so both read and write the same objects.
"""

import base64
import json
import re
from datetime import datetime, timezone
from typing import Any, Literal

from redis.asyncio import Redis
from redis.exceptions import WatchError

from errors import AuthRequired, Forbidden

ROOT = 'studio:storage:v1:'
INDEX = ROOT + 'paths'
MAX_BYTES = 1024 * 1024
Kind = Literal['text', 'json', 'binary']


def validate(path: str, directory=False):
    """Check a path; returns True for a secret path (global/secret/... or projects/<id>/secret/...)."""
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


def secret_path(path):
    """Whether an object path is secret, without validating it (listings hold valid paths only)."""
    parts = path.split('/')
    start = 1 if parts[0] == 'global' else 2
    return parts[start:start+1] == ['secret']


def authorize(grade, *paths, directory=False):
    """WO-21: anonymous callers get no storage access at all; the general grade every path but
    secret ones; the admin grade everything. Paths are checked after authentication."""
    if grade is None:
        raise AuthRequired('Storage requires a storage token in the Authorization header')
    for path in paths:
        if validate(path, directory) and grade != 'admin':
            raise Forbidden('Secret paths require the administrator storage token')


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


class Storage:
    def __init__(self, db: Redis):
        self.db = db

    async def _read(self, path, include_data=False):
        validate(path)
        fields = ['meta', 'data'] if include_data else ['meta']
        row = await self.db.hmget(ROOT + path, fields)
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

    async def _write(self, path, overwrite, *, source=None, move=False, raw=None, kind=None):
        secret = validate(path)
        if source is not None:
            if source == path or validate(source) != secret:
                raise ValueError('Identical paths or crossing secret boundary')
        target = ROOT + path
        async with self.db.pipeline() as tx:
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

    async def put(self, path, value, kind='text', overwrite=False):
        return await self._write(path, overwrite, raw=encode(value, kind), kind=kind)

    async def get(self, path, reveal_secret=False):
        if validate(path) and not reveal_secret:
            raise ValueError('Secret requires explicit reveal_secret=true')
        return await self._read(path, True)

    async def secret(self, path):
        """Server-internal read of one secret value (e.g. the external search key)."""
        if not validate(path):
            raise ValueError('Not a secret path')
        return (await self._read(path, True))['value']

    async def info(self, path):
        return await self._read(path)

    async def exists(self, path):
        validate(path)
        return {'exists': bool(await self.db.exists(ROOT + path))}

    async def list(self, prefix='', after='', limit=100, include_secret=True):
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
        rows = await self.db.zrangebylex(INDEX, lower, b'[' + prefix.encode() + b'\xff', start=0, num=limit + 1)
        scanned = [p.decode() for p in rows[:limit]]
        # A page may hold fewer visible paths than `limit`; `next` continues after the last scanned one.
        paths = scanned if include_secret else [p for p in scanned if not secret_path(p)]
        return {'paths': paths, 'next': scanned[-1] if len(rows) > limit else None}

    async def delete(self, path):
        validate(path)
        async with self.db.pipeline() as tx:
            tx.delete(ROOT + path)
            tx.zrem(INDEX, path)
            return {'deleted': bool((await tx.execute())[0])}

    async def copy(self, source, destination, overwrite=False):
        return await self._write(destination, overwrite, source=source)

    async def move(self, source, destination, overwrite=False):
        return await self._write(destination, overwrite, source=source, move=True)


def register(tool, storage: Storage, grade=lambda: 'admin'):
    """Add the eight storage tools through `tool` (a decorator of the hosting MCP server).
    `grade()` returns the caller's grade for this request: None, 'general' or 'admin'."""

    @tool
    async def storage_put(path: str, value: Any, kind: Kind = 'text', overwrite: bool = False) -> dict[str, Any]:
        '''Store up to 1 MiB at global/<category>/<name> or projects/<id>/<category>/<name>. Binary uses base64. Requires a storage token; secret/ paths need the administrator token. Plaintext on the LAN; use only on trusted networks.'''
        authorize(grade(), path)
        return await storage.put(path, value, kind, overwrite)

    @tool
    async def storage_get(path: str, reveal_secret: bool = False) -> dict[str, Any]:
        '''Read metadata and value. Binary returns base64. Requires a storage token; secret/ paths need the administrator token and explicit reveal_secret=true; output is plaintext.'''
        authorize(grade(), path)
        return await storage.get(path, reveal_secret)

    @tool
    async def storage_info(path: str) -> dict[str, Any]:
        '''Return path, kind, byte size and UTC timestamps, never the value. Requires a storage token.'''
        authorize(grade(), path)
        return await storage.info(path)

    @tool
    async def storage_exists(path: str) -> dict[str, Any]:
        '''Check one exact object path. Requires a storage token.'''
        authorize(grade(), path)
        return await storage.exists(path)

    @tool
    async def storage_list(prefix: str = '', after: str = '', limit: int = 100) -> dict[str, Any]:
        '''List paths recursively under a directory, without values. Pass next as after for another page. Requires a storage token; without the administrator token secret paths are omitted.'''
        g = grade()
        prefix_dir = prefix.removesuffix('/')
        authorize(g, *([prefix_dir] if prefix_dir and prefix_dir != 'projects' else []), directory=True)
        return await storage.list(prefix, after, limit, include_secret=g == 'admin')

    @tool
    async def storage_delete(path: str) -> dict[str, Any]:
        '''Delete one object by exact path. No recursive deletion. Requires a storage token.'''
        authorize(grade(), path)
        return await storage.delete(path)

    @tool
    async def storage_copy(source: str, destination: str, overwrite: bool = False) -> dict[str, Any]:
        '''Copy one object atomically within the same secrecy class. Requires a storage token.'''
        authorize(grade(), source, destination)
        return await storage.copy(source, destination, overwrite)

    @tool
    async def storage_move(source: str, destination: str, overwrite: bool = False) -> dict[str, Any]:
        '''Move one object atomically within the same secrecy class. Requires a storage token.'''
        authorize(grade(), source, destination)
        return await storage.move(source, destination, overwrite)

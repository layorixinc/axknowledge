"""Trusted local routes, portable project identity, and durable pending registrations."""
import asyncio
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

from workflow import RULES, resolve

PROFILES = {
    'gamestudio': ['gamestudio', 'development', 'common'],
    'development': ['development', 'common'],
    'personal': ['common'],
    'infrastructure': ['common'],
    'isolated': [],
}
COMMANDS = ('init', 'attach', 'detach', 'projects', 'doctor', 'sync')


def options(sub):
    p = sub.add_parser('init', help='register current directory and provision its knowledge space')
    p.add_argument('--profile', choices=PROFILES, default='development')
    p.add_argument('--id', help='stable lowercase project slug (default: directory name)')
    sub.add_parser('attach', help='connect existing .omp/knowledge.json without creating a space')
    sub.add_parser('detach', help='remove local mapping only')
    sub.add_parser('projects', help='list local routes and pending registrations')
    sub.add_parser('doctor', help='check current mapping and server access')
    p = sub.add_parser('sync', help='retry pending registrations')
    p.add_argument('--current', action='store_true', help='only retry current project')


def descriptor(slug, profile):
    if not isinstance(slug, str) or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', slug):
        raise ValueError('Use --id with a lowercase project slug (1..64 characters)')
    if not isinstance(profile, str) or profile not in PROFILES:
        raise ValueError('Unknown project profile')
    primary = profile if profile in ('personal', 'infrastructure') else 'project:' + slug
    return dict(version=1, projectId=slug, profile=profile, space=primary,
                searchSpaces=[primary, *PROFILES[profile]], writeSpace=primary)


def read_descriptor(root):
    path = root / '.omp/knowledge.json'
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Refusing symlinked project metadata')
    d = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(d, dict) or d != descriptor(d.get('projectId'), d.get('profile')):
        raise ValueError('Project metadata does not match its profile')
    return d


def register(root, rules, spec, action):
    primary = spec['space']
    existing = rules.get(str(root))
    if isinstance(existing, list) and existing != spec['searchSpaces']:
        raise ValueError('Different local mapping; review before detaching')
    pending = dict(action=action, spec=spec)
    if isinstance(existing, dict) and existing != pending:
        raise ValueError('Different pending registration; detach first')
    if action == 'init' and primary.startswith('project:'):
        for path, route in rules.items():
            other = route[0] if isinstance(route, list) else route['spec']['space']
            if path != str(root) and other == primary:
                raise ValueError('Project ID already registered; use a unique --id or attach an existing project')
    path = root / '.omp/knowledge.json'
    if path.parent.is_symlink():
        raise ValueError('Refusing symlinked .omp')
    if action == 'init' and not path.exists():
        path.parent.mkdir(exist_ok=True)
        with path.open('x', encoding='utf-8') as f:
            json.dump(spec, f, indent=2)
            f.write('\n')
    elif read_descriptor(root) != spec:
        raise ValueError('Existing project metadata differs; refusing to overwrite')
    if existing is None:
        rules[str(root)] = pending


def detach(root, rules):
    rules.pop(str(root), None)


@contextmanager
def exclusive(lock):
    """Hold an exclusive lock on an open file: flock on Linux/macOS, a 1-byte region lock on Windows."""
    if os.name == 'nt':
        import msvcrt
        import time
        lock.seek(0)
        while True:
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(0.05)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def registry():
    RULES.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with RULES.with_suffix('.lock').open('a+') as lock, exclusive(lock):
        data = json.loads(RULES.read_text(encoding='utf-8')) if RULES.exists() else {}
        yield data
        with tempfile.NamedTemporaryFile('w', dir=RULES.parent, delete=False, encoding='utf-8') as tmp:
            json.dump(data, tmp, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, RULES)


def versions(info, cli, skill):
    """WO-17: compare this PC's CLI and installed skill with the server build."""
    from version import file_digest
    if info is None:
        return dict(server=None, advice=['Server has no server_info tool: it predates WO-17; update the server.'])
    from axk import VERSION
    cli_current = file_digest(cli) == info['cli']
    skill_current = file_digest(skill) == info['skill'] if skill.exists() and info.get('skill') else None
    advice = []
    if not cli_current:
        advice.append('This axk CLI differs from the server copy: update axk.py on this PC.')
    if skill_current is False:
        advice.append('The installed knowledge skill differs from the server copy: update the skill.')
    advice.append(f"MCP sessions should list {info['tools']['count']} tools (schema {info['tools']['schema']}); "
                  'reconnect the ax MCP server if yours differ.')
    # WO-24: the server announces the current client release and the oldest one it still supports.
    release, update = info.get('release'), None
    if release:
        def key(v):
            return tuple(int(x) for x in v.split('.'))
        if key(VERSION) < key(release['min_version']):
            update = 'required'
        elif key(VERSION) < key(release['version']):
            update = 'available'
        if update:
            advice.append(f"axk {VERSION} is older than the release {release['version']} ({update}): "
                          f"python3 install.py install --tag {release['tag']} (see /mcp.md)")
    return dict(server=info, client=VERSION, update=update, cli_current=cli_current,
                skill_current=skill_current, advice=advice)


def header_kind(entry, token):
    """WO-30: how the OMP 'ax' entry passes the storage token, named without showing any value."""
    import axk

    auth = ((entry or {}).get('headers') or {}).get('Authorization')
    if not isinstance(auth, str):
        return 'none'
    if auth == 'AX_STORAGE_AUTHORIZATION':
        return 'environment'
    try:
        return 'command' if auth == axk.token_header(str(token)) else 'other'
    except axk.CliError:
        return 'other'


def omp_entry():
    try:
        return json.loads((Path.home() / '.omp/agent/mcp.json').read_text(encoding='utf-8'))['mcpServers'].get('ax')
    except (OSError, ValueError, KeyError, AttributeError):
        return None


def storage_check(url, axk):
    """WO-25: whether this PC has a usable storage token, checked with a value-free request."""
    path = axk.token_file()
    header = header_kind(omp_entry(), path)
    if not path.exists():
        return dict(token_file=str(path), configured=False, mcp_header=header)
    try:
        token = axk.load_storage_token(path)
        asyncio.run(axk.run_session(url, lambda c: axk.call(c, 'storage_exists', {'path': 'global/axk-doctor/probe'}),
                                    token))
        return dict(token_file=str(path), configured=True, access='ok', mcp_header=header)
    except axk.CliError as exc:
        return dict(token_file=str(path), configured=True, access=exc.extra.get('code') or str(exc), mcp_header=header)


def run(ns, url, axk):
    root = Path.cwd().resolve()
    cmd = ns.command
    if cmd == 'detach':
        with registry() as rules:
            detach(root, rules)
        return dict(status='detached', path=str(root))
    if cmd in ('init', 'attach'):
        spec = (descriptor(ns.id or root.name.lower(), ns.profile)
                if cmd == 'init' else read_descriptor(root))
        with registry() as rules:
            register(root, rules, spec, cmd)
    rules = json.loads(RULES.read_text(encoding='utf-8')) if RULES.exists() else {}
    if cmd == 'projects':
        return rules
    if cmd == 'doctor':
        spaces = resolve(root, rules)
        if spaces:
            owner = next(p for p in (root, *root.parents) if str(p) in rules)
            if (owner / '.omp/knowledge.json').exists() and read_descriptor(owner)['searchSpaces'] != spaces:
                raise ValueError('Local mapping differs from project metadata')
        async def check(client):
            tools = await axk.list_all_tools(client)
            available = (await axk.call(client, 'space_list', {}, tools))['result']
            names = {t.name for t in tools}
            info = await axk.call(client, 'server_info', {}, tools) if 'server_info' in names else None
            return available, info
        available, info = asyncio.run(axk.run_session(url, check))
        report = versions(info, Path(axk.__file__), Path.home() / '.omp/agent/skills/axknowledge/SKILL.md')
        report['storage'] = dict(storage_check(url, axk), server=(info or {}).get('storage'))
        if report['storage']['mcp_header'] == 'environment':
            report['advice'].append('The MCP setting still reads the storage token from AX_STORAGE_AUTHORIZATION: '
                                    'run axk self-update (or axk install) to read the token file instead.')
        if not spaces:
            # WO-25: a fresh PC still gets the server, version and storage report.
            report['advice'].insert(0, 'No project mapping here: run axk init or axk attach in a project folder.')
            return dict(status='unmapped', primary=None, **report)
        if spaces[0] not in available:
            raise ValueError('Primary space unavailable or access denied')
        return dict(status='connected', primary=spaces[0], unavailable=[s for s in spaces if s not in available],
                    **report)
    pending = {p: v for p, v in rules.items() if isinstance(v, dict)}
    if cmd != 'sync' or ns.current:
        pending = {p: v for p, v in pending.items() if Path(p) in (root, *root.parents)}
        if cmd != 'sync':
            pending = {p: v for p, v in pending.items() if p == str(root)}
    if not pending:
        return dict(status='registered', space=spec['space']) if cmd != 'sync' else dict(synced=[])

    async def provision(client):
        tools = await axk.list_all_tools(client)
        available = set((await axk.call(client, 'space_list', {}, tools))['result'])
        synced, failed = [], {}
        for path, entry in pending.items():
            try:
                folder = Path(path)
                if folder.resolve() != folder or read_descriptor(folder) != entry['spec']:
                    raise ValueError('Project metadata changed')
                space = entry['spec']['space']
                if space not in available:
                    if entry['action'] != 'init':
                        raise ValueError('Space missing or inaccessible; attach never creates it')
                    await axk.call(client, 'space_create', {'space': space}, tools)
                    available.add(space)
                with registry() as current:
                    if current.get(path) != entry:
                        raise ValueError('Local registration changed')
                    current[path] = entry['spec']['searchSpaces']
                synced.append(space)
            except (OSError, ValueError, axk.CliError) as exc:
                failed[path] = str(exc)
        if failed:
            raise axk.CliError('Registration pending; retry axk sync', axk.EXIT_TOOL, failed=failed, synced=synced)
        return dict(status='registered', synced=synced)

    return asyncio.run(axk.run_session(url, provision))

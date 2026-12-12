#!/usr/bin/env python3
"""Fails when the two halves of the tree disagree about the provider table.

The Keys page embeds providers.compile.json; the engine serves continuum_mcp/data/providers.json
over /v1/providers. One source writes both, so this compares what each half actually carries, by
id, and names the difference rather than counting rows.

    python3 shell/tools/preflight_providers.py [--source PATH] [--engine PATH]
"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SHELL_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(SHELL_DIR)
DEFAULT_SOURCE = os.path.join(SHELL_DIR, 'providers.compile.json')
DEFAULT_ENGINE = os.path.join(ROOT, 'engine', 'continuum_mcp', 'data', 'providers.json')


def source_rows(path):
    d = json.load(open(path, encoding='utf-8'))
    arr = d['providers'] if isinstance(d, dict) and 'providers' in d else d
    return arr


def rows(path):
    d = json.load(open(path, encoding='utf-8'))
    if isinstance(d, dict) and isinstance(d.get('providers'), list) and 'id' not in d['providers'][0]:
        return d['providers']
    if isinstance(d, dict) and isinstance(d.get('providers'), list):
        return d['providers']
    if isinstance(d, list):
        return d
    out = []
    for v in d.values():
        if isinstance(v, list) and v and isinstance(v[0], dict) and 'id' in v[0]:
            out.extend(v)
    return out


def slug(n):
    return re.sub(r'[^a-z0-9]+', '-', n.lower()).strip('-') or 'provider'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', default=DEFAULT_SOURCE)
    parser.add_argument('--engine', default=DEFAULT_ENGINE)
    args = parser.parse_args(argv)

    src = source_rows(args.source)
    e = rows(args.engine)
    sid = set()
    for r in src:
        name = (r.get('provider') or '').strip()
        if name:
            sid.add(slug(name))
    print(f'source {args.source}: {len(src)} rows ({len(sid)} ids)')
    eid = {r['id'] for r in e}
    print(f'engine {args.engine}: {len(e)} rows ({len(eid)} ids)')
    only_shell = sorted(sid - eid)
    only_engine = sorted(eid - sid)
    if only_shell:
        print(f'FAIL: {len(only_shell)} providers exist only in the shell: {only_shell[:10]}')
    if only_engine:
        print(f'FAIL: {len(only_engine)} providers exist only in the engine: {only_engine[:10]}')
    if not only_shell and not only_engine:
        print(f'GREEN: both halves carry the same {len(sid)} provider ids')
        return 0
    return 1


if __name__ == '__main__':
    sys.exit(main())

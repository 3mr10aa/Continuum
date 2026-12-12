#!/usr/bin/env python3
"""Fails when the two halves of the tree disagree about the provider table."""
import os
import json, sys

SHELL = 'providers.compile.json'
ENGINE = os.environ.get('CONTINUUM_PROVIDERS', 'continuum_mcp/data/providers.json')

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

src = source_rows(SHELL)
e = rows(ENGINE)
import re
def slug(n):
    return re.sub(r'[^a-z0-9]+', '-', n.lower()).strip('-') or 'provider'
sid = set()
for r in src:
    name = (r.get('provider') or '').strip()
    if name:
        sid.add(slug(name))
print(f'source {SHELL}: {len(src)} rows ({len(sid)} ids)')
eid = {r['id'] for r in e}
print(f'engine {ENGINE}: {len(e)} rows')
only_shell = sorted(sid - eid)
only_engine = sorted(eid - sid)
if only_shell:
    print(f'FAIL: {len(only_shell)} providers exist only in the shell: {only_shell[:10]}')
if only_engine:
    print(f'FAIL: {len(only_engine)} providers exist only in the engine: {only_engine[:10]}')
# A field named homepage must hold a URL or nothing. A word in it is a field that
# means nothing while everything looks green.
def bad_urls(rows, fields):
    bad = []
    for r in rows:
        for f in fields:
            v = r.get(f)
            if isinstance(v, str) and v.strip() and not (v.startswith('http://') or v.startswith('https://')):
                bad.append((r.get('id') or r.get('provider'), f, v))
    return bad

problems = bad_urls(e, ('homepage', 'docs', 'key_url', 'api_base'))
if problems:
    print(f'FAIL: {len(problems)} fields that should be URLs hold something else: {problems[:5]}')
    sys.exit(1)
print(f'GREEN: every URL field on the engine side is an http(s) URL or empty ({len(e)} rows)')

if not only_shell and not only_engine:
    print(f'GREEN: both halves carry the same {len(sid)} provider ids')
    sys.exit(0)
sys.exit(1)

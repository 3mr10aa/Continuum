#!/usr/bin/env python3
"""Two questions about the provider table, two answers, two exit codes.

The table that reaches a person is the engine's: the window asks the engine for the list.
The compile-time copy the older crate carries is retired and is built into nothing, so its
drift is reported as WARN with that reason - not as a FAIL line inside a green log, which
teaches everyone who reads the log to skip the word.

Exit 0: the engine's table is well formed and matches the retired copy.
Exit 2: the engine's table is well formed and the retired copy differs (WARN).
Exit 1: the engine's table is not well formed: a field that should be a URL holds something
        else, or an api_base_template has no variable to fill in.
"""
import json
import os
import re
import sys

SHELL = 'providers.compile.json'
ENGINE = os.environ.get('CONTINUUM_PROVIDERS', 'continuum_mcp/data/providers.json')
URL_FIELDS = ('homepage', 'docs', 'key_url')
TEMPLATE_VAR = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}')


def source_rows(path):
    d = json.load(open(path, encoding='utf-8'))
    arr = d['providers'] if isinstance(d, dict) and 'providers' in d else d
    return arr


def rows(path):
    d = json.load(open(path, encoding='utf-8'))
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


# A field named homepage, docs or key_url must hold a URL or nothing. A word in it is a field
# that means nothing while everything looks green.
def bad_urls(rs, fields):
    bad = []
    for r in rs:
        for f in fields:
            v = r.get(f)
            if isinstance(v, str) and v.strip() and not (v.startswith('http://') or v.startswith('https://')):
                bad.append((r.get('id') or r.get('provider'), f, v))
    return bad


# api_base is a URL or a template, never a word and never a template with nothing in it.
# A template is how four providers name the host that carries the person's own account (Neon's
# gateway, Databricks' workspace, Snowflake's account, Infomaniak's product id). The engine
# fills it from the environment when it loads the table, so the field a caller reads is always
# a URL or empty; the row names it api_base_template, so the file does not look like it holds
# a URL it cannot hold.
def bad_bases(rs):
    bad = []
    for r in rs:
        pid = r.get('id') or r.get('provider')
        base = r.get('api_base')
        template = r.get('api_base_template')
        if isinstance(base, str) and base.strip() and not (base.startswith('http://') or base.startswith('https://')):
            bad.append((pid, 'api_base', base))
        if template is None:
            continue
        if isinstance(base, str) and base.strip():
            bad.append((pid, 'api_base', 'a literal and a template in one row: the template is dead'))
            continue
        if not isinstance(template, str) or not TEMPLATE_VAR.search(template):
            bad.append((pid, 'api_base_template', str(template)))
            continue
        # A template either names the scheme and host itself, or takes the whole base from
        # one variable - Neon's gateway is entirely the person's own host, so there is no
        # literal part to check. Anything else is a field that will not fill.
        if not (template.startswith('http://') or template.startswith('https://') or template.startswith('${')):
            bad.append((pid, 'api_base_template', template))
    return bad


src = source_rows(SHELL)
e = rows(ENGINE)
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

problems = bad_urls(e, URL_FIELDS) + bad_bases(e)
if problems:
    print(f'FAIL: {len(problems)} fields that should be URLs hold something else: {problems[:5]}')
    sys.exit(1)
print(f'GREEN: every URL field on the engine side is an http(s) URL, a fillable template, or empty ({len(e)} rows)')

if only_shell or only_engine:
    print(f'WARN: {len(only_shell)} providers are only in the retired compile-time copy and {len(only_engine)} only in the engine - the app reads only the engine\'s table, so this is drift, not a broken build')
    print(f'WARN: only in the copy: {only_shell[:10]}')
    print(f'WARN: only in the engine: {only_engine[:10]}')
    sys.exit(2)

print(f'GREEN: both halves carry the same {len(sid)} provider ids')
sys.exit(0)

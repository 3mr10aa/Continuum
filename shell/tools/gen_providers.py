#!/usr/bin/env python3
"""One source, two halves.

Reads providers.compile.json (the single source of truth for the provider table)
and writes both halves of the tree from it, in each half's own shape:

  shell:  provider_data.json            (pack/file/built/counts/levels + rows)
  engine: continuum_mcp/data/providers.json  (bucketed builder pack)

Neither file is hand-edited. Run: python3 tools/gen_providers.py --engine PATH
"""
import argparse, json, os, re, sys, datetime

HERE = os.path.dirname(os.path.abspath(__file__))

def slug(name):
    s = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    return s or 'provider'

def load_source(path):
    d = json.load(open(path, encoding='utf-8'))
    rows = d['providers'] if isinstance(d, dict) and 'providers' in d else d
    out, seen = [], {}
    for r in rows:
        name = (r.get('provider') or '').strip()
        if not name:
            continue
        pid = slug(name)
        if pid in seen:
            seen[pid] += 1
            pid = f'{pid}-{seen[pid]}'
        else:
            seen[pid] = 0
        out.append((pid, name, r))
    return out

def shell_row(pid, name, r):
    """The shell's own shape. Rich fields keep the shapes the Rust side parses."""
    verified = r.get('verification') == 'verified'
    failed = r.get('verification') == 'failed'
    page = r.get('final_url') or r.get('key_page_url') or ''
    if verified:
        link_state = 'verified_key_link'
    elif page and not failed:
        link_state = 'key_route_one_step_short'
    elif r.get('landing'):
        link_state = 'homepage_only'
    else:
        link_state = 'no_link'
    key_link = None
    if page:
        key_link = {
            'url': r.get('key_page_url') or page,
            'final_url': r.get('final_url') or page,
            'http_status': r.get('http_status'),
            'doc_confirmed': verified,
            'domain_note': r.get('base_url_note') or None,
            'page_title': r.get('page_title') or None,
        }
    return {
        'id': pid,
        'display_name': name,
        'category': r.get('category', ''),
        'provider_site_url': r.get('landing') or '',
        'link_state': link_state,
        'link_state_label': r.get('verification') or '',
        'has_verified_key_page': verified,
        'usable_today': bool((r.get('base_url') or '').strip()) and r.get('protocol') != 'other',
        'not_usable_reason': '' if (r.get('base_url') or '').strip() else 'no base URL recorded',
        'key_link': key_link,
        'key_docs': {'url': r.get('key_page_url') or '', 'page_title': r.get('page_title') or None}
            if r.get('key_page_url') else None,
        'route_probe': {'url': r.get('final_url') or '', 'date_checked': r.get('verified_on') or None,
                        'note': r.get('route_cost_note') or None} if r.get('final_url') else None,
        'evidence': {
            'documented': r.get('evidence_kind') in ('fetched', 'project_label'),
            'adapter_support': r.get('protocol') or None,
            'live_tested': verified,
            'live_tested_note': r.get('landing_detail') or None,
        },
        'verification_tier': 1 if verified else 3,
        'protocol': r.get('protocol') or '',
        'engine_mode': r.get('engine_mode') or '',
        'endpoint_template': r.get('endpoint_template') or '',
        'api_base': r.get('base_url') or '',
        'hint': r.get('hint') or '',
        'protocol_note': r.get('protocol_note') or '',
        'base_url_note': r.get('base_url_note') or '',
    }

def engine_row(pid, name, r):
    return {
        'id': pid,
        'display_name': name,
        'category': r.get('category', ''),
        'api_base': r.get('base_url') or '',
        'docs': r.get('key_page_url') or '',
        'homepage': r.get('landing') or '',
        'key_url': r.get('final_url') or r.get('key_page_url') or '',
        'openai_compatible': 'yes' if r.get('protocol') == 'openai_chat' else 'no',
        'verification_tier': 1 if r.get('verification') == 'verified' else 3,
        'key_route_proof': r.get('verification') or '',
        'capability_facts': {
            'protocol': r.get('protocol') or '',
            'engine_mode': r.get('engine_mode') or '',
            'endpoint_template': r.get('endpoint_template') or '',
            'route_cost': r.get('route_cost') or 'unknown',
            'route_cost_note': r.get('route_cost_note') or '',
            'protocol_note': r.get('protocol_note') or '',
            'base_url_note': r.get('base_url_note') or '',
        },
        'sorts': {},
        'runtime_tested': r.get('verification') == 'verified',
        'prior_external_test': r.get('evidence_kind') or '',
    }

def bucket(r):
    if r.get('verification') == 'verified':
        return 'key_route_verified'
    url = (r.get('key_page_url') or '') + ' ' + (r.get('landing') or '')
    if any(w in url.lower() for w in ('login', 'signin', 'sign-in', 'console', 'dashboard', 'account')):
        return 'key_route_gated_login'
    return 'homepage_only_listed'

def main():
    ap = argparse.ArgumentParser()
    # Both defaults resolve from this file, so the same command works in the repository, on a
    # runner and in a working copy. Nothing here depends on one machine's directory layout.
    ap.add_argument('--source', default=os.path.join(HERE, '..', 'providers.compile.json'))
    ap.add_argument('--shell', default='')  # the shell reads providers.compile.json itself
    ap.add_argument('--engine', default=os.path.join(HERE, '..', '..', 'engine', 'continuum_mcp',
                                                     'data', 'providers.json'))
    a = ap.parse_args()
    src = load_source(a.source)
    built = datetime.date.today().isoformat()

    srows = [shell_row(p, n, r) for p, n, r in src]
    shell = {
        'pack': 'continuum-builder-pack',
        'file': 'provider_data.json',
        'built': f'{built} (generated from {a.source})',
        'generated_by': 'tools/gen_providers.py',
        'what_this_is': 'Generated from providers.compile.json. Do not hand-edit.',
        'rule': 'One source, two halves. The shell and the engine read the same table.',
        'counts': {
            'providers': len(srows),
            'usable_today': sum(1 for x in srows if x['usable_today']),
            'with_base_url': sum(1 for x in srows if x['api_base']),
        },
        'levels': ['1 = verified', '2 = gated', '3 = homepage only'],
        'providers': srows,
    }
    if a.shell:
        json.dump(shell, open(a.shell, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    buckets = {'key_route_verified': [], 'key_route_gated_login': [], 'homepage_only_listed': []}
    for p, n, r in src:
        buckets[bucket(r)].append(engine_row(p, n, r))
    engine = {
        'pack': 'continuum-builder-pack',
        'built': f'{built} (generated from {a.source})',
        'what_this_is': 'Generated from providers.compile.json. Do not hand-edit.',
        'criteria': {'source': a.source, 'one_source_two_halves': True},
        'counts': {k: len(v) for k, v in buckets.items()},
        'providers': [x for v in buckets.values() for x in v],
        **buckets,
    }
    engine['counts']['providers'] = len(engine['providers'])
    json.dump(engine, open(a.engine, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'source {a.source}: {len(srows)} rows (the shell embeds this file directly)')
    print(f'engine {a.engine}: {len(engine["providers"])} rows '
          f'({", ".join(f"{k}={len(v)}" for k, v in buckets.items())})')

if __name__ == '__main__':
    main()

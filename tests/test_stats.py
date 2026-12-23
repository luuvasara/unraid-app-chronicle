#!/usr/bin/env python3
"""Tests of the statistics page and the README graph. No network.
usage: python3 -I tests/test_stats.py [stats.py]"""
import html.parser, json, os, re, subprocess, sys, tempfile, time, xml.dom.minidom
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SCRIPT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(ROOT, 'stats.py')
sys.path.insert(0, os.path.dirname(SCRIPT))
FAILS = []
EVIL = '<script>alert(1)</script>"\'&<img src=x onerror=alert(2)>\u202e\ud800'
T = lambda d: int(time.mktime(time.strptime(d + ' UTC', '%Y-%m-%d %Z'))) - time.timezone


def t(cond, msg):
    print(('ok   ' if cond else 'FAIL ') + msg)
    if not cond:
        FAILS.append(msg)


def rec(i, kind='container', **kw):
    c = {'kind': kind, 'name': f'app{i}', 'flags': [], 'support': 'https://e.org', 'repository': f'own/a{i}:latest', 'pushed': T('2025-06-01'), **kw}
    return {**c, 'version': '1', 'version_since': T('2026-01-05')} if kind == 'plugin' else c


def write(folder, name, doc):
    os.makedirs(folder, exist_ok=True)
    open(os.path.join(folder, name), 'w').write(doc if isinstance(doc, str) else json.dumps(doc))


def setup(d):
    """150 containers and a plugin in January 2026; one added in February, one removed in April, no feed in March, no numbers for February."""
    apps = {f'k{i}': rec(i, name=EVIL if i == 1 else f'app{i}') for i in range(150)}
    apps['g1'] = rec('g1', repository='ghcr.io/own/g1:latest', pushed=T('2019-01-01'))
    apps['p'] = rec('p', 'plugin', name=EVIL, version=EVIL, version_since=T('2026-04-02'), min_ver='6.12.4')
    base = {k: v for k, v in apps.items() if k != 'k9'}
    base['x'] = rec('x')
    write(d + '/state', 'catalog.json', {'v': 1, 'updated': T('2026-04-20'), 'apps': apps})
    write(d + '/history', 'baseline.json', {'time': T('2026-01-01'), 'apps': base})
    write(d + '/history', 'removed.json', {'apps': {'x': {**rec('x'), 'removed': True}}})
    write(d + '/history', 'coverage.json', {'days': {f'2026-{m}-{n:02d}': 1 for m in ('01', '02', '04') for n in range(1, 20)}})
    ev = [('2026-02-03', 'added', 'k9', {}), ('2026-04-02', 'changed', 'p', {'changes': {'version': ['1', EVIL]}}), ('2026-04-03', 'removed', 'x', {})]
    ev = [{'date': a, 'time': T(a), 'event': b, 'key': k, 'kind': 'plugin' if k == 'p' else 'container', 'name': EVIL, **m} for a, b, k, m in ev]
    write(d + '/changes', '2026.jsonl', ''.join(json.dumps(e) + '\n' for e in ev))
    write(d + '/metrics', '2026.json', {'months': [['2026-01', T('2026-01-02')], ['2026-04', T('2026-04-01')]], 'apps': {k: [[1, 1, T('2024-01-01')], [1, 1, T('2026-03-01')]] for k in base if k != 'p'}})


def run(d):
    return subprocess.run([sys.executable, '-I', SCRIPT, *(x for n in ('state', 'changes', 'metrics', 'history') for x in ('--' + n, f'{d}/{n}')), '--out', d + '/stats'], capture_output=True, text=True)


def read(d):
    return {f: open(f'{d}/stats/{f}', encoding='utf8').read() for f in ('stats.html', 'apps-light.svg', 'apps-dark.svg')}


def table(page, title):
    """{first cell: [other cells]} of the table under a heading."""
    part = page.split(f'<h2>{title}</h2>')[1].split('</section>')[0]
    return {re.sub('<[^>]+>', '', r[0]): [re.sub('<[^>]+>', '', c) for c in r[1:]] for r in (re.findall(r'<t[hd][^>]*>.*?</t[hd]>', x) for x in re.findall(r'<tr>(.*?)</tr>', part))}


class Tags(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(); self.tags, self.handlers = [], []
    def handle_starttag(self, tag, attrs):
        self.tags.append(tag); self.handlers += [a for a, _ in attrs if a.startswith('on')]


with tempfile.TemporaryDirectory() as d:
    setup(d)
    r = run(d)
    t(r.returncode == 0 and 'warning' not in r.stdout, 'the page is written, no warning ' + (r.stderr[-300:] or ''))
    f = read(d) if r.returncode == 0 else {}
    p = f.get('stats.html', '')
    tags = Tags(); tags.feed(p)
    t(p and tags.tags.count('script') == 1 and 'img' not in tags.tags and not tags.handlers and '&lt;script&gt;alert(1)' in p, 'hostile names and versions are text on the page')
    for n in ('apps-light.svg', 'apps-dark.svg'):
        try:
            x = xml.dom.minidom.parseString(f[n].encode())
            t(not x.getElementsByTagName('script') and 'http' not in f[n].replace('http://www.w3.org/2000/svg', ''), n + ' is well-formed, without a script or another address')
        except Exception as e:
            t(False, f'{n} is well-formed ({type(e).__name__})')
    t(not re.findall(r'(?:src|href)="(?!https://github\.com/luuvasara/unraid-app-chronicle"|data:,")', p) and 'url(' not in p, 'the page loads nothing from elsewhere')
    c = table(p, 'Containers listed, by month')
    t(c['Jan 2026'] == ['151'] and c['Feb 2026'] == ['152'] and c['Apr 2026'] == ['151'], f'containers by month from the changelog ({c})')
    t(c['Mar 2026'] == ['no data'], 'a month without a feed is a gap, not zero and not the month before')
    line = next(x for x in re.findall(r'<path fill="none"[^>]*>|<circle[^>]*r="2"[^>]*>', f['apps-light.svg']))
    t('path' in line and line.count('L') == 1, 'and the line breaks there')
    t(table(p, 'Days without a feed, by month')['Mar 2026'] == ['31'], 'its days count as days without a feed')
    a = table(p, 'Last update of Docker Hub images')
    t(a['180 days to 1 year'] == ['150'] and a['over 3 years'] == ['0'] and 'elsewhere, left out: 1.' in p, f'image ages count Docker Hub images only ({a})')
    o = table(p, 'Docker Hub images last updated over a year before, by month')
    t(o['Jan 2026'][0] == '100.0' and o['Feb 2026'] == ['no data', 'no data'] and o['Apr 2026'][0] == '0.0', f'a month without numbers is a gap ({o})')
    t(table(p, 'Plugins that allow each Unraid branch').get('6.12') == ['1'], 'a minimum of 6.12.4 allows the 6.12 branch')

    write(d + '/metrics', '2026.json', '')
    r = run(d)
    t(r.returncode == 0 and '::warning::' in r.stdout and '2026.json' in r.stdout, 'an empty metrics file: a warning')
    t(r.returncode == 0 and table(read(d)['stats.html'], 'Containers listed, by month') == c, 'and the rest of the page is complete')
    before = read(d)
    write(d + '/changes', '2026.jsonl', '{"date": "2026-0')
    r = run(d)
    t(r.returncode != 0 and read(d) == before and not [x for x in os.listdir(d + '/stats') if x.endswith('.tmp')], 'a damaged changelog fails the step and leaves the last page as it was')
print('all passed' if not FAILS else f'{len(FAILS)} FAILED')
sys.exit(1 if FAILS else 0)

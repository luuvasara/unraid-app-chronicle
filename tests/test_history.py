#!/usr/bin/env python3
"""Tests of what the changelog, the monthly numbers and the backdated compilation record. No network.
usage: python3 -I tests/test_history.py"""
import copy, gzip, importlib.util, json, os, subprocess, sys, tempfile, time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, 'backfill'))
import build as B
import extract, merge
FAILS = []
RAW = 'https://raw.githubusercontent.com/'
T0 = 1700000000
H = 3600


def t(cond, msg):
    print(('ok   ' if cond else 'FAIL ') + msg)
    if not cond:
        FAILS.append(msg)


def plg(name='plug', v='2026.01.01', **kw):
    u = f'{RAW}own/{name}/main/{name}.plg'
    return {'Name': name, 'Plugin': True, 'PluginURL': u, 'Repository': u, 'TemplateURL': u[:-3] + 'xml', 'Repo': "Own's Repository", 'PluginAuthor': 'own',
            'pluginVersion': v, 'MinVer': '6.12', 'CategoryList': ['Tools-System'], 'FirstSeen': T0, **kw}


def app(name='app', **kw):
    return {'Name': name, 'TemplateURL': f'{RAW}own/repo/main/{name}.xml', 'Repo': "Own's Repository", 'Repository': f'own/{name}:latest', 'FirstSeen': T0,
            'Privileged': 'false', 'Network': 'bridge', 'downloads': 10, 'stars': 2, 'LastUpdate': T0, **kw}


def step(cat, apps, now):
    return B.update_catalog(cat, B.feed_apps({'applist': apps}), now)


# --- daily build
cat = {}
step(cat, [plg(), app()], T0)
ev = step(cat, [plg(v='2026.02.02'), app()], T0 + H)
t([e.get('changes') for e in ev] == [{'version': ['2026.01.01', '2026.02.02']}], 'a new plugin version is one change with the old and the new version')
P = next(c for c in cat.values() if c['kind'] == 'plugin')
t(P['version'] == '2026.02.02' and P['version_since'] == T0 + H, 'the catalog knows the version and since when')
t(step(cat, [plg(v='2026.02.02'), app()], T0 + 2 * H) == [], 'nothing changed: no event')
t(step(cat, [plg(v=''), app()], T0 + 3 * H) == [] and P['version'] == '2026.02.02', 'an empty version is a failed read: no event, the version stays')
t(step(cat, [plg(v='2026.02.02'), app(LastUpdate=T0 + 9, downloads=99, stars=7)], T0 + 4 * H) == [], 'a new image push, downloads and stars alone are no event')
ev = step(cat, [plg(v='2026.02.02', Beta='true'), app(Privileged='true', Network='host', License='MIT', Icon='https://e.org/i.png', RecommendedDate=1)], T0 + 5 * H)
ch = {f: v for e in ev for f, v in e['changes'].items()}
t(set(ch) == {'marks', 'privileged', 'network', 'license', 'icon'}, f'marks, privileged, network, license and icon are recorded ({sorted(ch)})')
old = copy.deepcopy(cat)
for c in old.values():
    for f in ('version', 'version_since', 'icon', 'license', 'categories', 'marks', 'privileged', 'network', 'pushed'):
        c.pop(f, None)
    if c['kind'] == 'container':
        c.pop('min_ver'), c.pop('max_ver')
now = [plg(v='2026.02.02', Beta='true'), app(Privileged='true', Network='host', License='MIT', Icon='https://e.org/i.png', RecommendedDate=1)]
t(step(old, now, T0 + 6 * H) == [], 'the first build after the update takes the new fields as a baseline: no flood of events')
t('version_since' not in next(c for c in old.values() if c['kind'] == 'plugin'), 'and claims no date for a version it did not see arrive')
t(len(step(old, [dict(now[0], pluginVersion='3'), now[1]], T0 + 7 * H)) == 1, 'control: the change after that baseline is recorded')
r = list(B.feed_apps({'applist': [app(Description='SECRETTEXT', ModeratorComment='SECRETTEXT', CAComment='SECRETTEXT', Overview='SECRETTEXT', Network='SECRETTEXT',
     RecommendedReason='SECRETTEXT', RecommendedDate=1, Config=[{'value': 'SECRETTEXT'}])]}).values())
t(len(r) == 1 and 'SECRETTEXT' not in json.dumps(r), 'no description, comment, default or unknown network name is kept')
r = B.feed_apps({'applist': [plg(v='<img src=x>' * 20, Icon='javascript:alert(1)', License={'a': 1}, CategoryList='x' * 9999)]})
t(all('javascript' not in json.dumps(x) and len(json.dumps(x)) < 2000 for x in r.values()), 'hostile version, icon, license and categories are left out or emptied')
r = B.more_fields({'Icon': 'https://e.org/i.png?token=abc.def'}, True)
t(r['icon'] == 'https://e.org/i.png', 'the signed part of an icon address is not kept')
r = [next(iter(B.feed_apps({'applist': [app(Privileged=v)]}).values()))['privileged'] for v in (['false', 'false'], ['false', 'true'], 'False', 'True')]
t(r == [False, True, False, True], 'a yes/no element that is in a template twice')
d = {}
t(B.add_metrics(d, '2026-01', 1, {'a': [1, 2, 3]}) and not B.add_metrics(d, '2026-01', 2, {'a': [5, 5, 5]}), 'numbers: the first build of a month only')
B.add_metrics(d, '2026-02', 3, {'b': [4, None, None]})
t(d['apps'] == {'a': [[1, 2, 3], None], 'b': [None, [4, None, None]]}, 'numbers: every app has one slot per month, null where it was not listed')
t(not B.add_metrics(d, '2026-03', 4, {}), 'numbers: a feed without any number adds no month')
with tempfile.TemporaryDirectory() as tmp:
    p = os.path.join(tmp, 'coverage.json')
    B.add_day(p, '2026-01-02')
    t(not os.path.exists(p), 'feed days: no file, nothing written')
    json.dump({'days': {'2026-01-01': 6}, 'gaps': []}, open(p, 'w'))
    for x in ('2026-01-02', '2026-01-02', '2026-01-04'):
        B.add_day(p, x)
    t(json.load(open(p)) == {'days': {'2026-01-01': 6, '2026-01-02': 2, '2026-01-04': 1}, 'gaps': []}, 'feed days: one more feed for its day, the rest stays')

# --- backdated compilation, from a real git repository
with tempfile.TemporaryDirectory() as tmp:
    env = {'PATH': os.environ['PATH'], 'HOME': tmp, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_AUTHOR_NAME': 'x', 'GIT_AUTHOR_EMAIL': 'x@localhost', 'GIT_COMMITTER_NAME': 'x', 'GIT_COMMITTER_EMAIL': 'x@localhost'}
    repo = os.path.join(tmp, 'r')
    g = lambda *a, **k: subprocess.run(['git', '-C', repo, *a], check=True, capture_output=True, env={**env, **k})
    os.mkdir(repo); g('init', '-q', '-b', 'master')
    many = [app(f'a{i}', **({'Beta': 'true'} if i == 1 else {})) for i in range(600)]
    def feed(apps): return json.dumps({'applist': apps, 'last_updated_timestamp': T0}).encode()
    damaged = lambda apps: feed([a if a.get('Plugin') else dict(a, TemplateURL=a['TemplateURL'].replace('/main/', '//tmp/GitHub/')) for a in apps])
    moved = dict(app('mv'), TemplateURL=RAW + 'new/place/main/mv.xml')
    S = [(0, feed(many + [plg(), app('gone'), app('blink'), app('mv')])),
         (2, feed(many + [plg(v='2'), app('gone'), app('blink'), app('mv')])),
         (4, b'{"applist": [tru'), (5, b''), (6, feed(many[:200])),
         (7, damaged(many + [plg(v='2'), app('mv')])),
         (8, feed(many + [plg(v='2'), app('mv')])),
         (9, feed(many + [plg(v='2.1', Beta='true'), app('mv')])),
         (10, feed(many + [plg(v='2'), app('blink')])),
         (12, feed(many + [plg(v='2'), app('blink'), moved])),
         (20, gzip.compress(feed(many + [plg(v='3'), app('blink'), moved]))),
         (40, feed(many + [plg(v='3'), app('blink'), moved])),
         (24 * 17, damaged(many)), (24 * 17 + 1, feed(many + [plg(v='3'), app('blink'), moved])),  # the first feed of December is damaged
         (24 * 40, feed(many + [plg(v='3'), app('blink'), moved, app('late')])),
         (24 * 41, feed(many + [plg(v='3'), app('blink'), moved, app('gone'), app('late')])), (24 * 41 + 1, feed(many + [plg(v='3'), app('blink'), moved]))]
    for h, data in S:
        open(os.path.join(repo, 'applicationFeed.json'), 'wb').write(data)
        g('add', '-A'); g('commit', '-q', '--allow-empty', '-m', 'x', GIT_COMMITTER_DATE=f'{T0 + h * H} +0000')
    ex, out = os.path.join(tmp, 'ex'), os.path.join(tmp, 'out')
    run = lambda *a: subprocess.run([sys.executable, '-I', *a], check=True, capture_output=True, text=True).stdout
    run(os.path.join(ROOT, 'backfill/extract.py'), repo, ex, '--jobs', '2')
    run(os.path.join(ROOT, 'backfill/merge.py'), ex, out)
    E = [json.loads(l) for y in sorted(os.listdir(out + '/changes')) for l in open(f'{out}/changes/{y}')]
    C = json.load(open(out + '/coverage.json'))
    got = [(e['event'], e['name'], (e['time'] - T0) // H) for e in E]
    print('    ', got)
    t([x['why'].split(' ')[0] for x in C['gaps']] == ['not', 'empty', 'only', '601', '600'], 'a truncated, an empty and a cut feed and one with wrong addresses are gaps')
    t(('removed', 'gone', 8) in got, 'a removal carries the time of the first feed without the app')
    t(not any(n == 'blink' for _, n, _ in got) and C['short_absences']['absences'] == 1, 'an absence under a day is counted, not a removal')
    t(('moved', 'mv', 12) in got and not any(e == 'removed' and n == 'mv' for e, n, _ in got), 'an app that comes back at another address within a day is a move')
    t([e['changes']['version'] for e in E if e['name'] == 'plug'] == [['2026.01.01', '2'], ['2', '2.1'], ['2.1', '2'], ['2', '3']], 'every plugin version, also from a compressed feed')
    t(C['taken_back_within_a_day'] == {'marks': 1} and not any('marks' in e.get('changes', {}) for e in E), 'a mark set and taken back within a day is counted, not written')
    t(('returned', 'gone', 24 * 41) in got and ('added', 'late', 24 * 40) in got, 'a return and an addition')
    t(('removed', 'late', 24 * 41 + 1) not in got and len(C['still_absent']) == 2, 'an absence at the very end stays open, not removed')
    shas = subprocess.run(['git', '-C', repo, 'log', '--format=%H'], capture_output=True, text=True).stdout.split()
    t(all(e['source'] in shas and e['backfilled'] is True for e in E), 'every entry names its source commit and is marked as backfilled')
    M = json.load(open(out + '/metrics/2023.json'))
    t(len(M['months']) >= 1 and M['apps'][next(k for k in M['apps'] if '/a0.xml' in k)][0] == [10, 2, T0], 'monthly numbers are written')
    t([m for m, _ in M['months']] == ['2023-11', '2023-12'], 'the numbers of a month whose first feed is damaged come from the next good one')
    # months extracted before the signed parts were dropped, and a join onto a catalog older than the history
    for f in os.listdir(ex):
        if f.endswith('.gz'):
            rows = [json.loads(l) for l in gzip.open(os.path.join(ex, f), 'rt')]
            for d in rows:
                for r in d.get('set', {}).values():
                    r['icon'] = 'https://e.org/i.png?token=SIGNEDPART' + str(d['t'])
            with gzip.open(os.path.join(ex, f), 'wt') as fh:
                fh.writelines(json.dumps(d) + '\n' for d in rows)
    out2, live = os.path.join(tmp, 'out2'), os.path.join(tmp, 'live')
    run(os.path.join(ROOT, 'backfill/merge.py'), ex, out2)
    text = ''.join(open(os.path.join(a, f)).read() for a, _, fs in os.walk(out2) for f in fs)
    t('i.png' in text and 'SIGNEDPART' not in text and sum(1 for _ in open(out2 + '/changes/2023.jsonl')) == sum(1 for _ in open(out + '/changes/2023.jsonl')), 'signed parts in older extracts are dropped too, and give no events')
    late = json.loads(json.dumps(E[-1])); late.update(event='added', key='new#x', kind='plugin', version='9', time=T0 + 10 ** 7)
    with open(out2 + '/changes/2024.jsonl', 'a') as fh:
        fh.write(json.dumps(late) + '\n')
    os.makedirs(live + '/state'); os.makedirs(live + '/changes')
    json.dump({'v': 1, 'updated': T0 + 5 * 10 ** 6, 'apps': {}}, open(live + '/state/catalog.json', 'w'))
    run(os.path.join(ROOT, 'backfill/join.py'), out2, live, str(T0 + 4 * 10 ** 6))
    J = ''.join(open(f'{live}/changes/{y}').read() for y in os.listdir(live + '/changes'))
    t('new#x' not in J and '"added"' in J, 'an app newer than the saved catalog is left to the next daily build')
print('all passed' if not FAILS else f'{len(FAILS)} FAILED')
sys.exit(1 if FAILS else 0)

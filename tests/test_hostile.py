#!/usr/bin/env python3
"""Hostile-input tests for build.py. Everything in the Community Applications feed and in a template is
written by third parties, so each test feeds one kind of hostile value and checks that it is left out or
made inert, and that one bad entry never stops the build.

usage: python3 -I tests/test_hostile.py [path/to/build.py]
No network: the end-to-end runs use a feed file and a stand-in git that only answers ls-remote."""
import contextlib, gzip, importlib.util, io, json, os, subprocess, sys, tempfile

BUILD = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..', 'build.py'))
spec = importlib.util.spec_from_file_location('build', BUILD)
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)
FAILS = []


def t(cond, msg):
    print(('ok   ' if cond else 'FAIL ') + msg)
    if not cond:
        FAILS.append(msg)


def guard(msg, fn):
    """A test that crashes counts as failed, and the rest still run."""
    try:
        fn()
    except BaseException as e:  # SystemExit included
        t(False, f'{msg} (raised {type(e).__name__}: {str(e)[:120]})')


RAW = 'https://raw.githubusercontent.com/'
SHA40 = 'a' * 40


def app(name='app', url=RAW + 'own/repo/main/t/app.xml', repo="Own's Repository", image='own/app:latest', **kw):
    a = {'Name': name, 'TemplateURL': url, 'Repo': repo, 'Repository': image, 'Support': 'https://forums.unraid.net/x',
         'Project': 'https://example.com/', 'Registry': 'https://hub.docker.com/r/own/app', 'FirstSeen': 1600000000}
    a.update(kw)
    return a


FEED_TS = 1790000000

# --- feed_apps: one hostile value per entry --------------------------------------------------------------------
def feed_tests():
    hostile = [
        app('js', url='javascript:alert(1)//' + RAW + 'o/r/main/a.xml'),
        app('data', url='data:text/html,<script>alert(1)</script>'),
        app('vb', url='vbscript:msgbox(1)'),
        app('quote', url=RAW + 'own/repo/main/"><svg onload=alert(1)>.xml'),
        app('jslink', url=RAW + 'own/repo/main/jslink.xml', Support='javascript:alert(document.cookie)', Project=' JavaScript:alert(1)'),
        app('<script>alert(1)</script>', url=RAW + 'own/repo/main/script.xml'),
        app('ctrl\x00\x07‮name ', url=RAW + 'own/repo/main/ctrl.xml'),
        app('surrogate\ud800', url=RAW + 'own/repo/main/sur.xml'),
        app('N' * 100000, url=RAW + 'own/repo/main/huge.xml'),
        app('badimage', url=RAW + 'own/repo/main/img.xml', image='"evil image" <x>'),
        app('typename', url=RAW + 'own/repo/main/types.xml', FirstSeen='9' * 40, Registry=['x'], Project={'a': 1}),
        app({'nested': 'dict'}, url=RAW + 'own/repo/main/dict.xml'),
        app('userinfo', url='https://user:pass@raw.githubusercontent.com/own/repo/main/u.xml'),
        'not an object',
        None,
        ['a', 'list'],
    ]
    apps = B.feed_apps({'applist': hostile + [app('good', url=RAW + 'own/repo/main/good.xml')]})
    names = {r['name'] for r in apps.values()}
    keys = ' '.join(apps)
    t('good' in names, 'a good entry next to hostile ones is kept')
    t('javascript:' not in keys.lower() and 'data:' not in keys and 'vbscript:' not in keys, 'javascript:, data: and vbscript: addresses are refused')
    t('"' not in keys and '<' not in keys, 'an address with quotes or angle brackets is refused')
    j = [r for r in apps.values() if r['name'] == 'jslink']
    t(len(j) == 1 and j[0]['support'] == '' and j[0]['project'] == '', 'a javascript: support or project link is emptied, the app kept')
    c = [r for r in apps.values() if r['name'].startswith('ctrl')]
    t(len(c) == 1 and c[0]['name'] == 'ctrlname', 'control, bidi and separator characters are removed from a name')
    t(not any('\ud800' in r['name'] for r in apps.values()), 'a lone surrogate is removed from a name')
    t(not any(len(r['name']) > 200 for r in apps.values()), 'a 100000-character name is refused')
    t(not any(r['name'] == 'badimage' for r in apps.values()), 'an invalid image name is refused')
    ty = [r for r in apps.values() if r['name'] == 'typename']
    t(len(ty) == 1 and ty[0]['registry'] == '' and ty[0]['project'] == '' and ty[0].get('_first') is None,
      'wrong types (list, object, 40-digit FirstSeen) give empty references')
    t(not any('nested' in r['name'] for r in apps.values()), 'a Name that is an object is refused')
    t(not any(r['name'] == 'userinfo' for r in apps.values()), 'an address with user info is refused')
    s = [r for r in apps.values() if r['name'] == '<script>alert(1)</script>']
    t(len(s) == 1, 'a name with markup is kept as text (it is made inert in the output, tested below)')


def target_tests():
    cat = {
        'a': {'kind': 'container', 'template_url': RAW + 'own/repo/main/../../../etc/passwd'},
        'b': {'kind': 'container', 'template_url': RAW + '-upload-pack=touch%20x/repo/main/a.xml'},
        'c': {'kind': 'container', 'template_url': RAW + 'own/../main/a.xml'},
        'd': {'kind': 'container', 'template_url': RAW + 'own/repo/main/dir\\..\\a.xml'},
        'e': {'kind': 'container', 'template_url': RAW + 'own/repo/main/:(glob)**'},
        'f': {'kind': 'container', 'template_url': RAW + 'own/repo/main/ok.xml'},
    }
    got = B.catalog_targets(cat)
    flat = {f'{o}/{r}/{p}' for (o, r), ps in got.items() for p in ps}
    t(flat <= {'own/repo/main/ok.xml', 'own/repo/main/:(glob)**'}, 'traversal paths, an owner starting with - and backslashes are never cloned or looked up')
    t('own/repo/main/ok.xml' in flat, 'a normal template address is still a target')
    t(B.ENV.get('GIT_LITERAL_PATHSPECS') == '1', 'git treats template paths literally (no pathspec magic)')


def parse_tests():
    many = '<Container><Name>x</Name>' + ''.join(f'<Config Type="Variable" Target="V{i}"/>' for i in range(3000)) + '</Container>'
    t(B.parse(many) is None, 'a template with 3000 fields is refused')
    long = f'<Container><Name>x</Name><Config Type="Path" Target="/{"a" * 10000}"/></Container>'
    t(B.parse(long) is None, 'a template with a 10000-character target is refused')
    nl = '<Container><Name>x</Name><Config Type="Variable" Target="A&#10;B"/></Container>'
    t(B.parse(nl) is None, 'a field key with a newline is refused')
    ok = '<Container><Name>x</Name><Config Type="Variable" Target="&lt;script&gt;"/></Container>'
    t(B.parse(ok) is not None, 'markup in a target stays a plain key (escaped in the output)')
    ep = '<Container><Name>x</Name><ExtraParams>-e X_' + 'A' * 600 + '_TOKEN=1</ExtraParams></Container>'
    t(B.parse(ep) is None, 'an ExtraParams secret key over the length limit is refused')


def feed_size_test():
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, 'feed.json')
        json.dump({'applist': [app('x' + str(i)) for i in range(50)], 'last_updated_timestamp': FEED_TS}, open(f, 'w'))
        old = getattr(B, 'LIMITS', None)
        if old is not None:
            B.LIMITS = dict(old, feed_bytes=1000)
        try:
            B.load_feed(f)
            t(False, 'a feed over the size limit is refused before parsing')
        except SystemExit:
            t(True, 'a feed over the size limit is refused before parsing')
        finally:
            if old is not None:
                B.LIMITS = old


# --- end to end: main() with a feed file, a saved catalog and parts, and a stand-in git --------------------------
FAKE_GIT = f'''#!/bin/sh
# stand-in git: ls-remote answers one branch; anything else fails (no network, no clone)
case "$1" in ls-remote) printf '%s\\trefs/heads/main\\n' {SHA40}; exit 0;; esac
exit 1
'''


def run_build(d, feed, catalog=None, parts=None, env=None):
    os.makedirs(os.path.join(d, 'state', 'repos'), exist_ok=True)
    os.makedirs(os.path.join(d, 'bin'), exist_ok=True)
    g = os.path.join(d, 'bin', 'git')
    open(g, 'w').write(FAKE_GIT)
    os.chmod(g, 0o755)
    json.dump(feed, open(os.path.join(d, 'feed.json'), 'w'))
    if catalog is not None:
        json.dump(catalog, open(os.path.join(d, 'state', 'catalog.json'), 'w'))
    for n, p in (parts or {}).items():
        json.dump(p, open(os.path.join(d, 'state', 'repos', n), 'w'))
    e = dict(os.environ, PATH=os.path.join(d, 'bin') + ':' + os.environ.get('PATH', ''), **(env or {}))
    e.pop('INDEX_GIT_TOKEN', None)
    return subprocess.run([sys.executable, '-I', BUILD, '--feed', os.path.join(d, 'feed.json'), '--state', os.path.join(d, 'state'),
                           '--out', os.path.join(d, 'out'), '--work', os.path.join(d, 'work'), '--changes', os.path.join(d, 'changes'), '--metrics', os.path.join(d, 'metrics'), '--history', os.path.join(d, 'history'), '--jobs', '2'],
                          capture_output=True, text=True, env=e, timeout=300)


def end_to_end():
    with tempfile.TemporaryDirectory() as d:
        good = ['path:/config', 'variable:PUID']
        sid = B.set_id(good)
        bad_set = ['variable:<img src=x onerror=alert(1)>', 'x' * 5000]
        part = {'v': B.PART_VERSION, 'heads': {'main': SHA40}, 'paths': {'main': ['t/app.xml', 't/two.xml']},
                'sets': {sid: good, 'NOT-AN-ID': good, 'bbbbbbbbbb': bad_set},
                'secrets': {'cccccccccc': {'m': ['variable:\x00evil'], 's': [], 'x': []}},
                'files': {'main/t/app.xml': [[1600000000, 'abcdef1', sid, None], ['when', 'zz', sid, None], [1, 'abcdef2', 'bbbbbbbbbb', None],
                                             [2, 'abcdef3', sid, 'cccccccccc']],
                          'main/t/two\nxml': [[1600000000, 'abcdef1', sid, None]]}}
        # first run: baseline catalog from a feed with hostile entries next to good ones
        feed = {'applist': [app('good', url=RAW + 'own/repo/main/t/app.xml'), app('<script>alert(1)</script>', url=RAW + 'own/repo/main/t/two.xml'),
                            app('surrogate\ud800', url=RAW + 'own/repo/main/t/sur.xml'), 'junk', app('js', url='javascript:alert(1)')],
                'last_updated_timestamp': FEED_TS}
        r = run_build(d, feed, parts={'own__repo.json': part})
        t(r.returncode == 0, 'one bad entry never stops the build' + ('' if r.returncode == 0 else ': ' + r.stderr.strip()[-300:]))
        raw = open(os.path.join(d, 'out', 'index.json'), 'rb').read() if os.path.exists(os.path.join(d, 'out', 'index.json')) else b''
        t(raw != b'' and b'<' not in raw and b'>' not in raw, 'index.json has no raw < or > (written as \\u003c / \\u003e)')
        t(raw != b'' and b'\\ud800' not in raw.lower(), 'index.json has no lone surrogate escape (PHP json_decode refuses the whole file on one)')
        ix = json.loads(raw or b'{}')
        names = sorted(c.get('name') for c in ix.get('apps', {}).values())
        t('<script>alert(1)</script>' in names and 'good' in names, 'the markup name round-trips as text')
        t(not any('javascript' in k for k in ix.get('apps', {})), 'the javascript: app is not in the index')
        t(ix.get('feed_updated') == FEED_TS, 'feed_updated is the checked feed time')
        t('NOT-AN-ID' not in ix.get('sets', {}) and 'bbbbbbbbbb' not in ix.get('sets', {}) and 'cccccccccc' not in ix.get('secrets', {}),
          'a saved part\'s bad set ids, over-long keys and control characters are left out')
        f = ix.get('files', {}).get('own/repo/main/t/app.xml', [])
        t(f == [[1600000000, 'abcdef1', sid, None]], 'only well-formed version entries that point at known sets remain')
        t(not any('\n' in k for k in ix.get('files', {})), 'a file key with a newline is left out')
        sm = json.load(open(os.path.join(d, 'out', 'summary.json'))) if os.path.exists(os.path.join(d, 'out', 'summary.json')) else {}
        t(bool(sm.get('rejected')), 'what was left out is counted in summary.json and the build log')

        # second run: a newer feed where the markup app changed: the changelog line stays inert too
        feed2 = dict(feed, last_updated_timestamp=FEED_TS + 86400)
        feed2['applist'] = [app('good', url=RAW + 'own/repo/main/t/app.xml', Support='https://x/<b>'),
                            app('<script>alert(2)</script>', url=RAW + 'own/repo/main/t/two.xml')]
        r = run_build(d, feed2)
        ch = os.path.join(d, 'changes', '2026.jsonl')
        text = open(ch, 'rb').read() if os.path.exists(ch) else b''
        t(r.returncode == 0 and text != b'' and b'<' not in text and b'>' not in text, 'changes/*.jsonl has no raw < or >')

    with tempfile.TemporaryDirectory() as d:
        r = run_build(d, {'applist': [app('good')], 'last_updated_timestamp': 4102444800})
        t(r.returncode != 0 and not os.path.exists(os.path.join(d, 'state', 'catalog.json')),
          'a feed timestamp in the future is refused (it would freeze the catalog)')
    with tempfile.TemporaryDirectory() as d:
        r = run_build(d, {'applist': {'not': 'a list'}, 'last_updated_timestamp': FEED_TS})
        t(r.returncode != 0 and not os.path.exists(os.path.join(d, 'out', 'index.json')), 'a feed with no app list is refused, no index written')
    with tempfile.TemporaryDirectory() as d:
        cat = {'v': B.CATALOG_VERSION, 'updated': FEED_TS - 1,
               'apps': {f'{RAW}own/repo/main/a{i}.xml#R': {'kind': 'container', 'name': f'a{i}', 'template_url': f'{RAW}own/repo/main/a{i}.xml',
                                                           'repository': 'own/app', 'ca_repo': 'R', 'github': 'own/repo', 'flags': [],
                                                           'first_seen': 1, 'last_seen': 1} for i in range(600)}}
        r = run_build(d, {'applist': [app('only')], 'last_updated_timestamp': FEED_TS}, catalog=cat)
        after = json.load(open(os.path.join(d, 'state', 'catalog.json')))
        t(r.returncode != 0 and not any(c.get('removed') for c in after['apps'].values()),
          'a truncated feed (1 app against 600 listed) is refused instead of marking the catalog removed')
    with tempfile.TemporaryDirectory() as d:
        cat = {'v': B.CATALOG_VERSION, 'updated': FEED_TS + 10,
               'apps': {'javascript:alert(1)#R': {'kind': 'container', 'name': 'old', 'template_url': 'javascript:alert(1)', 'repository': 'x',
                                                   'ca_repo': 'R', 'github': '', 'flags': [], 'first_seen': 1, 'last_seen': 1},
                        f'{RAW}own/repo/main/a.xml#R': {'kind': 'container', 'name': 'fine', 'template_url': f'{RAW}own/repo/main/a.xml',
                                                         'repository': 'own/app', 'ca_repo': 'R', 'github': 'own/repo', 'flags': [],
                                                         'support': 'javascript:alert(1)', 'first_seen': 1, 'last_seen': 1}}}
        r = run_build(d, {'applist': [app('x')], 'last_updated_timestamp': FEED_TS}, catalog=cat)
        ix = json.load(open(os.path.join(d, 'out', 'index.json'))) if os.path.exists(os.path.join(d, 'out', 'index.json')) else {'apps': {'?': 1}}
        t(r.returncode == 0 and list(ix['apps']) == [f'{RAW}own/repo/main/a.xml#R'] and ix['apps'][f'{RAW}own/repo/main/a.xml#R'].get('support') == '',
          'a bad entry saved by an older build is checked again at output: left out, or its bad link emptied')


# --- secret-like names ------------------------------------------------------------------------------------------
def secret_tests():
    yes = ['PASSWORD', 'DB_PASSWORD', 'ADMIN_USER_PASSWORD', 'DB_USER_PASSWORD', 'SMTP_HOST_PASSWORD', 'userPassword', 'Host token',
           'MYSQL_USER_PASS', 'USER_API_KEY', 'NAME_SECRET', 'PORT_TOKEN', 'TYPE_PSK', 'TIME_TOKEN', 'USERNAME_PASSWORD', 'API_KEY', 'DATABASE_URL']
    no = ['PASSWORD_FILE', 'TOKEN_EXPIRY', 'TOKEN_NAME', 'PASSWORD_TYPE', 'API_KEY_NAME', 'SECRET_HOST', 'TOKEN_PORT', 'PASSWORD_USER',
          'TOKEN_TIME', 'DB_USER_PASSWORD_FILE', 'USER_PASSWORD_REQUIREMENTS', 'NEXT_PRIVATE_SMTP_HOST', 'MYSQL_RANDOM_ROOT_PASSWORD', 'ALLOW_EMPTY_PASSWORD', 'PUBLIC_KEY', 'DB_USER', 'DB_HOST',
          'USER_NAME', 'KEY', 'PUID', '']
    bad = [n for n in yes if not B.secret_like(n)]
    t(not bad, 'a word that says whose secret it is does not hide the secret (USER, HOST, NAME, ... in front)' + (f': missed {bad}' if bad else ''))
    bad = [n for n in no if B.secret_like(n)]
    t(not bad, 'control: names that describe a secret, and plain names, are still not secret-like' + (f': {bad}' if bad else ''))
    dead = sorted(x for x in B.NOT_SECRET | getattr(B, 'NOT_SECRET_AFTER', set()) | B.SECRET_WORDS | B.KEY_AFTER if B.words(x) != [x])
    t(not dead, 'every entry of the word lists is one word, so it can match' + (f': {dead} never can' if dead else ''))
    pr = B.parse('<Container><Name>a</Name><Config Type="Variable" Target="DB_USER_PASSWORD"/><Config Type="Variable" Target="DB_USER"/></Container>')
    t(pr is not None and pr[1]['s'] == ['variable:DB_USER_PASSWORD'], 'a template lists DB_USER_PASSWORD as secret-like, DB_USER not')


# --- merging parts: ids -----------------------------------------------------------------------------------------
def merge_tests():
    def index():
        return {'repos': {}, 'sets': {}, 'secrets': {}, 'files': {}}

    def part(sets, secs=None, files=None):
        return {'heads': {'main': SHA40}, 'sets': sets, 'secrets': secs or {}, 'files': files or {}}

    a, b = ['path:/config', 'variable:PUID'], ['path:/config', 'variable:EVIL']
    ia = B.set_id(a)
    sa, sb = {'m': ['variable:PW'], 's': [], 'x': []}, {'m': [], 's': ['variable:OTHER'], 'x': []}
    ja = B.sec_id(sa)
    before = dict(B.REJECTED)
    ix = index()
    B.merge_part(ix, 'victim/repo', part({ia: a}, {ja: sa}, {'main/a.xml': [[1, 'abcdef1', ia, ja]]}))
    B.merge_part(ix, 'same/repo', part({ia: a}, {ja: sa}, {'main/b.xml': [[2, 'abcdef2', ia, ja]]}))
    t(ix['sets'] == {ia: a} and len(ix['files']) == 2 and B.REJECTED == before,
      'control: two repositories with the same field set share its id, nothing is left out')
    # a part file whose id does not belong to its content (written by hand, or by something else than this build)
    B.merge_part(ix, 'forged/repo', part({ia: b}, {ja: sb}, {'main/c.xml': [[3, 'abcdef3', ia, ja]], 'main/d.xml': [[3, 'abcdef3', ia, None]]}))
    t(ix['sets'][ia] == a and ix['secrets'][ja] == sa, 'a set or secret info under an id that is not its own does not replace the entry in the index')
    t(not any(k.startswith('forged/repo/') for k in ix['files']), 'the file versions that point at such an id are left out')
    t(sum(B.REJECTED.values()) > sum(before.values()), 'and that is counted')
    # the same forged part merged FIRST: it must not take the id before its owner arrives
    ix = index()
    B.merge_part(ix, 'aa-forged/repo', part({ia: b}, {ja: sb}, {'main/c.xml': [[3, 'abcdef3', ia, ja]]}))
    t(ia not in ix['sets'] and ja not in ix['secrets'] and not ix['files'], 'an id that is not the id of its content never enters the index, also when the id is still free')
    B.merge_part(ix, 'victim/repo', part({ia: a}, {ja: sa}, {'main/a.xml': [[1, 'abcdef1', ia, ja]]}))
    t(ix['sets'].get(ia) == a and ix['secrets'].get(ja) == sa and 'victim/repo/main/a.xml' in ix['files'], 'so the repository whose content has that id is indexed in full afterwards')
    # a real collision: two contents with the same id. Not findable in a test for a 40-bit id, so ids are
    # shortened to a hash of the first key (first entry of m for secret infos) while this part runs.
    real_set, real_sec = B.set_id, B.sec_id
    B.set_id = lambda f: real_set(f[:1])
    B.sec_id = lambda v: real_set(v['m'][:1]) if (v['m'] or v['s'] or v['x']) else None
    try:
        ix = index()
        i2, j2 = B.set_id(a), B.sec_id(sa)
        sc = {'m': ['variable:PW'], 's': ['variable:OTHER'], 'x': []}
        t(B.set_id(b) == i2 and b != a and B.sec_id(sc) == j2 and sc != sa, 'control: the two contents really have the same id')
        B.merge_part(ix, 'victim/repo', part({i2: a}, {j2: sa}, {'main/a.xml': [[1, 'abcdef1', i2, j2]]}))
        n0 = sum(B.REJECTED.values())
        B.merge_part(ix, 'zz-attacker/repo', part({i2: b}, {}, {'main/x.xml': [[5, 'abcdef5', i2, None]]}))
        t(ix['sets'].get(i2) == a, 'a later field set with the id of another one does not replace it')
        t('zz-attacker/repo/main/x.xml' not in ix['files'] and sum(B.REJECTED.values()) > n0,
          'the later repository\'s versions with that id are left out and counted, not shown with the wrong fields')
        t(ix['files'].get('victim/repo/main/a.xml') == [[1, 'abcdef1', i2, j2]], 'the first repository keeps its versions')
        other = ['port:80/tcp']
        io = B.set_id(other)
        B.merge_part(ix, 'zz-attacker/two', part({io: other}, {j2: sc}, {'main/y.xml': [[6, 'abcdef6', io, j2]], 'main/z.xml': [[6, 'abcdef6', io, None]]}))
        t(ix['secrets'].get(j2) == sa and 'zz-attacker/two/main/y.xml' not in ix['files'] and 'zz-attacker/two/main/z.xml' in ix['files'],
          'the same for secret infos; versions of that repository without the id stay')
    finally:
        B.set_id, B.sec_id = real_set, real_sec


# --- one repository never stops the build -----------------------------------------------------------------------
def repo_failure_tests():
    real_git, real_sleep = B.git, B.time.sleep
    calls, waits = [], []
    B.time.sleep = waits.append

    def stalled(*args, **kw):
        calls.append(args[0])
        raise subprocess.TimeoutExpired(['git', *args], kw.get('timeout'))
    try:
        B.git = stalled
        h = B.heads('own', 'repo')
        t(h is None and calls == ['ls-remote'] * 3, f'an ls-remote that never answers is a failed attempt, tried again, then "unreachable" (got {h!r} after {len(calls)} calls)')
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'repos'))
            old = {'v': B.PART_VERSION, 'heads': {'main': SHA40}, 'paths': {'main': ['a.xml']}, 'files': {}, 'sets': {}, 'secrets': {}}
            json.dump(old, open(os.path.join(d, 'repos', 'own__repo.json'), 'w'))
            r = B.build_repo('own', 'repo', ['main/a.xml'], d, d)
            t(r == ('own/repo', old, 'unreachable (kept old part)'), f'the repository is reported unreachable and keeps its saved part (got {r[2]!r})')
        answers = [None, subprocess.CompletedProcess([], 0, f'{SHA40}\trefs/heads/main\nwarning without a tab\n{SHA40}\trefs/heads/dev\n'.encode(), b'')]

        def second_try(*args, **kw):
            a = answers.pop(0)
            if a is None:
                raise subprocess.TimeoutExpired(['git', *args], kw.get('timeout'))
            return a
        B.git = second_try
        h = B.heads('own', 'repo')
        t(h == {'main': SHA40, 'dev': SHA40}, 'control: an answer on the second try is used; a line that is not "sha<TAB>ref" is skipped')
        B.git = lambda *a, **k: subprocess.CompletedProcess([], 128, b'', b'remote: Repository not found.')
        t(B.heads('own', 'repo') == {}, 'control: a repository that is gone is still "gone", not "unreachable"')

        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'repos'))
            pf = os.path.join(d, 'repos', 'own__repo.json')
            open(pf, 'w').write('{"v": 3, "heads": {"main"')  # cut off in the middle
            B.git = stalled
            r = B.build_repo('own', 'repo', ['main/a.xml'], d, d)
            t(r == ('own/repo', None, 'unreachable'), 'a saved part that cannot be read counts as no saved part')
            real_build = B.build_repo

            def boom(*a, **k):
                raise RuntimeError('unexpected')
            B.build_repo = boom
            try:
                json.dump(old, open(pf, 'w'))
                r = B.build_repo_safe('own', 'repo', ['main/a.xml'], d, d)
                t(r == ('own/repo', old, 'error: RuntimeError (kept old part)'), f'anything unexpected in one repository is its own failure, the saved part is kept (got {r[2]!r})')
            finally:
                B.build_repo = real_build
    finally:
        B.git, B.time.sleep = real_git, real_sleep
    # the whole build with a repository that fails in a way nobody planned for
    with tempfile.TemporaryDirectory() as d:
        json.dump({'applist': [app('good')], 'last_updated_timestamp': FEED_TS}, open(os.path.join(d, 'feed.json'), 'w'))
        real_build, argv = B.build_repo, sys.argv

        def boom2(*a, **k):
            raise RuntimeError('unexpected')
        B.build_repo = boom2
        sys.argv = ['build.py', '--feed', os.path.join(d, 'feed.json'), '--jobs', '1'] + [x for n in ('state', 'out', 'work', 'changes', 'metrics', 'history') for x in ('--' + n, os.path.join(d, n))]
        how = None
        cwd = os.getcwd()
        os.chdir(d)  # a directory option left out above would land here, not in the repository's own history/
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                B.main()
            how = json.load(open(os.path.join(d, 'state', 'status.json'))).get('own/repo')
        except BaseException as e:
            how = f'the build stopped: {type(e).__name__}'
        finally:
            B.build_repo, sys.argv = real_build, argv
            os.chdir(cwd)
        t(how == 'error: RuntimeError' and os.path.exists(os.path.join(d, 'out', 'index.json')),
          f'the build goes on and writes the index; the repository is listed as failed in status.json (got {how!r})')
    # end to end: a cut-off part file next to a good repository
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, 'state', 'repos'))
        open(os.path.join(d, 'state', 'repos', 'own__repo.json'), 'w').write('{"v": 3, "heads": {"main"')
        r = run_build(d, {'applist': [app('good')], 'last_updated_timestamp': FEED_TS})
        st = json.load(open(os.path.join(d, 'state', 'status.json'))) if os.path.exists(os.path.join(d, 'state', 'status.json')) else {}
        t(r.returncode == 0 and os.path.exists(os.path.join(d, 'out', 'index.json')) and st.get('own/repo', '').startswith('clone failed'),
          'a cut-off saved part does not stop the build: the repository is rebuilt (here: clone failed, no network)'
          + ('' if r.returncode == 0 else ': ' + r.stderr.strip()[-200:]))


for name, fn in [('feed', feed_tests), ('targets', target_tests), ('parse', parse_tests), ('feed size', feed_size_test), ('end to end', end_to_end),
                 ('secret names', secret_tests), ('merge ids', merge_tests), ('repository failures', repo_failure_tests)]:
    guard(name, fn)
print(f'{len(FAILS)} failed' if FAILS else 'all passed')
sys.exit(1 if FAILS else 0)

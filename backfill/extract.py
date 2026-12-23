#!/usr/bin/env python3
"""Stage 1: read every commit's applicationFeed.json of an AppFeed mirror and write, per calendar month (UTC), what differed
from the commit before. One output file per month; a month that has its file is skipped, so an interrupted run goes on.

usage: extract.py MIRROR.git OUTDIR [--jobs N] [--months 2021-01,2021-02]
Lines: {"c": commit, "t": commit time, "ft": feed time, "n": usable apps, "raw": feed entries, "set": {key: record}, "del": [keys],
"repos": {name: address} (when changed), "m": {key: [downloads, stars, pushed]} (first good commit of the month)}; or {"c", "t", "bad": why}."""
import argparse, base64, gzip, json, os, subprocess, sys, time, zlib
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import build

NAME = 'applicationFeed.json'
USED = [f for f in dict.fromkeys([v for v in list(build.APP_FIELDS.values()) + list(build.PLUGIN_FIELDS.values()) if v]
        + ['Plugin', 'TemplateURL', 'caTemplateURL', 'PluginURL', 'PluginAuthor', 'Author', 'MinVer', 'MaxVer', 'FirstSeen', 'Icon', 'License', 'Licence',
           'CategoryList', 'Category', 'RecommendedDate', 'Privileged', 'Network'] + list(build.MARKS) + list(build.APP_FLAGS))]


def git(mirror, *a):
    return subprocess.run(['git', '-C', mirror, *a], capture_output=True, check=True, text=True).stdout


def decode(data):
    """The feed as an object: plain JSON, or JSON wrapped in gzip, zlib or base64."""
    for f in (lambda d: d, gzip.decompress, zlib.decompress, lambda d: gzip.decompress(base64.b64decode(d, validate=True)),
              lambda d: zlib.decompress(base64.b64decode(d, validate=True)), lambda d: base64.b64decode(d, validate=True)):
        try:
            return json.loads(f(data))
        except (ValueError, OSError, zlib.error, EOFError):
            continue
    return None


CACHE = {}


def records(feed):
    out = {}
    for a in feed['applist']:
        if not isinstance(a, dict):
            continue
        k = json.dumps([a.get(f) for f in USED])
        if k not in CACHE:
            CACHE[k] = list(build.feed_apps({'applist': [{f: a[f] for f in USED if f in a}]}).items())
        for key, r in CACHE[k]:
            out[key] = r
    return out


def month(job):
    mirror, out, name, commits = job
    path = os.path.join(out, name + '.jsonl.gz')
    if os.path.exists(path):
        return name, 'kept', 0
    t0 = time.time()
    CACHE.clear()
    cat = subprocess.Popen(['git', '-C', mirror, 'cat-file', '--batch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    prev, last, prepos, metrics = {}, None, None, False
    with gzip.open(path + '.tmp', 'wt', 6) as fh:
        for c, t in commits:
            cat.stdin.write(f'{c}:{NAME}\n'.encode()); cat.stdin.flush()
            head = cat.stdout.readline().split()
            line = {'c': c, 't': t}
            if len(head) < 3 or head[1] != b'blob':
                fh.write(json.dumps({**line, 'bad': 'no feed file'}) + '\n'); continue
            data = cat.stdout.read(int(head[2])); cat.stdout.read(1)
            if head[0] == last:
                continue  # the same feed again
            last = head[0]
            feed = decode(data)
            if not isinstance(feed, dict) or not isinstance(feed.get('applist'), list):
                why = 'empty file' if not data.strip() else 'not JSON' if feed is None else 'no app list'
                fh.write(json.dumps({**line, 'bad': why, 'bytes': len(data)}) + '\n'); continue
            cur = records(feed)
            line.update(ft=build._int(feed.get('last_updated_timestamp')), n=len(cur), raw=len(feed['applist']),
                        set={k: r for k, r in cur.items() if prev.get(k) != r}, **{'del': [k for k in prev if k not in cur]})
            repos = feed.get('repositories')
            if isinstance(repos, dict):
                repos = {str(k)[:200]: build.clean_url(v.get('url')) for k, v in repos.items() if isinstance(v, dict)}
                if repos != prepos:
                    line['repos'] = prepos = repos
            if not metrics and len(cur) > 500 and not build.wrong_addresses(cur):  # merge.py leaves a feed with damaged addresses out
                line['m'] = {k: v for k, v in build.feed_metrics(feed).items() if k in cur}
                metrics = True
            fh.write(json.dumps(line, separators=(',', ':')) + '\n')
            prev = cur
    cat.stdin.close(); cat.wait()
    os.replace(path + '.tmp', path)
    return name, f'{len(commits)} commits', round(time.time() - t0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mirror'); ap.add_argument('out'); ap.add_argument('--jobs', type=int, default=3); ap.add_argument('--months', default='')
    ap.add_argument('--ref', default='master'); ap.add_argument('--every', type=int, default=1)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    by = {}
    for l in git(a.mirror, 'log', '--first-parent', '--reverse', '--format=%H %ct', a.ref).splitlines():
        c, t = l.split()
        by.setdefault(time.strftime('%Y-%m', time.gmtime(int(t))), []).append((c, int(t)))
    want = [m for m in sorted(by) if not a.months or m in a.months.split(',')]
    with ProcessPoolExecutor(a.jobs, max_tasks_per_child=1) as ex:
        for name, how, secs in ex.map(month, [(a.mirror, a.out, m, by[m][::a.every]) for m in want]):
            print(time.strftime('%H:%M:%S'), name, how, f'{secs}s', flush=True)


if __name__ == '__main__':
    main()

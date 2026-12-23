#!/usr/bin/env python3
"""Stage 3: put the backdated changelog (merge.py) in front of the one the daily build wrote.

usage: join.py MERGED_DIR REPO_DIR LIVE_START [FEED]
LIVE_START: commit time of the feed behind the first catalog the daily build saved; its changelog begins after that feed.
(Not the time in the feed, which is some minutes earlier: the changes of that very feed would be lost.)
FEED: the feed of the saved catalog; the time of the last image update is taken from it.
Before LIVE_START every backdated entry is used. After it the entries of the daily build stay as they are, and of the backdated ones only the
fields the daily build did not record yet are added (plugin version, icon, license, categories, marks, privileged, network, version limits of containers).
Running it again gives the same result: entries marked `backfilled` are replaced, never doubled."""
import gzip, json, os, shutil, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import build


def new_part(e):
    """What of a backdated entry the daily build had no field for, or None."""
    late = set(build.MORE_FIELDS) | {'version'} | (set(build.MORE_FIELDS_CONTAINER) if e['kind'] == 'container' else set())
    if e['event'] == 'added':
        return {**e, 'event': 'changed', 'changes': {'version': ['', e['version']]}} if e.get('version') else None
    ch = {f: v for f, v in e.get('changes', {}).items() if f in late}
    return {**{k: v for k, v in e.items() if k != 'from'}, 'event': 'changed', 'changes': ch} if ch else None


def main():
    src, repo, start = sys.argv[1], sys.argv[2], int(sys.argv[3])
    cat = json.load(open(os.path.join(repo, 'state', 'catalog.json')))
    known = set(cat['apps']) | {o for c in cat['apps'].values() for o in c.get('moved_from', [])}
    back = {}
    for f in sorted(os.listdir(os.path.join(src, 'changes'))):
        for l in open(os.path.join(src, 'changes', f)):
            e = json.loads(l)
            if e['time'] > cat['updated'] and e['key'] not in known:
                continue  # newer than the saved catalog: the next daily build adds the app itself, with its version
            if e['time'] > start:
                e = new_part(e)
                if e:
                    e.pop('version', None)
            if e:
                back.setdefault(e['date'][:4], []).append(e)
    cdir = os.path.join(repo, 'changes')
    for y in sorted(back):
        p = os.path.join(cdir, y + '.jsonl')
        live = [json.loads(l) for l in open(p)] if os.path.exists(p) else []
        live = [e for e in live if not e.get('backfilled')]
        rows = sorted(live + back[y], key=lambda e: e['time'])
        with open(p + '.tmp', 'w') as fh:
            fh.writelines(build.dumps_safe(e) + '\n' for e in rows)
        os.replace(p + '.tmp', p)
        print(y, 'live', len(live), 'backfilled', len(back[y]))
    os.makedirs(os.path.join(repo, 'metrics'), exist_ok=True)
    os.makedirs(os.path.join(repo, 'history'), exist_ok=True)
    for f in sorted(os.listdir(os.path.join(src, 'metrics'))):
        shutil.copyfile(os.path.join(src, 'metrics', f), os.path.join(repo, 'metrics', f))
    cfile = os.path.join(repo, 'state', 'catalog.json')
    live = cat['apps']
    last = json.load(open(os.path.join(src, 'last.json')))
    # what the daily build did not record yet, so that its next run compares with the last backdated feed instead of starting over
    seeded = 0
    for k, c in live.items():
        b = last.get(k)
        if b and not c.get('removed') and not b.get('removed') and 'marks' not in c:
            late = build.MORE_FIELDS + ('version', 'version_since', 'pushed') + (('min_ver', 'max_ver') if c['kind'] == 'container' else ())
            c.update({f: b[f] for f in late if f in b})
            seeded += 1
    if len(sys.argv) > 4:
        feed = json.load(open(sys.argv[4]))
        if build.feed_time(feed) != cat['updated']:
            sys.exit(f'the feed is of {build.feed_time(feed)}, the catalog of {cat["updated"]}')
        for k, m in build.feed_metrics(feed).items():
            if k in live and live[k]['kind'] == 'container' and m[2]:
                live[k]['pushed'] = m[2]
    with open(cfile + '.tmp', 'w') as fh:
        json.dump(cat, fh, indent=0, sort_keys=True)  # as build.py writes it
    os.replace(cfile + '.tmp', cfile)
    gone = {}
    for k, c in last.items():
        if c.get('removed') and k not in known and c['last_seen'] <= start:
            gone[k] = {f: v for f, v in c.items() if f != 'version_since'}
    cov = json.load(open(os.path.join(src, 'coverage.json')))
    cov.pop('still_absent', None)
    base = json.load(open(os.path.join(src, 'baseline.json')))
    for name, doc in (('removed', {'format': 1, 'apps': gone}), ('coverage', {'format': 1, **cov}), ('baseline', {'format': 1, **base})):
        open(os.path.join(repo, 'history', name + '.json'), 'w').write(build.dumps_safe(doc))
    print('removed before the first build', len(gone), '| catalog entries completed', seeded)


if __name__ == '__main__':
    main()

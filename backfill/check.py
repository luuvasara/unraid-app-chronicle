#!/usr/bin/env python3
"""Checks a backdated changelog against raw feeds: walks back from the last catalog through the events to the time of each raw feed and compares
the result with that feed, read here by separate code.

usage: check.py MERGED_DIR FEED.json=COMMIT_TIME ... [--spoil]
--spoil drops every hundredth event first: the control, which has to fail."""
import json, os, sys

FIELDS = {'name': 'Name', 'support': 'Support', 'project': 'Project', 'ca_repo': 'Repo', 'min_ver': 'MinVer', 'max_ver': 'MaxVer'}


def raw(path):
    out = {}
    for a in json.load(open(path))['applist']:
        plugin = bool(a.get('Plugin'))
        url = (a.get('PluginURL') if plugin else None) or a.get('TemplateURL') or a.get('caTemplateURL')
        if not isinstance(url, str) or not url.startswith('http') or a.get('LanguagePack'):
            continue
        r = {k: str(a.get(v) or '').strip() for k, v in FIELDS.items()}
        r['listed as'] = 'plugin' if plugin else 'container'
        r['flags'] = sorted(f for f in ('Deprecated', 'Blacklist', 'ModeratorComment', 'Incompatible') if a.get(f) and str(a[f]).lower() not in ('false', 'no'))
        if plugin:
            r['version'] = str(a.get('pluginVersion') or '').strip()
        else:
            r['repository'] = str(a.get('Repository') or '').strip()
            r['privileged'] = str(a.get('Privileged')).lower() == 'true'
        out[url + '#' + r['ca_repo']] = r
    return out


def main():
    args = [x for x in sys.argv[1:] if x != '--spoil']
    src, want = args[0], sorted(((int(x.split('=')[1]), x.split('=')[0]) for x in args[1:]), reverse=True)
    ev = [json.loads(l) for f in sorted(os.listdir(src + '/changes')) for l in open(f'{src}/changes/{f}')]
    if '--spoil' in sys.argv:
        ev = [e for i, e in enumerate(ev) if i % 100]
    state = json.load(open(src + '/last.json'))
    bad = 0
    for t, path in want:
        while ev and ev[-1]['time'] > t:
            e = ev.pop()
            k = e['key']
            c = state.get(k)
            if c is None:
                bad += 1; continue
            for f, (old, _) in e.get('changes', {}).items():
                c[f] = old
            if e['event'] == 'added':
                del state[k]
            elif e['event'] == 'removed':
                c.pop('removed', None)
            elif e['event'] == 'returned':
                c['removed'] = True
            elif e['event'] == 'moved':
                state[e['from']] = state.pop(k)
        feed, mine = raw(path), {k: c for k, c in state.items() if not c.get('removed')}
        both = feed.keys() & mine.keys()
        allv = [(k, f, feed[k][f], mine[k].get(f)) for k in both for f in feed[k] if f != 'listed as' and f in mine[k] and feed[k][f] != mine[k][f] and not (f == 'version' and not feed[k][f])]
        blank = [x for x in allv if x[1] in ('support', 'project') and x[3] == '' and not x[2].startswith(('http://', 'https://'))]
        diff = [x for x in allv if x not in blank]
        only_feed, only_mine = sorted(feed.keys() - both), sorted(mine.keys() - both)
        vals = sum(len(feed[k]) - 1 for k in both)
        bad += len(diff) + len(only_feed) + len(only_mine)
        print(os.path.basename(path), 'apps', len(feed), 'same', len(both), 'only in feed', len(only_feed), 'only in history', len(only_mine), 'values', vals, 'different', len(diff), 'broken links left out', len(blank))
        for x in diff[:4] + only_feed[:3] + only_mine[:3]:
            print('    ', str(x)[:260])
    print('differences', bad)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()

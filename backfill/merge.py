#!/usr/bin/env python3
"""Stage 2: turn the monthly files of extract.py into the backdated changelog and the monthly numbers.

usage: merge.py EXTRACTED_DIR OUTDIR
Writes OUTDIR/changes/YYYY.jsonl, OUTDIR/metrics/YYYY.json, OUTDIR/coverage.json, OUTDIR/baseline.json and
OUTDIR/last.json (the catalog after the first and the last feed).

Rules, so that a broken feed never reads as a removal:
- A commit whose feed is missing, is not JSON, has no app list or lists less than half the apps of the last good one is a gap: skipped, listed.
- So is one with damaged addresses (build.wrong_addresses(): 2025-07-30 to 2025-08-03).
- An app that is absent is held back. It counts as removed only when every good feed over at least HOLD seconds (and at least two of them) lacks
  it; the event then carries the time of the first feed without it. A shorter absence is counted, not written.
- An absent app whose name and image (plugins: author) come back under another address within that time is a move.
- A field change that is taken back within that time is counted, not written; plugin versions are always written.
- A field that no app had before is a new field of the feed: its first values are a baseline, not changes."""
import collections, gzip, json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import build

HOLD = 86400


def ident(r):
    if r['kind'] == 'plugin':
        return 'plugin', r.get('author', '').lower(), r['name'].lower()
    return 'container', build._image(r.get('repository', '')), r['name'].lower()


def lines(src):
    for f in sorted(os.listdir(src)):
        if f.endswith('.jsonl.gz'):
            with gzip.open(os.path.join(src, f), 'rt') as fh:
                first = True
                for l in fh:
                    d = json.loads(l)
                    d['fresh'] = first and 'bad' not in d  # the first good line of a month holds the whole feed
                    first = first and 'bad' in d
                    for r in d.get('set', {}).values():  # months extracted by an older extract.py still have the signed parts
                        if r.get('icon'):
                            r['icon'] = build.SIGNED.sub('', r['icon'])
                    yield d


class Merge:
    def __init__(self):
        self.cat, self.cur, self.held, self.events = {}, {}, {}, []
        self.metrics, self.fields, self.gaps, self.days, self.short = {}, {}, [], {}, collections.Counter()
        self.prev_t, self.taken_back = None, collections.Counter()
        self.baseline, self.last_good, self.good, self.newfields = None, None, 0, {}

    def feed(self, d):
        t, c = d['t'], d['c']
        if 'bad' in d:
            self.gaps.append({'commit': c, 'time': t, 'why': d['bad']})
            return
        nxt = {} if d['fresh'] else dict(self.cur)
        for k in d['del']:
            nxt.pop(k, None)
        nxt.update(d['set'])
        self.cur = nxt
        listed = sum(1 for r in self.cat.values() if not r.get('removed'))
        if listed >= 500 and len(nxt) * 2 < listed:
            self.gaps.append({'commit': c, 'time': t, 'why': f'only {len(nxt)} of {listed} apps'})
            return
        if build.wrong_addresses(nxt):
            self.gaps.append({'commit': c, 'time': t, 'why': f'{build.wrong_addresses(nxt)} of {len(nxt)} addresses damaged'})
            return
        self.good += 1
        self.days.setdefault(time.strftime('%Y-%m-%d', time.gmtime(t)), 0)
        self.days[time.strftime('%Y-%m-%d', time.gmtime(t))] += 1
        self.last_good = (c, t, d.get('ft'))
        if 'm' in d:
            build.add_metrics(self.metrics.setdefault(time.strftime('%Y', time.gmtime(t)), {}), time.strftime('%Y-%m', time.gmtime(t)), t, d['m'])
        seen = {f for r in d['set'].values() for f, v in r.items() if v not in ('', [], False, None)}
        new = seen - self.fields.keys()
        for f in new:
            self.fields[f] = t
        if new and self.baseline:
            self.newfields.update({f: {'time': t, 'commit': c} for f in new})
            for k, r in nxt.items():      # the whole feed got the field: take it over without an event
                if k in self.cat:
                    for f in new & r.keys():
                        self.cat[k][f] = r[f]
        # hold back the absent
        absent = [k for k, r in self.cat.items() if not r.get('removed') and k not in nxt]
        fresh = {ident(r) for k, r in nxt.items() if k not in self.cat}
        eff = dict(nxt)
        for k in absent:
            h = self.held.setdefault(k, {'t': t, 'c': c, 'n': 0, 'seen': self.prev_t})
            h['n'] += 1
            r = self.cat[k]
            if ident(r) in fresh or (t - h['t'] >= HOLD and h['n'] >= 2):
                continue
            eff[k] = r
        for k in [k for k in self.held if k in nxt]:
            self.short['absences'] += 1
            self.short[time.strftime('%Y', time.gmtime(t))] += 1
            del self.held[k]
        # only the apps this feed changed: the rest would give no event
        touched = d['set'].keys() | set(absent) | {k for k in eff if k not in self.cat or self.cat[k].get('removed')}
        ls = {k: self.held[k]['seen'] for k in absent}
        part = {k: self.cat.pop(k) for k in touched if k in self.cat}
        ev = build.update_catalog(part, {k: (eff[k] if '_first' in eff[k] else {**eff[k], '_first': 0}) for k in touched if k in eff}, t)
        self.cat.update(part)
        self.prev_t = t
        if self.baseline is None:
            self.baseline = {'commit': c, 'time': t, 'apps': len(nxt)}
            self.first = {'commit': c, 'time': t, 'apps': json.loads(json.dumps(self.cat))}
            return
        for e in ev:
            at, by = t, c
            if e['event'] == 'removed':
                h = self.held.pop(e['key'])
                at, by = h['t'], h['c']
                e['last_seen'] = self.cat[e['key']]['last_seen'] = ls[e['key']]
            elif e['event'] == 'moved':
                self.held.pop(e['from'], None)
            self.events.append({'date': time.strftime('%Y-%m-%d', time.gmtime(at)), 'time': at, **e, 'source': by, 'backfilled': True})

    def finish(self):
        for k, c in self.cat.items():
            if not c.get('removed'):
                c['last_seen'] = self.held[k]['seen'] if k in self.held else self.prev_t
        self.events.sort(key=lambda e: e['time'])
        self.undone()
        return self.events

    def undone(self):
        """Drops a field change that was taken back within HOLD seconds, and counts it. A plugin version is always kept."""
        last = {}
        for e in self.events:
            if e['event'] != 'changed':
                last = {k: v for k, v in last.items() if k[0] not in (e['key'], e.get('from'))} if e['event'] == 'moved' else last
                continue
            for f in list(e['changes']):
                if f == 'version':
                    continue
                stack = last.setdefault((e['key'], f), [])
                if stack and e['time'] - stack[-1]['time'] < HOLD and stack[-1]['changes'][f] == e['changes'][f][::-1]:
                    del stack.pop()['changes'][f], e['changes'][f]
                    self.taken_back[f] += 1
                else:
                    stack.append(e)
        self.events = [e for e in self.events if e['event'] != 'changed' or e['changes']]


def main():
    src, out = sys.argv[1:3]
    for d in ('changes', 'metrics'):
        os.makedirs(os.path.join(out, d), exist_ok=True)
    m = Merge()
    for d in lines(src):
        m.feed(d)
    by = {}
    for e in m.finish():
        by.setdefault(e['date'][:4], []).append(build.dumps_safe(e))
    for y, ls in by.items():
        open(os.path.join(out, 'changes', y + '.jsonl'), 'w').write('\n'.join(ls) + '\n')
    for y, doc in m.metrics.items():
        open(os.path.join(out, 'metrics', y + '.json'), 'w').write(build.dumps_safe(doc))
    json.dump({'baseline': m.baseline, 'last': m.last_good, 'good_feeds': m.good, 'gaps': m.gaps, 'days': m.days, 'short_absences': m.short, 'taken_back_within_a_day': m.taken_back,
               'new_fields': m.newfields, 'still_absent': m.held}, open(os.path.join(out, 'coverage.json'), 'w'), indent=1)
    json.dump(m.cat, open(os.path.join(out, 'last.json'), 'w'))
    json.dump(m.first, open(os.path.join(out, 'baseline.json'), 'w'))
    print(len(m.events), collections.Counter(e['event'] for e in m.events), 'gaps', len(m.gaps), 'short', m.short['absences'], 'new fields', list(m.newfields))


if __name__ == '__main__':
    main()

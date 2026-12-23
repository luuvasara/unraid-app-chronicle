#!/usr/bin/env python3
"""Writes the statistics page and the README graph from the files the daily build keeps. No network, no libraries.

usage: stats.py [--state DIR] [--changes DIR] [--metrics DIR] [--history DIR] [--out DIR]
Writes OUT/stats.html, OUT/apps-light.svg and OUT/apps-dark.svg: all three, or none when something fails (exit code 1), so the
page of an earlier day stays as it is. A metrics file that cannot be read is a gap in one graph and a warning, not a failure."""
import argparse, base64, bisect, collections, datetime, hashlib, html, json, os, re, time

DAY = 86400
KINDS = (('container', 'containers'), ('plugin', 'plugins'))
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
AGES = ((30, 'under 30 days'), (180, '30 to 180 days'), (365, '180 days to 1 year'), (730, '1 to 2 years'), (1095, '2 to 3 years'), (None, 'over 3 years'))
HUB = ('docker.io', 'index.docker.io', 'registry-1.docker.io', 'registry.hub.docker.com', 'hub.docker.com')
REGISTRIES = (('hub', 'Docker Hub'), ('ghcr', 'ghcr.io'), ('other', 'other registries'))
FILLED = (('support', 'support address'), ('project', 'project address'), ('icon', 'icon'), ('categories', 'category'), ('license', 'license'))
FIRST_BRANCH, NOT_RELEASED = (6, 9), (6, 13)  # older Unraid branches are not in the graph; 6.13 was released as 7.0


def esc(s, n=90):
    """Text for HTML and SVG. Everything that comes from the catalog goes through here."""
    s = str(s)
    return html.escape(s if len(s) <= n else s[:n - 1] + '…', quote=True)


def day(t):
    return time.strftime('%Y-%m-%d', time.gmtime(t))


def nice_day(d):
    y, m, dd = d.split('-')
    return f'{int(dd)} {MONTHS[int(m) - 1]} {y}'


def nice_month(m):
    return f'{MONTHS[int(m[5:]) - 1]} {m[:4]}'


def months_between(a, b):
    y, m, out = int(a[:4]), int(a[5:7]), []
    while f'{y}-{m:02d}' <= b:
        out.append(f'{y}-{m:02d}')
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def registry(c):
    first = c.get('repository', '').lower().split('/')[0] if '/' in c.get('repository', '') else ''
    if not re.search(r'[.:]|^localhost$', first) or first in HUB:
        return 'hub'
    return 'ghcr' if first == 'ghcr.io' else 'other'


def usable(c):
    return 'Deprecated' not in c.get('flags', ()) and 'Blacklist' not in c.get('flags', ())


def branch(v):
    """(major, minor) of an Unraid version, None when it has none. `6.12` and `6.12.4` are the same branch."""
    m = re.match(r'(\d{1,2})(?:\.(\d{1,3}))?', v or '')
    return (int(m[1]), int(m[2] or 0)) if m else None


# --- numbers

def load(folder, name):
    with open(os.path.join(folder, name), encoding='utf8') as fh:
        return json.load(fh)


def read_changes(folder):
    out = []
    for f in sorted(os.listdir(folder)):
        if f.endswith('.jsonl'):
            with open(os.path.join(folder, f), encoding='utf8') as fh:
                out += [json.loads(l) for l in fh if l.strip()]
    return sorted(out, key=lambda e: e['time'])


def read_metrics(folder):
    """{month: (time of the feed, {key: time of the last image update})}. A file that cannot be read leaves its months out."""
    out = {}
    for f in sorted(os.listdir(folder)):
        if f.endswith('.json'):
            try:
                doc = load(folder, f)
                for i, (m, t) in enumerate(doc['months']):
                    out[m] = t, {k: v[i][2] for k, v in doc['apps'].items() if len(v) > i and v[i] and len(v[i]) > 2 and v[i][2]}
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                print(f'::warning::statistics: {f} cannot be read ({type(e).__name__}), its months are gaps', flush=True)
    return out


def walk_back(apps, events, times):
    """The catalog at each of `times`: today's catalog with the changelog undone, newest entry first. Yields (time, listed apps)."""
    apps = {k: dict(c) for k, c in apps.items()}
    left, moved = list(events), {}
    for t in sorted(times, reverse=True):
        while left and left[-1]['time'] > t:
            e = left.pop()
            k, what = e['key'], e['event']
            if k not in apps and k in moved:  # an entry written under the new address just before the move
                k = moved[k]
            c = apps.setdefault(k, {'kind': e['kind'], 'name': e.get('name', ''), 'removed': True})
            for f, (old, _) in e.get('changes', {}).items():
                c[f] = old
            if what in ('added', 'returned'):
                c['removed'] = True
            elif what == 'removed':
                c.pop('removed', None)
            elif what == 'moved':
                apps[e['from']], moved[k] = apps.pop(k), e['from']
        yield t, {k: c for k, c in apps.items() if not c.get('removed')}


def ages(seconds):
    n = collections.Counter(bisect.bisect_right([d for d, _ in AGES[:-1]], s / DAY) for s in seconds)
    return [(name, n[i]) for i, (_, name) in enumerate(AGES)]


def numbers(state, changes, metrics, history):
    cat, base, days = load(state, 'catalog.json'), load(history, 'baseline.json'), load(history, 'coverage.json')['days']
    gone, ev, now = load(history, 'removed.json')['apps'], read_changes(changes), cat['updated']
    s = {'now': now, 'first': min(days), 'events': len(ev)}
    one = datetime.date.fromisoformat
    span = [str(one(s['first']) + datetime.timedelta(i)) for i in range((one(max(day(now), max(days))) - one(s['first'])).days + 1)]
    s['days'], s['days_with'] = len(span), sum(1 for d in span if days.get(d))
    s['months'] = months_between(span[0][:7], span[-1][:7])
    lost, seen = collections.Counter(d[:7] for d in span if not days.get(d)), {d[:7] for d in span if days.get(d)}
    s['missing'] = [(m, lost[m]) for m in s['months']]

    # today
    listed = {k: [c for c in cat['apps'].values() if c['kind'] == k and not c.get('removed')] for k, _ in KINDS}
    s['total'] = {k: len(v) for k, v in listed.items()}
    s['gone'] = len(gone) + sum(1 for c in cat['apps'].values() if c.get('removed'))
    since = [c['version_since'] for c in listed['plugin'] if c.get('version_since')]
    s['plugin_age'], s['plugin_undated'] = ages(now - t for t in since), len(listed['plugin']) - len(since)
    boxes = [c for c in listed['container'] if usable(c)]
    hub = [c for c in boxes if registry(c) == 'hub']
    pushed = [c['pushed'] for c in hub if c.get('pushed')]
    s['image_age'], s['image_all'], s['image_hub'], s['image_undated'] = ages(now - t for t in pushed), len(boxes), len(hub), len(hub) - len(pushed)
    s['filled'] = [(label, *(round(100 * sum(1 for c in listed[k] if c.get(f)) / max(1, len(listed[k]))) for k, _ in KINDS)) for f, label in FILLED]
    plugins = [(branch(c.get('min_ver')) or (0, 0), branch(c.get('max_ver')) or (99, 0)) for c in listed['plugin'] if usable(c)]
    s['branch_all'] = len(plugins)
    s['branches'] = [(f'{b[0]}.{b[1]}', sum(1 for lo, hi in plugins if lo <= b <= hi)) for b in sorted({lo for lo, _ in plugins if lo >= FIRST_BRANCH and lo != NOT_RELEASED})]

    # earlier: the changelog undone from today's catalog
    ends = {m: min(now, int(datetime.datetime(int(m[:4]) + (m[5:] == '12'), int(m[5:]) % 12 + 1, 1, tzinfo=datetime.timezone.utc).timestamp()) - 1) for m in s['months']}
    per_month = read_metrics(metrics)
    count, old, start = {}, {}, base['time']
    for t, apps in walk_back({**gone, **cat['apps']}, ev, {*ends.values(), *(t for t, _ in per_month.values()), start}):
        for m in [m for m in seen if ends[m] == t]:
            count[m] = collections.Counter(c['kind'] for c in apps.values()) + collections.Counter(registry(c) for c in apps.values() if c['kind'] == 'container')
        for m, (when, push) in per_month.items():
            if when == t:
                d = [t - push[k] for k, c in apps.items() if k in push and c['kind'] == 'container' and usable(c) and registry(c) == 'hub']
                if len(d) >= 100:
                    old[m] = round(100 * sum(1 for a in d if a > 365 * DAY) / len(d), 1), len(d)
        if t == start and len(apps) != len(base['apps']):
            print(f'::warning::statistics: the changelog leads back to {len(apps)} apps in the first feed, the first catalog has {len(base["apps"])}', flush=True)
    s['listed'] = {k: [(m, count[m][k] if m in count else None) for m in s['months']] for k, _ in KINDS + REGISTRIES}
    s['old_images'] = [(m, *old.get(m, (None, None))) for m in s['months'] if old and m >= min(old)]  # the feed gave no date before

    years = sorted({m[:4] for m in s['months']})
    per = collections.Counter((day(e['time'])[:4], e['event']) for e in ev)
    s['added'] = [(y, per[y, 'added'], per[y, 'removed']) for y in years]
    ver = collections.Counter(day(e['time'])[:4] for e in ev if e['kind'] == 'plugin' and (e.get('changes', {}).get('version') or [''])[0])
    s['versions'] = [(y, ver[y]) for y in years]
    s['latest'] = [e for e in reversed(ev) if e['event'] in ('added', 'returned') or e['event'] == 'changed' and {'version', 'repository'} & e['changes'].keys()][:12]
    return s


# --- drawing: every graph is drawn for a wide and for a narrow screen, so its text keeps its size

def segments(vals):
    """Runs of values without a gap: [[(index, value), ...], ...]."""
    out, run = [], []
    for i, v in enumerate(vals):
        if v is None:
            run = []
        else:
            if not run:
                out.append(run)
            run.append((i, v))
    return out


def top_of(v):
    """A round axis maximum at or over v."""
    p = 10 ** (len(str(int(v))) - 1)
    return next(int(p * f) for f in (1, 2, 3, 4, 5, 6, 8, 10) if p * f >= v)


def lines(w, h, series, months, unit='', css=lambda i: f'class="l{i}"', dot=lambda i: f'class="s{i}"', hover=True):
    """series: [(name, [value or None, ...])]. One y axis from zero. A gap breaks the line."""
    left, right, top = 46, 112 if w > 500 else 48, 14
    peak = top_of(max([v for _, s in series for v in s if v is not None] or [1]) or 1)
    X = lambda i: left + i * (w - left - right) / max(1, len(months) - 1)
    Y = lambda v: top + h - v / peak * h
    o = []
    for g in (0, peak / 2, peak):
        o.append(f'<line x1="{left}" x2="{w - right}" y1="{Y(g):.1f}" y2="{Y(g):.1f}" class="{"gr" if g else "ax"}"/>'
                 f'<text x="{left - 6}" y="{Y(g) + 4:.1f}" text-anchor="end">{g:,.0f}{unit}</text>')
    for i, m in enumerate(months):
        if m.endswith('-01'):
            o.append(f'<text x="{X(i):.1f}" y="{top + h + 20}" text-anchor="middle">{m[:4]}</text>')
    for n, (name, vals) in enumerate(series, 1):
        for run in segments(vals):
            if len(run) == 1:
                o.append(f'<circle cx="{X(run[0][0]):.1f}" cy="{Y(run[0][1]):.1f}" r="2" {dot(n)}/>')
            else:
                o.append(f'<path fill="none" d="M{"L".join(f"{X(i):.1f} {Y(v):.1f}" for i, v in run)}" {css(n)}/>')
        i, v = next(((i, v) for i, v in reversed(list(enumerate(vals))) if v is not None), (0, None))
        if v is not None:
            o.append(f'<circle cx="{X(i):.1f}" cy="{Y(v):.1f}" r="4" {dot(n)}/><text x="{X(i) + 9:.1f}" y="{Y(v) + 4:.1f}" class="v">{v:,}{unit}</text>')
            if w > 500 and len(series) > 1:
                o.append(f'<text x="{X(i) + 9:.1f}" y="{Y(v) + 18:.1f}">{esc(name)}</text>')
    if hover:
        step = (w - left - right) / max(1, len(months) - 1)
        for i, m in enumerate(months):
            vals = [f'{v[i]:,}{unit} {name}' for name, v in series if v[i] is not None]
            o.append(f'<rect class="hit" x="{X(i) - step / 2:.1f}" y="{top}" width="{step:.1f}" height="{h}" data-t="{esc(nice_month(m) + ": " + (", ".join(vals) or "no data"), 200)}"/>')
    return o, top + h + 28


def bars(w, h, rows, names):
    """rows: [(label, value, ...)], one bar per name."""
    left, top = 4, 18
    peak = max([v for r in rows for v in r[1:]] + [1])
    group = (w - left) / max(1, len(rows))
    bw = min(34, (group - 6) / len(names) - 2)
    o = [f'<line x1="{left}" x2="{w}" y1="{top + h}" y2="{top + h}" class="ax"/>']
    for i, (label, *vals) in enumerate(rows):
        x0 = left + group * i + (group - len(names) * (bw + 2)) / 2
        o.append(f'<text x="{left + group * (i + .5):.1f}" y="{top + h + 18}" text-anchor="middle">{esc(label)}</text>')
        for j, v in enumerate(vals):
            H, x = v / peak * (h - 6), x0 + j * (bw + 2)
            r = min(4, H)
            if v:
                o.append(f'<path class="s{j + 1}" d="M{x:.1f} {top + h}v-{H - r:.1f}q0 -{r:.1f} {r:.1f} -{r:.1f}h{bw - 2 * r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}v{H - r:.1f}z" data-t="{esc(f"{label}: {v:,} {names[j]}")}"/>')
            o.append(f'<text class="v{" sm" if w < 500 and len(names) > 1 else ""}" x="{x + bw / 2:.1f}" y="{top + h - H - 5:.1f}" text-anchor="middle">{v:,}</text>')
    return o, top + h + 26


def hbars(w, rows, names, unit='', peak=0):
    left, right, bh = 128, 52, 20 if len(names) == 1 else 13
    peak = peak or max([v for r in rows for v in r[1:]] + [1])
    o, y = [], 4
    for label, *vals in rows:
        o.append(f'<text x="{left - 8}" y="{y + (bh + 1) * len(vals) / 2 + 4:.1f}" text-anchor="end">{esc(label)}</text>')
        for j, v in enumerate(vals):
            L = v / peak * (w - left - right)
            r = min(4, L)
            if v:
                o.append(f'<path class="s{j + 1}" d="M{left} {y}h{L - r:.1f}q{r:.1f} 0 {r:.1f} {r:.1f}v{bh - 2 * r:.1f}q0 {r:.1f} -{r:.1f} {r:.1f}h-{L - r:.1f}z" data-t="{esc(f"{label}: {v:,}{unit} {names[j]}")}"/>')
            o.append(f'<text class="v" x="{left + L + 7:.1f}" y="{y + bh / 2 + 4:.1f}">{v:,}{unit}</text>')
            y += bh + 1
        y += 10
    return o, y - 4


def columns(w, h, rows, name):
    """Many thin columns with the years below. Nothing is drawn for 0."""
    top, step = 18, w / len(rows)
    peak = max([v for _, v in rows] + [1])
    o = [f'<line x1="0" x2="{w}" y1="{top + h}" y2="{top + h}" class="ax"/>']
    for i, (m, v) in enumerate(rows):
        x, H = i * step, v / peak * h
        if m.endswith('-01'):
            o.append(f'<text x="{x:.1f}" y="{top + h + 18}">{m[:4]}</text>')
        if v:
            o.append(f'<rect class="s1" x="{x:.1f}" y="{top + h - H:.1f}" width="{max(2, step - 2):.1f}" height="{H:.1f}" rx="1.5" data-t="{esc(f"{nice_month(m)}: {v} {name}")}"/>')
            if v == peak:
                o.append(f'<text class="v" x="{x + step / 2:.1f}" y="{top + h - H - 5:.1f}" text-anchor="middle">{v}</text>')
    return o, top + h + 26


def figure(title, draw, label, source, head, rows, legend=(), note=''):
    svgs = ''
    for w, cls in ((860, 'wide'), (340, 'narrow')):
        o, h = draw(w)
        svgs += f'<svg class="{cls}" viewBox="0 0 {w} {h:.0f}" role="img" aria-label="{esc(label, 500)}">{"".join(o)}</svg>'
    leg = '<p class="legend">' + ''.join(f'<span><i class="k{i}"></i>{esc(n)}</span>' for i, n in enumerate(legend, 1)) + '</p>' if legend else ''
    cell = lambda v: 'no data' if v is None else f'{v:,}' if isinstance(v, (int, float)) else esc(v)
    body = ''.join('<tr><th scope="row">' + cell(r[0]) + '</th>' + ''.join(f'<td>{cell(v)}</td>' for v in r[1:]) + '</tr>' for r in rows)
    return (f'<section><h2>{esc(title)}</h2>{leg}<figure>{svgs}<figcaption>{note}{" " if note else ""}{source}</figcaption></figure>'
            f'<details><summary>Show as a table<span class="vh">: {esc(title)}</span></summary><table><thead><tr>{"".join(f"<th scope=col>{esc(x)}</th>" for x in head)}</tr></thead><tbody>{body}</tbody></table></details></section>')


def what(e):
    """One changelog entry in words, as HTML."""
    ch = e.get('changes', {})
    if e['event'] == 'changed':
        return f'version {esc(ch["version"][0] or "unknown", 40)} to {esc(ch["version"][1], 40)}' if 'version' in ch else f'image {esc(ch["repository"][1], 80)}'
    if e['event'] == 'added':
        return 'added' + (f', version {esc(e["version"], 40)}' if e.get('version') else '')
    return 'listed again'


CSS = ''':root{color-scheme:light dark;--bg:#fff;--card:#f5f5f5;--fg:#191919;--mute:#5e5e5e;--rule:#e2e2e2;--c1:#257de0;--c2:#f47230;--c3:#00b894}
@media(prefers-color-scheme:dark){:root{--bg:#191919;--card:#242424;--fg:#efefef;--mute:#a8a8a8;--rule:#383838;--c1:#338ced;--c2:#e76624;--c3:#00a888}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{max-width:900px;margin:0 auto;padding:32px 20px 64px}a{color:inherit;text-underline-offset:3px}h1{font-size:28px;line-height:1.2;margin:0 0 8px}h2{font-size:19px;line-height:1.3;margin:0 0 12px}
section{margin-top:48px}.lead,figcaption,.legend,summary{color:var(--mute)}.lead{margin:0}figure{margin:0}figcaption{font-size:14px;margin-top:8px}
dl{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:28px 0 0}dl div{background:var(--card);border-radius:6px;padding:12px 14px;display:flex;flex-direction:column-reverse;justify-content:flex-end}dt{font-size:14px;line-height:1.35;color:var(--mute)}dd{margin:0;font-size:24px;font-weight:600}
svg{width:100%;height:auto;display:block}svg text{font:12px system-ui,sans-serif;fill:var(--mute)}svg .v{fill:var(--fg);font-weight:600}svg .sm{font-size:9px}
.narrow{display:none}@media(max-width:600px){.wide{display:none}.narrow{display:block}dl{grid-template-columns:repeat(2,1fr)}}
.ax{stroke:var(--mute)}.gr{stroke:var(--rule)}.l1,.l2,.l3{stroke-width:2;stroke-linejoin:round}.l1{stroke:var(--c1)}.l2{stroke:var(--c2)}.l3{stroke:var(--c3)}.s1{fill:var(--c1)}.s2{fill:var(--c2)}.s3{fill:var(--c3)}.hit{fill:transparent}.hit:hover{fill:var(--mute);fill-opacity:.18}
.legend{margin:0 0 8px;font-size:14px}.legend span{margin-right:18px;display:inline-block}.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}.k1{background:var(--c1)}.k2{background:var(--c2)}.k3{background:var(--c3)}
summary{cursor:pointer;font-size:14px;padding:8px 0}:focus-visible{outline:2px solid var(--c1);outline-offset:2px}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;font-weight:400;padding:6px 12px 6px 0;border-bottom:1px solid var(--rule);vertical-align:top;overflow-wrap:anywhere}thead th{color:var(--mute)}.day{white-space:nowrap}section table+.lead{font-size:14px;margin-top:8px}
.vh{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
#tip{position:fixed;display:none;pointer-events:none;background:var(--fg);color:var(--bg);font-size:13px;padding:4px 9px;border-radius:4px;max-width:90vw}'''
JS = '''const t=document.getElementById('tip');document.addEventListener('pointermove',e=>{const d=e.target.dataset&&e.target.dataset.t;t.style.display=d?'block':'none';if(d){t.textContent=d;t.style.left=Math.max(6,Math.min(innerWidth-t.offsetWidth-6,e.clientX-t.offsetWidth/2))+'px';t.style.top=Math.max(4,e.clientY-40)+'px'}});'''


def page(s):
    upd, first, now = nice_day(day(s['now'])), nice_day(s['first']), s['total']
    src = lambda f: f'Source: <code>{f}</code>, catalog of {upd}.'
    say = lambda rows, unit='': ', '.join(f'{r[0]}: {r[1]:,}{unit}' for r in rows)
    partial = f'{s["first"][:4]} starts on {first}, {upd[-4:]} runs to {upd}.'
    tiles = [('containers listed', now['container']), ('plugins listed', now['plugin']), ('entries that left the catalog', s['gone']), ('changes recorded', s['events']),
             ('plugin version changes', sum(v for _, v in s['versions'])), (f'of {s["days"]:,} days have a feed', s['days_with'])]
    out = [f'<header><h1>Unraid App Chronicle: statistics</h1><p class="lead">What the Unraid app catalog has listed since {first}, written by the daily build from the catalog of {upd}. '
           '<a href="https://github.com/luuvasara/unraid-app-chronicle">Repository and data</a></p></header>',
           '<dl>' + ''.join(f'<div><dt>{esc(n)}</dt><dd>{v:,}</dd></div>' for n, v in tiles) + '</dl>']
    vals = lambda k: [v for _, v in s['listed'][k]]
    for k, name in KINDS:
        got = [v for v in vals(k) if v is not None] or [0]
        out.append(figure(f'{name.capitalize()} listed, by month', lambda w, k=k, n=name: lines(w, 170, [(n, vals(k))], s['months']), f'Line chart of {name} listed at the end of each month, from {got[0]:,} to {got[-1]:,}.',
                          src('state/catalog.json, changes/'), ['Month', name.capitalize()], [(nice_month(m), v) for m, v in s['listed'][k]]))
    reg = [(name, vals(k)) for k, name in REGISTRIES]
    out += [
        figure('Added to and removed from the catalog, by year', lambda w: bars(w, 170, s['added'], ['added', 'removed']), 'Bar chart. ' + ', '.join(f'{y}: {a:,} added, {r:,} removed' for y, a, r in s['added']),
               src('changes/'), ['Year', 'Added', 'Removed'], s['added'], ['added', 'removed'], partial + ' An app that comes back under another name and address counts as removed and added.'),
        figure('Where container images are hosted, by month', lambda w: lines(w, 190, reg, s['months']), 'Line chart of listed containers by image registry, latest: ' + ', '.join(f'{n} {next((x for x in reversed(v) if x is not None), 0):,}' for n, v in reg),
               src('state/catalog.json, changes/'), ['Month'] + [n for n, _ in reg], [(nice_month(m), *(v[i] for _, v in reg)) for i, m in enumerate(s['months'])], [n for n, _ in reg],
               'Read from the image address in the template. Other registries are, for example, lscr.io and quay.io.'),
        figure('Plugins that allow each Unraid branch', lambda w: bars(w, 150, s['branches'], ['plugins']), 'Bar chart. ' + say(s['branches']), src('state/catalog.json'), ['Unraid branch', 'Plugins'], s['branches'],
               note=f'Of {s["branch_all"]:,} listed plugins, those whose minimum and maximum version leave room for at least one release of the branch. A plugin without a limit counts for every branch. Deprecated and blacklisted plugins are left out.'),
        figure('What listed entries fill in', lambda w: hbars(w, s['filled'], ['of containers', 'of plugins'], '%', 100), 'Bar chart. ' + ', '.join(f'{l}: {a}% of containers, {b}% of plugins' for l, a, b in s['filled']), src('state/catalog.json'),
               ['Field', 'Containers, %', 'Plugins, %'], s['filled'], ['containers', 'plugins'], 'Share of listed entries whose template gives the field.'),
        figure('Plugin version changes, by year', lambda w: bars(w, 150, s['versions'], ['version changes']), 'Bar chart. ' + say(s['versions']), src('changes/'), ['Year', 'Version changes'], s['versions'], note=partial),
        figure('Age of the current version of listed plugins', lambda w: hbars(w, s['plugin_age'], ['plugins']), 'Bar chart. ' + say(s['plugin_age']), src('state/catalog.json'), ['Age', 'Plugins'], s['plugin_age'],
               note=f'Counted from the first feed that showed the version, at the earliest {first}. Plugins without a date: {s["plugin_undated"]:,} of {now["plugin"]:,}.'),
        figure('Last update of Docker Hub images', lambda w: hbars(w, s['image_age'], ['containers']), 'Bar chart. ' + say(s['image_age']), src('state/catalog.json'), ['Age', 'Containers'], s['image_age'],
               note=f'Listed containers with an image on Docker Hub: {s["image_hub"]:,}. Without a date in the feed: {s["image_undated"]:,}. Containers with an image elsewhere, left out: {s["image_all"] - s["image_hub"]:,}. The feed reads its dates from Docker Hub, '
                    'so a date for an image hosted elsewhere can belong to another image of the same name. Deprecated and blacklisted entries are left out too.')]
    old = s['old_images']
    if old:
        got = [v for _, v, _ in old if v is not None]
        out.append(figure('Docker Hub images last updated over a year before, by month', lambda w: lines(w, 150, [('of images', [v for _, v, _ in old])], [m for m, _, _ in old], '%'),
                          f'Line chart of the share of dated Docker Hub images last updated over a year before, from {got[0]}% to {got[-1]}%.', src('metrics/, changes/'), ['Month', 'Share, %', 'Containers with a date'],
                          [(nice_month(m), v, n) for m, v, n in old], note='Same selection as above, at the first feed of each month. A month without numbers is a gap in the line.'))
    out.append(figure('Days without a feed, by month', lambda w: columns(w, 80, s['missing'], 'days without a feed'), f'Column chart. {s["days"] - s["days_with"]:,} of {s["days"]:,} days have no usable feed.',
                      src('history/coverage.json'), ['Month', 'Days without a feed'], [(nice_month(m), v) for m, v in s['missing']], note='A change in such a time carries the date of the next feed.'))
    rows = ''.join(f'<tr><td class="day">{day(e["time"])}</td><td>{esc(e.get("name", ""))}</td><td>{what(e)}</td></tr>' for e in s['latest'])
    out.append(f'<section><h2>Latest additions, plugin versions and images</h2><table><thead><tr><th scope="col">Date</th><th scope="col">App</th><th scope="col">Change</th></tr></thead><tbody>{rows}</tbody></table><p class="lead">{src("changes/")}</p></section>')
    csp = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'sha256-" + base64.b64encode(hashlib.sha256(JS.encode()).digest()).decode() + "'"
    return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{csp}"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Unraid App Chronicle: statistics</title><link rel="icon" href="data:,"><style>{CSS}</style></head><body><main>' + '\n'.join(out) + f'</main><div id="tip" aria-hidden="true"></div><script>{JS}</script></body></html>\n')


def readme_svg(s, dark):
    c = dict(fg='#efefef', mute='#a8a8a8', rule='#383838', l=('#338ced', '#e76624')) if dark else dict(fg='#191919', mute='#5e5e5e', rule='#e2e2e2', l=('#257de0', '#f47230'))
    o, h = lines(680, 200, [(name, [v for _, v in s['listed'][k]]) for k, name in KINDS], s['months'], css=lambda i: f'stroke="{c["l"][i - 1]}" stroke-width="2"', dot=lambda i: f'fill="{c["l"][i - 1]}"', hover=False)
    upd = nice_day(day(s['now']))
    text = f'Apps listed in the Unraid catalog by month, {nice_day(s["first"])} to {upd}: now {s["total"]["container"]:,} containers and {s["total"]["plugin"]:,} plugins.'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 {h + 30}" width="680" height="{h + 30}" role="img" aria-labelledby="t"><title id="t">{esc(text, 300)}</title>'
            f'<style>text{{font:12px system-ui,-apple-system,sans-serif;fill:{c["mute"]}}}.v,.h{{fill:{c["fg"]};font-weight:600}}.h{{font-size:14px}}.ax{{stroke:{c["mute"]}}}.gr{{stroke:{c["rule"]}}}</style>'
            f'<text class="h" x="0" y="16">Apps listed, by month</text><text x="680" y="16" text-anchor="end">catalog of {upd}</text><g transform="translate(0 30)">{"".join(o)}</g></svg>\n')


def main():
    ap = argparse.ArgumentParser()
    for d in ('state', 'changes', 'metrics', 'history'):
        ap.add_argument('--' + d, default=d)
    ap.add_argument('--out', default='stats')
    a = ap.parse_args()
    s = numbers(a.state, a.changes, a.metrics, a.history)
    files = {'stats.html': page(s), 'apps-light.svg': readme_svg(s, False), 'apps-dark.svg': readme_svg(s, True)}
    os.makedirs(a.out, exist_ok=True)
    for f, text in files.items():
        with open(os.path.join(a.out, f + '.tmp'), 'w', encoding='utf8', errors='replace') as fh:
            fh.write(text)
    for f in files:
        os.replace(os.path.join(a.out, f + '.tmp'), os.path.join(a.out, f))
    print(json.dumps({k: v for k, v in s.items() if k not in ('latest', 'listed', 'months', 'missing', 'old_images')}))


if __name__ == '__main__':
    main()

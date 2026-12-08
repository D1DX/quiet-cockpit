#!/usr/bin/env python3
"""The server's page and its exception lines, from the facts of collect.py and the "server" part of the project's
settings file.

  build.py --config <settings.json> --out <page.html> [--facts facts.json] [--via <ssh target>]

One self-contained HTML page in the project cockpit's look: what runs, each program's version and state, the channels,
disk and memory, the daily copies, the sign-in and certificate expiry, for the parts the facts hold. Prints one line per
exception and nothing else: a source not read, a container or channel down or unhealthy, a threshold breached, an expiry
near, a heartbeat stale (the facts older than thresholds.heartbeat_max_age_s). Exit 0 no exception, 1 exceptions,
2 usage or config error. Without --facts it runs collect.py first (read-only). Writes only --out.
"""
import argparse, datetime as dt, fnmatch, html, json, os, re, sys
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
LOOK = os.path.join(os.path.dirname(HERE), 'look.json')
TEMPLATE = os.path.join(os.path.dirname(HERE), 'template.html')
THRESHOLDS = ('mem_warn', 'mem_bad', 'disk_warn', 'disk_bad', 'backup_max_age_s', 'signin_min_left_s', 'cert_min_left_s',
              'heartbeat_max_age_s')
e = lambda s: html.escape('' if s is None else str(s))
TZ = NOW = X = None  # set by build(): the display zone, the clock, the exception lines


# ---- page
def when(ts):
    """A time in the display zone, with the date when it is not today."""
    t = ts.astimezone(TZ)
    return t.strftime('%H:%M') if t.date() == NOW.date() else t.strftime('%-d %b %H:%M')


def iso(s):
    """An ISO time, aware: Docker's nanoseconds cut to micro, the offset kept (Z is UTC; no offset is UTC)."""
    if not s:
        return None
    m = re.match(r'(.*?T[\d:]+)(\.\d+)?(Z|[+-][\d:]+)?$', s)
    if not m:
        raise ValueError('not an ISO time: ' + s[:40])
    t = dt.datetime.fromisoformat(m.group(1) + (m.group(2) or '')[:7] + ('+00:00' if m.group(3) in (None, 'Z') else m.group(3)))
    return t


def ago(sec):
    sec = int(sec)
    d, h, m = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    return f'{d}d {h}h' if d else (f'{h}h {m}m' if h else f'{m}m')


def gib(b):
    return f'{b / 2**30:.1f} GB'


def nr(why):
    return f'<p class="nr">not read ({e(why)})</p>'


def row(body, tag=''):
    return f'<div class="row">{body}{" <span class=tag>" + tag + "</span>" if tag else ""}</div>'


def section(i, title, q, inner):
    return f'<section><h2>{i}. {e(title)}</h2><p class="q">{e(q)}</p><div class="panel">{inner}</div></section>'


def image(img):
    name, _, tag = img.split('@')[0].rpartition(':')
    return (name or img), (tag or '—')


def s_signin(F, C):
    p, T, acct_want = F['signin'], C['thresholds'], C['gcloud']['account']
    if not p['ok']:
        return nr(p['why']), ('not read', 'danger')
    v = p['v']
    if not v['registered']:
        X.append(f'signin: the session key is not registered on {acct_want}')
        return row(f'<b class="danger">The session key is not registered</b> on {e(acct_want)}.'), ('no key', 'danger')
    left = iso(v['expires_at']).timestamp() - NOW.timestamp()
    exp = when(iso(v['expires_at']))
    cls = 'ok' if left > T['signin_min_left_s'] else ('warn' if left > 0 else 'danger')
    if left <= T['signin_min_left_s']:
        X.append(f'signin: the session key {"runs out in " + ago(left) if left > 0 else "ran out " + ago(-left) + " ago"}')
    txt = f'expires {exp} (in {ago(left)})' if left > 0 else f'ran out at {exp}'
    if v['account'] != acct_want:
        X.append(f'signin: signed in as {v["account"]}, not {acct_want}')
    acct = '' if v['account'] == acct_want else f' <span class="danger">signed in as {e(v["account"])}, not {e(acct_want)}</span>'
    return (row(f'<b class="{cls}">Open</b> · signed in as {e(v["account"])}{acct}', 'the session key on the account: ' + e(txt))
            + row('This page never renews the sign-in.')), ('open' if left > 0 else 'expired', cls)


def s_certs(F, C):
    p = F['certs']
    if not p['ok']:
        return nr(p['why']), ('not read', 'danger')
    out, bad = [], 0
    own = {c['name']: c.get('min_left_s') for c in C.get('read', {}).get('certs', [])}  # a cert's own limit, e.g. a short-lived ssh one
    for c in p['v']:
        left = iso(c['expires_at']).timestamp() - NOW.timestamp()
        soon = left <= (own.get(c['name']) or C['thresholds']['cert_min_left_s'])
        if soon:
            bad += 1
            X.append(f'certs: {c["name"]} {"expires in " + ago(left) if left > 0 else "expired " + ago(-left) + " ago"}')
        out.append(row(f'<b>{e(c["name"])}</b>', f'<span class="{"danger" if soon else "ok"}">expires {when(iso(c["expires_at"]))} (in {ago(left)})</span>'
                       if left > 0 else '<span class="danger">expired</span>'))
    return ''.join(out), (f'{len(p["v"]) - bad}/{len(p["v"])} valid', 'danger' if bad else 'ok')


def s_held(F, C):
    p = F['held']
    if not p['ok']:
        return nr(p['why']), ('not read', 'danger')
    out, bad = [], 0
    limit = {h['name']: h['max_age_s'] for h in C['read']['held']}
    for h in p['v']:
        for x in h['paths']:
            over = x['age_s'] > limit[h['name']]
            if over:
                bad += 1
                X.append(f'held: {h["name"]}: {x["path"]} held {ago(x["age_s"])}, over {ago(limit[h["name"]])}')
            out.append(row(f'<b>{e(h["name"])}</b> {e(x["path"])}', f'<span class="{"danger" if over else "ok"}">held {ago(x["age_s"])}</span>'))
        if not h['paths']:
            out.append(row(f'<b>{e(h["name"])}</b>', '<span class="ok">none held</span>'))
    return ''.join(out), (f'{bad} over limit' if bad else 'none stuck', 'danger' if bad else 'ok')


def s_probes(F, C):
    p = F['probes']
    if not p['ok']:
        return nr(p['why']), ('not read', 'danger')
    out, bad = [], 0
    expect = {pr['name']: pr.get('expect', [200]) for pr in C['read']['probes']}
    for pr in p['v']:
        good = pr['status'] in expect[pr['name']]
        if not good:
            bad += 1
            X.append(f'probes: {pr["name"]} ' + (f'answered {pr["status"]}' if pr['status'] else f'did not answer ({pr.get("why")})'))
        out.append(row(f'<b>{e(pr["name"])}</b>', f'<span class="{"ok" if good else "danger"}">{e(pr["status"] or "no answer")}</span>'))
    return ''.join(out), (f'{len(p["v"]) - bad}/{len(p["v"])} answer', 'danger' if bad else 'ok')


def s_channels(F, C):
    p = F['channels']
    if not p['ok']:
        return nr(p['why']), ('not read', 'danger')
    v = p['v']
    out, bad = [], 0
    for k, label in C['channels']:
        c = v['platforms'].get(k)
        if not c:
            out.append(row(f'<b class="danger">{e(label)}: not listed</b> by the gateway')); bad += 1
            X.append(f'channels: {label} not listed by the gateway')
            continue
        good = c['state'] == 'connected' and not c['needs_attention']
        bad += not good
        if not good:
            X.append(f'channels: {label} {c["state"]}' + (f' ({c["error_message"] or c["error_code"]})' if c['error_message'] or c['error_code'] else ''))
        err = f' · {e(c["error_message"] or c["error_code"])}' if (c['error_message'] or c['error_code']) else ''
        since = iso(c['updated_at'])
        out.append(row(f'<b class="{"ok" if good else "danger"}">{e(label)}: {e(c["state"])}</b>{err}',
                       f'since {when(since)}' if since else ''))
    out.append(row(f'The gateway: <b>{e(v["gateway"])}</b> · {e(v["active_agents"])} turns working now'))
    n = len(C['channels'])
    return ''.join(out), (f'{n - bad}/{n} connected', 'ok' if not bad else 'danger')


def s_running(F, C):
    p = F['containers']
    if not p['ok']:
        return nr(p['why']), ('not read', 'danger')
    cs = p['v']
    up = [c for c in cs if c['status'] == 'running']
    down = [c for c in cs if c['status'] != 'running']
    sick = [c for c in up if c['health'] == 'unhealthy']
    restarted = [c for c in up if c['restarts']]
    done = lambda c: c['status'] == 'exited' and c['exit'] == 0 and c.get('restart') == 'no'  # a one-shot that finished its run
    for c in down:
        if not done(c) and not any(fnmatch.fnmatch(c['name'], pat) for pat in C['allow_stopped']):
            X.append(f'containers: {c["name"]} is {c["status"]}, exit {c["exit"]}')
    for c in sick:
        X.append(f'containers: {c["name"]} is unhealthy')
    rows = []
    for c in sorted(up, key=lambda c: (c['project'] or '', c['name'])):
        name, tag = image(c['image'])
        st = iso(c['started'])
        h = c['health'] or 'no health check'
        cls = 'danger' if c['health'] == 'unhealthy' else ('ok' if c['health'] == 'healthy' else '')
        rows.append(row(f'<b>{e(c["name"])}</b> · <span class="{cls}">{e(h)}</span>'
                        + (f' · <span class="warn">{c["restarts"]} restarts</span>' if c['restarts'] else ''),
                        f'{e(name)} <b>{e(tag)}</b> · up {ago(NOW.timestamp() - st.timestamp())}' if st else e(c['image'])))
    stopped = ''.join(row(f'<b>{e(c["name"])}</b> · {e(c["status"])}, exit {c["exit"]}',
                         f'{e(image(c["image"])[0])} <b>{e(image(c["image"])[1])}</b>'
                         + (f' · since {when(iso(c["finished"]))}' if c['finished'] and not c['finished'].startswith('0001') else ''))
                      for c in sorted(down, key=lambda c: c['name']))
    inner = ''.join(rows) + (f'<details><summary>{len(down)} stopped containers</summary>{stopped}</details>' if down else '')
    tile = f'{len(up)} running' + (f' · {len(sick)} unhealthy' if sick else '') + (f' · {len(restarted)} restarted' if restarted else '')
    return inner, (tile, 'danger' if sick else ('warn' if restarted else 'ok'))


def s_programs(F, C):
    out = []
    h = F['host']
    if h['ok']:
        out.append(row(f'<b>{e(h["v"]["os"])}</b>', 'kernel ' + e(h['v']['kernel'])))
    if 'programs' in F:
        pr = F['programs']
        if pr['ok']:
            out += [row(f'<b>{e(k)}</b> {e(v)}') for k, v in pr['v'].items()]
            X.extend(f'programs: {k} {v}' for k, v in pr['v'].items() if v.startswith('not read ('))
        else:
            out.append(nr(pr['why']))
    sv = F['services']
    if not sv['ok']:
        return ''.join(out) + nr(sv['why'])
    s = sv['v']
    for u, state in s['units'].items():
        out.append(row(f'{e(u)}: <b class="{"ok" if state == "active" else "danger"}">{e(state)}</b>'))
        if state != 'active':
            X.append(f'services: {u} is {state}')
    out.append(row('Failed services: ' + (f'<b class="danger">{e(", ".join(s["failed"]))}</b>' if s['failed'] else '<b class="ok">none</b>')))
    if s['failed']:
        X.append('services: failed ' + ', '.join(s['failed']))
    for t in s['timers']:
        last = dt.datetime.fromtimestamp(t['last_us'] / 1e6, dt.timezone.utc) if t.get('last_us') else None
        nxt = dt.datetime.fromtimestamp(t['next_us'] / 1e6, dt.timezone.utc) if t.get('next_us') else None
        out.append(row(f'<b>{e(t["unit"])}</b>', f'last {when(last) if last else "never"} · next {when(nxt) if nxt else "none"}'))
    out.append(f'<details><summary>{len(s["running"])} running system services</summary>'
               + row(e(', '.join(x.removesuffix('.service') for x in s['running']))) + '</details>')
    return ''.join(out)


def s_host(F, C):
    vm, T = F.get('vm'), C['thresholds']
    out, tile = [], ('not read', 'danger')
    if vm and vm['ok']:
        v = vm['v']
        out.append(row(f'<b>{e(v["machineType"].rsplit("/", 1)[-1])}</b> · {e(v["status"])}', 'zone ' + e(C['gcloud']['zone'])))
        if v['status'] != 'RUNNING':
            X.append(f'host: the VM is {v["status"]}')
    elif vm:
        out.append(nr(vm['why']))
    if F['host']['ok']:
        h = F['host']['v']
        mu = 1 - h['mem_avail'] / h['mem_total']
        du = 1 - h['disk_avail'] / h['disk_total']
        cls = lambda x, warn, bad: 'danger' if x >= bad else ('warn' if x >= warn else 'ok')
        out.append(row(f'Memory: <b class="{cls(mu, T["mem_warn"], T["mem_bad"])}">{mu:.0%} used</b>', f'{gib(h["mem_avail"])} free of {gib(h["mem_total"])}'
                       + ('' if h['swap_total'] else ' · no swap')))
        out.append(row(f'Disk: <b class="{cls(du, T["disk_warn"], T["disk_bad"])}">{du:.0%} used</b>', f'{gib(h["disk_avail"])} free of {gib(h["disk_total"])}'))
        out.append(row(f'Load: <b>{" · ".join("%.2f" % x for x in h["load"])}</b>', f'{h["cpus"]} processors · up {ago(h["uptime_s"])}'))
        if du >= T['disk_bad']:
            X.append(f'host: disk {du:.0%} used, over {T["disk_bad"]:.0%}')
        if mu >= T['mem_bad']:
            X.append(f'host: memory {mu:.0%} used, over {T["mem_bad"]:.0%}')
        tile = (f'disk {du:.0%} · memory {mu:.0%}', 'danger' if du >= T['disk_bad'] or mu >= T['mem_bad'] else 'ok')
    else:
        out.append(nr(F['host']['why']))
    return ''.join(out), tile


def s_copies(F, C):
    c, s, sched = F['copies'], F['schedule'], C['gcloud']['schedule']
    out = []
    if s['ok']:
        pol = s['v']['snapshotSchedulePolicy']
        out.append(row(f'<b>{e(sched)}</b> · {e(s["v"]["status"])}',
                       f'daily from {e(pol["schedule"]["dailySchedule"]["startTime"])} UTC · {e(pol["retentionPolicy"]["maxRetentionDays"])} days kept'))
    else:
        out.append(nr(s['why']))
    if not c['ok']:
        return ''.join(out) + nr(c['why']), ('not read', 'danger')
    snaps = sorted(c['v'], key=lambda x: x['creationTimestamp'], reverse=True)
    own = lambda x: (x.get('sourceSnapshotSchedulePolicy') or '').endswith('/' + sched)
    line = lambda x: row(f'<b>{when(iso(x["creationTimestamp"]))}</b> · <span class="{"ok" if x["status"] == "READY" else "warn"}">{e(x["status"])}</span>',
                         f'{e(x["name"])} · {int(x.get("storageBytes") or 0) / 2**30:.1f} GB stored')
    out += [line(x) for x in snaps if own(x)]
    hand = [x for x in snaps if not own(x)]
    if hand:
        out.append(f'<details><summary>{len(hand)} copies taken by hand</summary>' + ''.join(line(x) for x in hand) + '</details>')
    daily = [x for x in snaps if own(x) and x['status'] == 'READY']
    if not daily:
        X.append('backups: no daily copy')
        return ''.join(out), ('no daily copy', 'danger')
    age = NOW.timestamp() - iso(daily[0]['creationTimestamp']).timestamp()
    fresh = age < C['thresholds']['backup_max_age_s']
    if not fresh:
        X.append(f'backups: the newest daily copy is {ago(age)} old')
    return ''.join(out), (f'newest {ago(age)} old · {len(daily)} kept', 'ok' if fresh else 'danger')


def heartbeat(F, C):
    """The facts' own age is an exception when it passes the limit: a collector that stopped is itself an alert."""
    if not F.get('generated_at'):
        X.append('heartbeat: the facts carry no generated_at')
        return
    age = NOW.timestamp() - iso(F['generated_at']).timestamp()
    if age > C['thresholds']['heartbeat_max_age_s']:
        X.append(f'heartbeat: the facts are {ago(age)} old, over {ago(C["thresholds"]["heartbeat_max_age_s"])}')


def build(F, C, now):
    """(page html, exception lines)."""
    global TZ, NOW, X
    TZ, NOW, X = ZoneInfo(C['timezone']), now, []
    heartbeat(F, C)
    whys = {}  # one line per reason: a dead server is one fault, not one per part
    for k, p in F.items():
        if isinstance(p, dict) and 'ok' in p and not p['ok']:
            whys.setdefault(p['why'], []).append(k)
    for why, ks in whys.items():
        X.append(f'{", ".join(ks)}: not read ({why})')
    tiles, secs = [], []
    add = lambda title, q, h, tile=None: (secs.append((title, q, h)), tile and tiles.append((title, tile)))
    if 'channels' in F:
        h, t = s_channels(F, C); add('Channels', 'Is each channel connected?', h, t)
    h, t = s_running(F, C); add('Containers', 'Which containers run, at which version, and are they healthy?', h, t)
    add('Programs on the server', 'Which programs and services run, at which version?', s_programs(F, C))
    h, t = s_host(F, C); add('Disk and memory', 'Does the server have room?', h, t)
    if 'copies' in F:
        h, t = s_copies(F, C); add('Daily copies', 'Is there a copy of the server from the last day?', h, t)
    if 'signin' in F:
        h, t = s_signin(F, C); add('Server sign-in', 'Can the agents read the server now?', h, t)
    if 'certs' in F:
        h, t = s_certs(F, C); add('Certificates', 'Does each certificate stay valid?', h, t)
    if 'held' in F:
        h, t = s_held(F, C); add('Held runs', 'Is any run holding its slot past its limit?', h, t)
    if 'probes' in F:
        h, t = s_probes(F, C); add('Keys', 'Does each service accept its key?', h, t)
    tile_h = '<div class="tiles">' + ''.join(f'<div class="tile"><div class="k">{e(k)}</div><div class="v {c}">{e(v)}</div></div>'
                                               for k, (v, c) in tiles) + '</div>'
    gen = iso(F['generated_at']) if F.get('generated_at') else None
    body = (f'<header><h1>{e(C["name"])}</h1><div class="sub">{e(C.get("subtitle"))}</div>'
            f'<div class="hrow"><span>Read {gen.astimezone(TZ):%H:%M}, {gen.astimezone(TZ):%-d %b %Y} ({C["timezone"]}) · read-only</span>'
            f'<button id="tg" type="button">Light / dark</button></div></header>' if gen else
            f'<header><h1>{e(C["name"])}</h1><div class="sub">no facts time</div></header>') \
        + tile_h + ''.join(section(i, *s) for i, s in enumerate(secs, 1))
    cc = json.load(open(LOOK))
    pal = lambda k: ';'.join(f'--{n}:{v}' for n, v in cc['colors'][k].items())
    colors = (f':root{{{pal("light")}}}@media(prefers-color-scheme:dark){{:root:not([data-theme=light]){{{pal("dark")}}}}}'
              f':root[data-theme=dark]{{{pal("dark")}}}:root[data-theme=light]{{{pal("light")}}}')
    page = open(TEMPLATE).read()
    return page.replace('{{COLORS}}', colors).replace('{{TITLE}}', e(C['name'])).replace('{{BODY}}', body), X


def main():
    ar = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ar.add_argument('--config', required=True)
    ar.add_argument('--facts')
    ar.add_argument('--out', required=True)
    ar.add_argument('--via', help='read over ssh to this target, whatever the settings say')
    a = ar.parse_args()
    try:
        C = json.load(open(a.config))['server']
        miss = [k for k in THRESHOLDS if k not in C['thresholds']]
        if miss:
            raise KeyError('thresholds missing: ' + ', '.join(miss))
        if a.facts:
            F = json.load(open(a.facts))
        else:
            sys.path.insert(0, HERE)
            import collect
            F = collect.collect(collect.via(C, a.via))
        page, lines = build(F, C, dt.datetime.now(dt.timezone.utc))
    except (OSError, ValueError, KeyError) as ex:
        print(f'build.py: {type(ex).__name__}: {ex}', file=sys.stderr)
        return 2
    tmp = a.out + '.tmp'
    open(tmp, 'w').write(page)
    os.replace(tmp, a.out)
    for l in lines:
        print(f'{C["name"]}: {l}')
    return 1 if lines else 0


if __name__ == '__main__':
    sys.exit(main())

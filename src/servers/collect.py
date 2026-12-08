#!/usr/bin/env python3
"""The collector: one JSON of facts about one server, read-only, from the "server" part of the project's settings file.

  collect.py --config <settings.json> [--out facts.json] [--via <ssh target>]

Facts: name, generated_at (UTC), and one part per source, each {"ok": true, "v": ...} or {"ok": false, "why": ...}:
host, containers, services (+ channels, programs, certs where the settings "read" names them) from read.py run on the
server; vm, schedule, copies (the daily snapshots) and signin (the session key's registration) where "gcloud" names them.
"transport" is "gcloud" (read.py over IAP ssh, in the shared admin session), "ssh" (read.py over plain ssh to "ssh" "target",
a known host only) or "local" (read.py on this machine). --via <target> reads over ssh whatever the settings say: the second
run, from another machine, that tells a dead or impostor server from a quiet one.
Never renews a sign-in. Writes only --out (or stdout). A source that cannot be read carries its reason, never a guess.
"""
import argparse, datetime as dt, json, os, shlex, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def gcloud(g, cfg, *args, stdin=None, timeout=120):
    p = subprocess.run(['gcloud', '--project', g['project'], '--quiet'] + list(args), stdin=stdin, capture_output=True,
                       env=dict(os.environ, CLOUDSDK_CONFIG=cfg), timeout=timeout)
    if p.returncode:
        err = [l for l in p.stderr.decode('utf8', 'replace').splitlines() if l.strip() and 'iap/docs' not in l]
        raise RuntimeError((err[-1:] or ['exit %d' % p.returncode])[0][:160])
    return p.stdout.decode('utf8', 'replace')


def part(f):
    try:
        return {'ok': True, 'v': f()}
    except Exception as ex:
        return {'ok': False, 'why': str(ex)[:160]}


def session(g):
    """The shared session's folder; the pointer's path takes the running uid."""
    path = g['session_file'].format(uid=os.getuid())
    with open(path) as f:
        cfg = f.read().strip()
    if not os.path.isdir(cfg):
        raise RuntimeError('the shared session folder is gone')
    return cfg


def signin(g, cfg):
    """The session's key on the admin account's OS Login profile, and when its registration runs out."""
    acct = gcloud(g, cfg, 'auth', 'list', '--filter=status:ACTIVE', '--format=value(account)').strip().splitlines()
    key = ' '.join(open(os.path.join(cfg, 'ssh-key.pub')).read().split()[:2])
    prof = json.loads(gcloud(g, cfg, 'compute', 'os-login', 'describe-profile', '--format=json'))
    exp = [int(k.get('expirationTimeUsec') or 0) for k in (prof.get('sshPublicKeys') or {}).values()
           if ' '.join(k.get('key', '').split()[:2]) == key]
    return {'account': acct[0] if acct else None, 'registered': bool(exp),
            'expires_at': dt.datetime.fromtimestamp(max(exp) / 1e6, dt.timezone.utc).isoformat() if exp else None}


def via(C, target):
    """The settings, read over ssh to <target> when one is given: the same checks, from another machine."""
    return dict(C, transport='ssh', ssh=dict(C.get('ssh') or {}, target=target)) if target else C


def collect(C):
    F = {'name': C['name'], 'generated_at': dt.datetime.now(dt.timezone.utc).isoformat()}
    g = C.get('gcloud')
    cfg, why = None, None
    if C['transport'] == 'gcloud':
        try:
            cfg = session(g)
        except Exception as ex:
            why = 'no shared session (%s)' % str(ex)[:100]
    read = [os.path.join(HERE, 'read.py')]
    certs = C['read'].get('certs') or []
    here = [c for c in certs if c.get('where') == 'local']  # a cert on the machine the collector runs on, not on the server
    R = dict(C['read'], certs=[c for c in certs if c.get('where') != 'local'])
    arg = json.dumps(R)

    def local(a):
        return json.loads(subprocess.run([sys.executable, '-I'] + read + [a], capture_output=True, check=True, timeout=300).stdout)

    def server():
        if C['transport'] == 'local':
            return local(arg)
        if C['transport'] == 'ssh':
            s = C['ssh']
            with open(read[0], 'rb') as f:
                p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=20']
                                   + list(s.get('options', [])) + [s['target'], shlex.join(['sudo', 'python3', '-I', '-', arg])],
                                   stdin=f, capture_output=True, timeout=300)
            if p.returncode:
                err = [l for l in p.stderr.decode('utf8', 'replace').splitlines() if l.strip()]
                raise RuntimeError((err[-1:] or ['ssh exit %d' % p.returncode])[0][:160])
            return json.loads(p.stdout)
        with open(read[0], 'rb') as f:
            return json.loads(gcloud(g, cfg, 'compute', 'ssh', g['vm'], '--zone', g['zone'], '--tunnel-through-iap',
                                     '--ssh-key-file', os.path.join(cfg, 'ssh-key'), '--command',
                                     shlex.join(['sudo', 'python3', '-I', '-', arg]), stdin=f))

    srv = part(server) if not why else {'ok': False, 'why': why}
    named = [k for k, n in (('channels', 'channels_file'), ('programs', 'programs'), ('certs', 'certs'),
                                         ('held', 'held'), ('probes', 'probes')) if R.get(n)]
    for k in ['host', 'containers', 'services'] + named:
        F[k] = srv['v'].get(k, {'ok': False, 'why': 'the server did not return it'}) if srv['ok'] else {'ok': False, 'why': srv['why']}
    if here:
        h = part(lambda: local(json.dumps({'certs': here, 'named_only': True}))['certs'])
        h = h['v'] if h['ok'] else {'ok': False, 'why': 'here: ' + h['why']}
        s = F.get('certs')
        F['certs'] = h if s is None or not h['ok'] else s if not s['ok'] else {'ok': True, 'v': s['v'] + h['v']}
    if g and C['transport'] == 'gcloud':  # the cloud's own facts need its session; an ssh or local read has none
        j = lambda *a: json.loads(gcloud(g, cfg, *a))
        wanted = [('vm', 'vm', lambda: j('compute', 'instances', 'describe', g['vm'], '--zone', g['zone'], '--format=json')),
                  ('schedule', 'schedule', lambda: j('compute', 'resource-policies', 'describe', g['schedule'], '--region', g['region'], '--format=json')),
                  ('copies', 'schedule', lambda: j('compute', 'snapshots', 'list', '--format=json',
                                                   '--filter=sourceDisk~/zones/%s/disks/%s$' % (g['zone'], g['vm']))),
                  ('signin', 'account', lambda: signin(g, cfg))]
        for key, needs, f in wanted:
            if needs in g:
                F[key] = part(f) if not why else {'ok': False, 'why': why}
    return F


def main():
    ar = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ar.add_argument('--config', required=True)
    ar.add_argument('--out')
    ar.add_argument('--via', help='read over ssh to this target, whatever the settings say')
    a = ar.parse_args()
    F = collect(via(json.load(open(a.config))['server'], a.via))
    text = json.dumps(F)
    if a.out:
        tmp = a.out + '.tmp'
        open(tmp, 'w').write(text)
        os.replace(tmp, a.out)
    else:
        print(text)


if __name__ == '__main__':
    sys.exit(main())

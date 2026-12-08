# Runs ON the server as root, fed on stdin by collect.py with one JSON argument naming what to read (the settings file's "server" → "read"),
# read-only: the host, its containers, the channels file, programs, services and certificates (a cert has "kind": "x509", the default, or "ssh"). Prints one JSON.
# Writes nothing anywhere; each part that cannot be read carries its reason instead of a value. A part the argument
# does not name is not in the output.
import datetime as dt, glob, json, os, ssl, subprocess, sys, time, urllib.error, urllib.request

P = {}  # what to read: the one JSON argument, set by main

def run(cmd, env=None):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=env)
    if p.returncode:
        raise RuntimeError(((p.stderr or p.stdout).strip().splitlines() or ['exit %d' % p.returncode])[-1])
    return p.stdout

def part(f):
    try:
        return {'ok': True, 'v': f()}
    except Exception as ex:
        return {'ok': False, 'why': str(ex)[:160]}

def host():
    mem = {}
    for l in open('/proc/meminfo'):
        k, v = l.split(':', 1)
        mem[k] = int(v.split()[0]) * 1024
    st = os.statvfs('/')
    up = float(open('/proc/uptime').read().split()[0])
    rel = dict(l.strip().split('=', 1) for l in open('/etc/os-release') if '=' in l)
    return {'uptime_s': up, 'load': os.getloadavg(), 'cpus': os.cpu_count(),
            'mem_total': mem['MemTotal'], 'mem_avail': mem['MemAvailable'], 'swap_total': mem.get('SwapTotal', 0),
            'disk_total': st.f_blocks * st.f_frsize, 'disk_avail': st.f_bavail * st.f_frsize,
            'os': rel.get('PRETTY_NAME', '').strip('"'), 'kernel': os.uname().release}

def containers():
    ids = run(['docker', 'ps', '-aq']).split()
    if not ids:
        return []
    out = []
    for c in json.loads(run(['docker', 'inspect'] + ids)):
        s = c['State']
        out.append({'name': c['Name'].lstrip('/'), 'image': c['Config']['Image'], 'status': s['Status'],
                    'health': (s.get('Health') or {}).get('Status'), 'started': s['StartedAt'], 'finished': s['FinishedAt'],
                    'exit': s['ExitCode'], 'restarts': c.get('RestartCount', 0),
                    'restart': ((c.get('HostConfig') or {}).get('RestartPolicy') or {}).get('Name') or 'no',
                    'project': (c['Config'].get('Labels') or {}).get('com.docker.compose.project')})
    return out

def channels():
    d = json.load(open(P['channels_file']))
    keep = ('state', 'error_code', 'error_message', 'updated_at', 'needs_attention', 'retrying_since')
    return {'gateway': d.get('gateway_state'), 'active_agents': d.get('active_agents'),
            'platforms': {k: {f: v.get(f) for f in keep} for k, v in (d.get('platforms') or {}).items()}}

def programs():
    v = {}
    for name, cmd in P['programs'].items():
        try:
            v[name] = run(cmd).strip()
        except Exception as ex:
            v[name] = 'not read (%s)' % str(ex)[:60]
    return v

def services():
    sv = lambda *a: [l.split()[0] for l in run(['systemctl', '--no-legend', '--plain'] + list(a)).splitlines() if l.strip()]
    pre = P.get('timer_prefix')
    timers = [{'unit': t['unit'], 'next_us': t.get('next'), 'last_us': t.get('last')}
              for t in json.loads(run(['systemctl', 'list-timers', '--all', '--output=json']))
              if pre and (t.get('unit') or '').startswith(pre)]
    units = {u: subprocess.run(['systemctl', 'is-active', u], capture_output=True, text=True).stdout.strip()
             for u in P.get('units', [])}
    return {'running': sv('list-units', '--type=service', '--state=running'), 'failed': sv('--failed'),
            'units': units, 'timers': timers}

def x509_end(path):
    end = run(['openssl', 'x509', '-enddate', '-noout', '-in', path]).strip().split('=', 1)[1]
    return dt.datetime.fromtimestamp(ssl.cert_time_to_seconds(end), dt.timezone.utc)

def ssh_end(text):
    """The end of the 'Valid: from <t> to <t>' line of ssh-keygen -L, read as UTC (the caller sets TZ=UTC)."""
    for l in text.splitlines():
        if l.strip().startswith('Valid:'):
            if ' to ' not in l:
                raise RuntimeError('valid with no end: ' + l.strip()[:60])
            return dt.datetime.fromisoformat(l.rsplit(' to ', 1)[1].strip()).replace(tzinfo=dt.timezone.utc)
    raise RuntimeError('no Valid line')

def certs():
    out = []
    for c in P['certs']:
        if c.get('kind', 'x509') == 'ssh':
            end = ssh_end(run(['ssh-keygen', '-L', '-f', c['path']], env=dict(os.environ, TZ='UTC')))
        else:
            end = x509_end(c['path'])
        out.append({'name': c['name'], 'expires_at': end.isoformat()})
    return out

def held():
    """Paths matching each "held" glob, with their age: a run that holds a slot past its limit."""
    out = []
    for h in P['held']:
        now = time.time()
        out.append({'name': h['name'], 'paths': [{'path': p, 'age_s': now - os.stat(p).st_mtime} for p in sorted(glob.glob(h['glob']))]})
    return out

def probes():
    """One HTTP call per probe, the key read from its file on this machine at each run: the status, or why there is none."""
    out = []
    for pr in P['probes']:
        req = urllib.request.Request(pr['url'], method=pr.get('method', 'GET'))
        if pr.get('key_file'):
            with open(pr['key_file']) as f:
                key = f.read().strip()
            req.add_header(pr.get('header', 'Authorization'), (pr.get('scheme', 'Bearer') + ' ' + key).strip())
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                out.append({'name': pr['name'], 'status': r.status})
        except urllib.error.HTTPError as ex:
            out.append({'name': pr['name'], 'status': ex.code})
        except Exception as ex:
            out.append({'name': pr['name'], 'status': None, 'why': str(ex)[:120]})
    return out

if __name__ == '__main__':
    P.update(json.loads(sys.argv[1]) if len(sys.argv) > 1 else {})
    out = {} if P.get('named_only') else {'host': part(host), 'containers': part(containers), 'services': part(services)}
    for key, named, f in (('channels', 'channels_file', channels), ('programs', 'programs', programs), ('certs', 'certs', certs),
                          ('held', 'held', held), ('probes', 'probes', probes)):
        if P.get(named):
            out[key] = part(f)
    print(json.dumps(out))

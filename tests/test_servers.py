#!/usr/bin/env python3
"""Tests for build.py on stub facts: no server, no gcloud, no ssh. Run: python3 -m unittest discover -s tests"""
import copy, datetime as dt, importlib.util, json, os, subprocess, sys, tempfile, unittest

HERE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src', 'servers')
EXAMPLES = os.path.join(os.path.dirname(HERE), '..', 'examples')
BUILD = os.path.join(HERE, 'build.py')
NOW = dt.datetime.now(dt.timezone.utc)
ago = lambda s: (NOW - dt.timedelta(seconds=s)).isoformat()
ahead = lambda s: (NOW + dt.timedelta(seconds=s)).isoformat()

CONFIG = {
    'name': 'stub-server', 'subtitle': 'a stub', 'timezone': 'UTC', 'transport': 'local',
    'gcloud': {'zone': 'z', 'schedule': 'daily', 'account': 'admin@example.org'},
    'channels': [['a', 'Alpha'], ['b', 'Beta']], 'allow_stopped': ['old-*'],
    'thresholds': {'mem_warn': .8, 'mem_bad': .9, 'disk_warn': .75, 'disk_bad': .85, 'backup_max_age_s': 90000,
                   'signin_min_left_s': 600, 'cert_min_left_s': 1209600, 'heartbeat_max_age_s': 7200}}
GB = 2**30
OK_FACTS = {
    'name': 'stub-server', 'generated_at': ago(60),
    'host': {'ok': True, 'v': {'uptime_s': 1e5, 'load': [.1, .2, .3], 'cpus': 2, 'mem_total': 8 * GB, 'mem_avail': 6 * GB,
                               'swap_total': 0, 'disk_total': 100 * GB, 'disk_avail': 60 * GB, 'os': 'Ubuntu', 'kernel': '6'}},
    'containers': {'ok': True, 'v': [
        {'name': 'web', 'image': 'x:1', 'status': 'running', 'health': 'healthy', 'started': ago(5000), 'finished': '0001-01-01T00:00:00Z',
         'exit': 0, 'restarts': 0, 'project': 'p'},
        {'name': 'old-tool', 'image': 'y:2', 'status': 'exited', 'health': None, 'started': ago(9e5), 'finished': ago(8e5),
         'exit': 137, 'restarts': 0, 'project': 'p'}]},
    'services': {'ok': True, 'v': {'running': ['a.service'], 'failed': [], 'units': {'nginx': 'active'}, 'timers': []}},
    'channels': {'ok': True, 'v': {'gateway': 'running', 'active_agents': 0, 'platforms': {
        k: {'state': 'connected', 'error_code': None, 'error_message': None, 'updated_at': ago(100), 'needs_attention': False, 'retrying_since': None}
        for k in 'ab'}}},
    'programs': {'ok': True, 'v': {'Docker': '27'}},
    'certs': {'ok': True, 'v': [{'name': 'site', 'expires_at': ahead(90 * 86400)}]},
    'vm': {'ok': True, 'v': {'machineType': 'zones/z/machineTypes/e2', 'status': 'RUNNING'}},
    'schedule': {'ok': True, 'v': {'status': 'READY', 'snapshotSchedulePolicy': {
        'schedule': {'dailySchedule': {'startTime': '01:00'}}, 'retentionPolicy': {'maxRetentionDays': 7}}}},
    'copies': {'ok': True, 'v': [{'name': 's1', 'status': 'READY', 'creationTimestamp': ago(3600), 'storageBytes': GB,
                                  'sourceSnapshotSchedulePolicy': 'x/resourcePolicies/daily'}]},
    'signin': {'ok': True, 'v': {'account': 'admin@example.org', 'registered': True, 'expires_at': ahead(3600)}}}


def run(facts, config=CONFIG):
    """The CLI on stub files: (exit code, stdout lines, stderr, page text)."""
    with tempfile.TemporaryDirectory() as d:
        paths = {n: os.path.join(d, n) for n in ('config.json', 'facts.json', 'page.html')}
        for n, v in (('config.json', config), ('facts.json', facts)):
            with open(paths[n], 'w') as f:
                json.dump({'server': v} if n == 'config.json' else v, f)
        p = subprocess.run([sys.executable, '-I', BUILD, '--config', paths['config.json'], '--facts', paths['facts.json'],
                            '--out', paths['page.html']], capture_output=True, text=True)
        page = ''
        if os.path.exists(paths['page.html']):
            with open(paths['page.html']) as f:
                page = f.read()
        return p.returncode, p.stdout.splitlines(), p.stderr, page


def changed(**parts):
    f = copy.deepcopy(OK_FACTS)
    f.update(parts)
    return f


class Build(unittest.TestCase):
    def test_all_ok_prints_nothing_and_writes_the_page(self):
        code, lines, err, page = run(OK_FACTS)
        self.assertEqual((code, lines, err), (0, [], ''))
        self.assertIn('<h1>stub-server</h1>', page)
        self.assertIn('Alpha: connected', page)

    def test_one_source_not_read(self):
        code, lines, _, page = run(changed(copies={'ok': False, 'why': 'gcloud: denied'}))
        self.assertEqual((code, lines), (1, ['stub-server: copies: not read (gcloud: denied)']))
        self.assertIn('not read (gcloud: denied)', page)

    def test_threshold_breach(self):
        f = changed()
        f['host']['v']['disk_avail'] = 10 * GB
        code, lines, _, _ = run(f)
        self.assertEqual((code, lines), (1, ['stub-server: host: disk 90% used, over 85%']))

    def test_expiry_soon(self):
        f = changed()
        f['certs']['v'][0]['expires_at'] = ahead(2 * 86400 + 60)
        f['signin']['v']['expires_at'] = ahead(120)
        code, lines, _, _ = run(f)
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith('stub-server: signin: the session key runs out in'))
        self.assertTrue(lines[1].startswith('stub-server: certs: site expires in 2d'))

    def test_stale_heartbeat(self):
        code, lines, _, _ = run(changed(generated_at=ago(3 * 3600)))
        self.assertEqual(code, 1)
        self.assertEqual(lines, ['stub-server: heartbeat: the facts are 3h 0m old, over 2h 0m'])

    def test_down_unhealthy_and_channel(self):
        f = changed()
        f['containers']['v'][0]['health'] = 'unhealthy'
        f['containers']['v'].append(dict(f['containers']['v'][1], name='db'))
        f['channels']['v']['platforms']['b']['state'] = 'fatal'
        code, lines, _, _ = run(f)
        self.assertEqual(code, 1)
        self.assertEqual(sorted(lines), ['stub-server: channels: Beta fatal', 'stub-server: containers: db is exited, exit 137',
                                         'stub-server: containers: web is unhealthy'])

    def test_no_daily_copy_and_old_copy(self):
        f = changed()
        f['copies']['v'][0]['creationTimestamp'] = ago(3 * 86400)
        code, lines, _, _ = run(f)
        self.assertEqual((code, lines), (1, ['stub-server: backups: the newest daily copy is 3d 0h old']))
        f['copies']['v'] = []
        self.assertEqual(run(f)[1], ['stub-server: backups: no daily copy'])

    def test_unconfigured_parts_are_left_out(self):
        f = {k: v for k, v in OK_FACTS.items() if k not in ('channels', 'certs', 'vm', 'schedule', 'copies', 'signin', 'programs')}
        code, lines, _, page = run(f)
        self.assertEqual((code, lines), (0, []))
        self.assertNotIn('Daily copies', page)

    def test_config_missing_a_threshold_is_a_usage_error(self):
        c = copy.deepcopy(CONFIG)
        del c['thresholds']['disk_bad']
        code, lines, err, _ = run(OK_FACTS, c)
        self.assertEqual((code, lines), (2, []))
        self.assertIn('disk_bad', err)

    def test_the_example_settings_hold_every_threshold(self):
        with open(os.path.join(EXAMPLES, 'settings.json')) as f:
            c = json.load(f)['server']
        code, lines, err, _ = run(OK_FACTS, dict(c, gcloud=CONFIG['gcloud'], channels=CONFIG['channels'], allow_stopped=CONFIG['allow_stopped']))
        self.assertEqual((code, err), (0, ''))


SSH_KEYGEN = '''/etc/ssh/certs/x-cert.pub:
        Type: ssh-ed25519-cert-v01@openssh.com user certificate
        Key ID: "x-2026-12-07"
        Valid: from 2026-12-07T05:12:11 to 2026-12-08T05:12:11
        Principals:
                x
'''


def read_module():
    spec = importlib.util.spec_from_file_location('read_server', os.path.join(HERE, 'read.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Read(unittest.TestCase):
    def test_ssh_valid_line_gives_its_end_in_utc(self):
        end = read_module().ssh_end(SSH_KEYGEN)
        self.assertEqual(end.isoformat(), '2026-12-08T05:12:11+00:00')

    def test_ssh_forever_or_missing_valid_line_is_an_error(self):
        m = read_module()
        with self.assertRaises(RuntimeError):
            m.ssh_end('        Valid: forever\n')
        with self.assertRaises(RuntimeError):
            m.ssh_end('        Type: x\n')

    def test_a_cert_with_its_own_limit_uses_it(self):
        f = changed()
        f['certs']['v'] = [{'name': 'ssh one', 'expires_at': ahead(5 * 3600)}]
        c = dict(CONFIG, read={'certs': [{'name': 'ssh one', 'kind': 'ssh', 'path': 'p', 'min_left_s': 4 * 3600}]})
        self.assertEqual(run(f, c)[:2], (0, []))  # 5h left, own limit 4h
        c['read']['certs'][0]['min_left_s'] = 6 * 3600
        code, lines, _, _ = run(f, c)
        self.assertEqual(code, 1)
        self.assertTrue(lines[0].startswith('stub-server: certs: ssh one expires in 4h'))
        self.assertEqual(run(f)[0], 1)  # no own limit: the 14-day default


class Collect(unittest.TestCase):
    def test_the_session_path_follows_the_running_uid(self):
        sys.path.insert(0, HERE)
        import collect
        with tempfile.TemporaryDirectory() as d:
            ptr = os.path.join(d, 'ptr-%d' % os.getuid())
            with open(ptr, 'w') as f:
                f.write(d)
            self.assertEqual(collect.session({'session_file': os.path.join(d, 'ptr-{uid}')}), d)

    def test_no_session_marks_every_part_not_read_without_running_gcloud(self):
        sys.path.insert(0, HERE)
        import collect
        C = dict(CONFIG, transport='gcloud', read={'programs': {'x': ['true']}, 'certs': []},
                 gcloud={'project': 'p', 'zone': 'z', 'region': 'r', 'vm': 'v', 'schedule': 's', 'account': 'a',
                         'session_file': '/nonexistent/{uid}'})
        F = collect.collect(C)
        for k in ('host', 'containers', 'services', 'programs', 'vm', 'schedule', 'copies', 'signin'):
            self.assertFalse(F[k]['ok'], k)
            self.assertIn('no shared session', F[k]['why'])
        self.assertNotIn('certs', F)
        self.assertNotIn('channels', F)


HELD_PROBES = dict(CONFIG, read={'held': [{'name': 'run slot', 'glob': '/x/*', 'max_age_s': 7200}],
                                 'probes': [{'name': 'gateway key', 'url': 'http://g', 'expect': [200]}]})


class HeldAndProbes(unittest.TestCase):
    def facts(self, ages, statuses):
        f = copy.deepcopy(OK_FACTS)
        f['held'] = {'ok': True, 'v': [{'name': 'run slot', 'paths': [{'path': '/x/%d' % i, 'age_s': a} for i, a in enumerate(ages)]}]}
        f['probes'] = {'ok': True, 'v': [dict({'name': 'gateway key', 'status': s}, **({} if s else {'why': 'refused'})) for s in statuses]}
        return f

    def test_young_runs_and_a_good_key_print_nothing(self):
        code, lines, _, page = run(self.facts([60], [200]), HELD_PROBES)
        self.assertEqual((code, lines), (0, []))
        self.assertIn('Held runs', page)
        self.assertIn('Keys', page)

    def test_a_run_past_its_limit(self):
        code, lines, _, _ = run(self.facts([60, 3 * 3600], [200]), HELD_PROBES)
        self.assertEqual((code, lines), (1, ['stub-server: held: run slot: /x/1 held 3h 0m, over 2h 0m']))

    def test_a_refused_or_silent_key(self):
        self.assertEqual(run(self.facts([], [401]), HELD_PROBES)[1], ['stub-server: probes: gateway key answered 401'])
        self.assertEqual(run(self.facts([], [None]), HELD_PROBES)[1], ['stub-server: probes: gateway key did not answer (refused)'])


class DeadServer(unittest.TestCase):
    def test_one_reason_is_one_line(self):
        dead = {'ok': False, 'why': 'Connection timed out'}
        f = changed(host=dead, containers=dead, services=dead)
        self.assertEqual(run(f)[1], ['stub-server: host, containers, services: not read (Connection timed out)'])


class ReadHeldAndProbes(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('read_server2', os.path.join(HERE, 'read.py'))
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def test_held_gives_each_path_its_age(self):
        with tempfile.TemporaryDirectory() as d:
            for n, age in (('a', 10), ('b', 9000)):
                path = os.path.join(d, n)
                open(path, 'w').close()
                t = NOW.timestamp() - age
                os.utime(path, (t, t))
            self.m.P.clear(); self.m.P.update({'held': [{'name': 'slot', 'glob': os.path.join(d, '*'), 'max_age_s': 7200}]})
            v = self.m.held()
        self.assertEqual([x['path'][-1] for x in v[0]['paths']], ['a', 'b'])
        self.assertGreater(v[0]['paths'][1]['age_s'], 8000)

    def test_probe_sends_the_key_from_its_file_and_reports_the_status(self):
        import http.server, threading
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get('Authorization'))
                self.send_response(200 if self.headers.get('Authorization') == 'Bearer good' else 401)
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as d:
                url = 'http://127.0.0.1:%d/' % srv.server_port
                for key, want in (('good', 200), ('spent', 401)):
                    kf = os.path.join(d, 'key')
                    with open(kf, 'w') as f:
                        f.write(key + '\n')
                    self.m.P.clear(); self.m.P.update({'probes': [{'name': 'k', 'url': url, 'key_file': kf}]})
                    self.assertEqual(self.m.probes()[0]['status'], want)
                self.m.P.clear(); self.m.P.update({'probes': [{'name': 'k', 'url': 'http://127.0.0.1:1/'}]})
                gone = self.m.probes()[0]
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(seen, ['Bearer good', 'Bearer spent'])
        self.assertIsNone(gone['status'])
        self.assertTrue(gone['why'])


class CollectOverSsh(unittest.TestCase):
    def test_an_unknown_host_key_marks_every_part_not_read(self):
        sys.path.insert(0, HERE)
        import collect
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, 'ssh')
            with open(fake, 'w') as f:
                f.write('#!/bin/sh\ncat >/dev/null\necho "Host key verification failed." >&2\nexit 255\n')
            os.chmod(fake, 0o755)
            old = os.environ['PATH']
            os.environ['PATH'] = d + os.pathsep + old
            try:
                C = collect.via(dict(CONFIG, read={'certs': []}), 'test-server')
                F = collect.collect(C)
            finally:
                os.environ['PATH'] = old
        self.assertEqual(C['transport'], 'ssh')
        for k in ('host', 'containers', 'services'):
            self.assertEqual(F[k], {'ok': False, 'why': 'Host key verification failed.'})
        self.assertNotIn('vm', F)  # the cloud's own facts are not read over ssh


class OneShotAndLocalCerts(unittest.TestCase):
    def test_a_finished_one_shot_is_silent_and_a_failed_one_is_not(self):
        f = changed()
        one = dict(f['containers']['v'][1], name='init', exit=0, restart='no')
        f['containers']['v'] += [one, dict(one, name='migrate', exit=1), dict(one, name='api', restart='always')]
        code, lines, _, _ = run(f)
        self.assertEqual(sorted(lines), ['stub-server: containers: api is exited, exit 0',
                                         'stub-server: containers: migrate is exited, exit 1'])

    def test_a_local_cert_is_read_here_and_never_sent_to_the_server(self):
        sys.path.insert(0, HERE)
        import collect
        with tempfile.TemporaryDirectory() as d:
            key = os.path.join(d, 'ca')
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', key], check=True)
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', os.path.join(d, 'user')], check=True)
            subprocess.run(['ssh-keygen', '-q', '-s', key, '-I', 'test', '-V', '+1h', os.path.join(d, 'user.pub')], check=True, capture_output=True)
            fake = os.path.join(d, 'ssh')
            with open(fake, 'w') as f:
                f.write('#!/bin/sh\ncat >/dev/null\necho "$@" > %s\necho "Host key verification failed." >&2\nexit 255\n' % os.path.join(d, 'args'))
            os.chmod(fake, 0o755)
            old = os.environ['PATH']
            os.environ['PATH'] = d + os.pathsep + old
            try:
                cert = {'name': 'release', 'kind': 'ssh', 'path': os.path.join(d, 'user-cert.pub'), 'where': 'local'}
                F = collect.collect(collect.via(dict(CONFIG, read={'certs': [cert]}), 'test-server'))
                sent = open(os.path.join(d, 'args')).read()
            finally:
                os.environ['PATH'] = old
        self.assertNotIn('user-cert.pub', sent)
        self.assertTrue(F['certs']['ok'], F['certs'])
        self.assertEqual([c['name'] for c in F['certs']['v']], ['release'])
        self.assertEqual(F['host'], {'ok': False, 'why': 'Host key verification failed.'})


if __name__ == '__main__':
    unittest.main()

"""Tests for serve.py: the listed client reads a page, any other gets 403. Run with python3 -m unittest discover -s tests."""
import http.server, os, sys, tempfile, threading, unittest, urllib.error, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
import serve


class Serve(unittest.TestCase):
    def read(self, allowed, **kw):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'page.html'), 'w') as f:
                f.write('<p>ok</p>')
            s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), serve.handler(d, allowed, **kw))
            threading.Thread(target=s.serve_forever, daemon=True).start()
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{s.server_port}/page.html') as r:
                    return r.status, r.read().decode(), r.headers['Cache-Control']
            except urllib.error.HTTPError as e:
                return e.code, '', None
            finally:
                s.shutdown()
                s.server_close()

    def test_a_listed_client_reads_the_page_uncached(self):
        self.assertEqual(self.read({'127.0.0.1'}), (200, '<p>ok</p>', 'no-store'))

    def test_any_other_client_is_refused(self):
        self.assertEqual(self.read({'100.64.0.1'})[0], 403)

    def test_a_listed_user_reads_only_through_its_own_client_socket(self):
        self.assertEqual(self.read(set(), uids={1003}, uid_of=lambda ip, port: 1003)[0], 200)
        self.assertEqual(self.read(set(), uids={1003}, uid_of=lambda ip, port: 1004)[0], 403)
        self.assertEqual(self.read(set(), uids={1003}, uid_of=lambda ip, port: None)[0], 403)

    def call(self, allowed, method, **kw):
        with tempfile.TemporaryDirectory() as d:
            s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), serve.handler(d, allowed, **kw))
            threading.Thread(target=s.serve_forever, daemon=True).start()
            try:
                req = urllib.request.Request(f'http://127.0.0.1:{s.server_port}/refresh', method=method, data=b'' if method == 'POST' else None)
                with urllib.request.urlopen(req) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
            finally:
                s.shutdown()
                s.server_close()

    def test_refresh_is_offered_only_when_a_command_is_set(self):
        self.assertEqual(self.call({'127.0.0.1'}, 'GET', refresh='true'), 204)
        self.assertEqual(self.call({'127.0.0.1'}, 'GET'), 404)
        self.assertEqual(self.call({'127.0.0.1'}, 'POST'), 404)

    def test_a_press_runs_the_command_and_says_whether_it_worked(self):
        with tempfile.TemporaryDirectory() as d:
            mark = os.path.join(d, 'ran')
            self.assertEqual(self.call({'127.0.0.1'}, 'POST', refresh=f'touch {mark}'), 200)
            self.assertTrue(os.path.exists(mark))
        self.assertEqual(self.call({'127.0.0.1'}, 'POST', refresh='echo broken >&2; exit 3'), 500)

    def test_an_untrusted_client_cannot_refresh(self):
        with tempfile.TemporaryDirectory() as d:
            mark = os.path.join(d, 'ran')
            self.assertEqual(self.call({'100.64.0.1'}, 'POST', refresh=f'touch {mark}'), 403)
            self.assertFalse(os.path.exists(mark))

    def test_socket_uid_reads_the_kernel_table(self):
        with tempfile.NamedTemporaryFile('w', suffix='tcp', delete=False) as f:
            f.write('  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n'
                    '   0: 0100007F:D431 0100007F:22F2 01 00000000:00000000 00:00000000 00000000  1003        0 123\n')
        try:
            self.assertEqual(serve.socket_uid('127.0.0.1', 0xD431, f.name), 1003)
            self.assertIsNone(serve.socket_uid('127.0.0.1', 1, f.name))
        finally:
            os.unlink(f.name)


if __name__ == '__main__':
    unittest.main()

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

    def test_same_user_trusts_a_client_socket_of_this_user_only(self):
        self.assertEqual(self.read(set(), same_user=True, uid_of=lambda ip, port: os.getuid())[0], 200)
        self.assertEqual(self.read(set(), same_user=True, uid_of=lambda ip, port: os.getuid() + 1)[0], 403)
        self.assertEqual(self.read(set(), same_user=True, uid_of=lambda ip, port: None)[0], 403)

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

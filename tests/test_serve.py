"""Tests for serve.py: the listed client reads a page, any other gets 403. Run with python3 -m unittest discover -s tests."""
import http.server, os, sys, tempfile, threading, unittest, urllib.error, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
import serve


class Serve(unittest.TestCase):
    def read(self, allowed):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'page.html'), 'w') as f:
                f.write('<p>ok</p>')
            s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), serve.handler(d, allowed))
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


if __name__ == '__main__':
    unittest.main()

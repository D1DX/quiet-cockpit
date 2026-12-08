#!/usr/bin/env python3
"""Serves the built pages of one folder, read-only, on one address, to the listed client addresses only.

  serve.py --dir <folder> --bind <address> --port <n> --allow <address> [--allow <address> ...]

Meant for a private network address (a tailnet one), so that the network itself proves who a client is.
Any other client gets 403. Only GET and HEAD are answered; nothing is written.
"""
import argparse, functools, http.server, sys


def handler(folder, allowed):
    class H(http.server.SimpleHTTPRequestHandler):
        def _allowed(self):
            if self.client_address[0] in allowed:
                return True
            self.send_error(403)
            return False

        def do_GET(self):
            if self._allowed():
                super().do_GET()

        def do_HEAD(self):
            if self._allowed():
                super().do_HEAD()

        def end_headers(self):
            self.send_header('Cache-Control', 'no-store')
            super().end_headers()

    return functools.partial(H, directory=folder)


def main(argv=None):
    ar = argparse.ArgumentParser()
    ar.add_argument('--dir', required=True)
    ar.add_argument('--bind', required=True)
    ar.add_argument('--port', type=int, required=True)
    ar.add_argument('--allow', action='append', required=True)
    a = ar.parse_args(argv)
    http.server.ThreadingHTTPServer((a.bind, a.port), handler(a.dir, set(a.allow))).serve_forever()


if __name__ == '__main__':
    sys.exit(main())

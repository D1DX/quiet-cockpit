#!/usr/bin/env python3
"""Serves the built pages of one folder, read-only, on one address, to the clients it is told to trust.

  serve.py --dir <folder> --bind <address> --port <n> [--allow <address> ...] [--same-user] [--user <name> ...] [--refresh <command>]

--allow trusts a client address: use it on a private network address (a tailnet one), where the network proves who a client is.
--same-user trusts a local client whose socket belongs to the user this server runs as (Linux): with --bind 127.0.0.1,
only that user's own programs (a browser it runs, say) can read the pages.
--user <name> trusts a local client of that other user the same way, so one user's server can serve another user's browser.
Any other client gets 403.
--refresh <command> lets a trusted client rebuild the pages: GET /refresh answers 204 (so a page shows its Refresh button),
and POST /refresh runs the command (fixed at start; nothing from the request reaches it), answering 200 when it exits 0.
A press while a refresh runs waits for that one instead of starting another. Otherwise only GET and HEAD are answered.
"""
import argparse, functools, http.server, os, pwd, subprocess, sys, threading


def socket_uid(ip, port, table='/proc/net/tcp'):
    """The uid owning the local IPv4 socket ip:port, from the kernel's socket table; None when it is not there."""
    want = '%s:%04X' % (''.join('%02X' % int(b) for b in reversed(ip.split('.'))), port)
    with open(table) as f:
        for line in f.readlines()[1:]:
            col = line.split()
            if col[1] == want:
                return int(col[7])
    return None


def handler(folder, allowed, uids=frozenset(), uid_of=socket_uid, refresh=None, timeout=900):
    lock = threading.Lock()

    class H(http.server.SimpleHTTPRequestHandler):
        def _allowed(self):
            ip, port = self.client_address[:2]
            if ip in allowed or (uids and uid_of(ip, port) in uids):
                return True
            self.send_error(403)
            return False

        def do_GET(self):
            if not self._allowed():
                return
            if self.path.split('?')[0] == '/refresh':
                self.send_response(204 if refresh else 404)
                self.end_headers()
                return
            super().do_GET()

        def do_POST(self):
            if not self._allowed():
                return
            if self.path.split('?')[0] != '/refresh' or not refresh:
                self.send_error(404)
                return
            if not lock.acquire(blocking=False):
                with lock:   # a refresh was already running: its result is this press's result
                    pass
                self.send_response(200)
                self.end_headers()
                return
            try:
                p = subprocess.run(refresh, shell=True, capture_output=True, text=True, timeout=timeout)
                ok, why = p.returncode == 0, (p.stderr or '').strip().splitlines()[-1:]
            except subprocess.TimeoutExpired:
                ok, why = False, ['timed out']
            finally:
                lock.release()
            if ok:
                self.send_response(200)
                self.end_headers()
            else:
                self.send_error(500, 'refresh failed: ' + ' '.join(why))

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
    ar.add_argument('--allow', action='append', default=[])
    ar.add_argument('--same-user', action='store_true')
    ar.add_argument('--user', action='append', default=[])
    ar.add_argument('--refresh')
    a = ar.parse_args(argv)
    if not a.allow and not a.same_user and not a.user:
        ar.error('name the clients to trust: --allow, --same-user and/or --user')
    uids = {pwd.getpwnam(n).pw_uid for n in a.user} | ({os.getuid()} if a.same_user else set())
    http.server.ThreadingHTTPServer((a.bind, a.port), handler(a.dir, set(a.allow), frozenset(uids), refresh=a.refresh)).serve_forever()


if __name__ == '__main__':
    sys.exit(main())

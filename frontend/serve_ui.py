"""Serve the built MPCR frontend (dist/) and forward /api and /admin to the Django backend.

For a server without Node or IIS: only Python's standard library is used.

    python serve_ui.py                      # http://localhost:8080, backend at 127.0.0.1:8000
    python serve_ui.py --port 80 --backend http://127.0.0.1:8000

For permanent use IIS is the better choice (see the deployment guide); this is fine for testing
and for a small plant network.
"""
import argparse
import http.client
import mimetypes
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

DIST = Path(__file__).resolve().parent / 'dist'
FORWARD = ('/api/', '/admin/', '/static/')
HOP_HEADERS = {'connection', 'keep-alive', 'transfer-encoding', 'te', 'trailer', 'upgrade',
               'proxy-authorization', 'proxy-authenticate', 'host'}
mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('image/svg+xml', '.svg')


class Handler(BaseHTTPRequestHandler):
    backend = urlsplit('http://10.244.64.131:8002')

    def do_GET(self):
        self.route()

    def do_HEAD(self):
        self.route()

    def do_POST(self):
        self.proxy()

    def do_PUT(self):
        self.proxy()

    def do_PATCH(self):
        self.proxy()

    def do_DELETE(self):
        self.proxy()

    def do_OPTIONS(self):
        self.proxy()

    def route(self):
        if self.path.startswith(FORWARD) or self.path in ('/api', '/admin'):
            self.proxy()
        else:
            self.static()

    def static(self):
        rel = urlsplit(self.path).path.lstrip('/')
        file = (DIST / rel).resolve()
        if not rel or not file.is_file() or DIST not in file.parents:
            file = DIST / 'index.html'  # the React app handles its own routes
        body = file.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', mimetypes.guess_type(file.name)[0] or 'application/octet-stream')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-cache' if file.name == 'index.html' else 'max-age=86400')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def proxy(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        headers['Host'] = self.backend.netloc
        headers['X-Forwarded-For'] = self.client_address[0]
        headers['X-Forwarded-Host'] = self.headers.get('Host', '')
        conn = http.client.HTTPConnection(self.backend.hostname, self.backend.port or 80, timeout=60)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except OSError as exc:
            msg = f'Backend not reachable at {self.backend.geturl()}: {exc}'.encode()
            self.send_response(502)
            self.send_header('Content-Type', 'text/plain')
            self.send_header('Content-Length', str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        finally:
            conn.close()
        self.send_response(resp.status, resp.reason)
        for k, v in resp.getheaders():
            if k.lower() not in HOP_HEADERS and k.lower() != 'content-length':
                self.send_header(k, v)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def log_message(self, fmt, *args):
        if not self.path.startswith('/assets/'):
            sys.stderr.write('%s %s\n' % (self.address_string(), fmt % args))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=8080)
    ap.add_argument('--backend', default='http://10.244.64.131:8002')
    args = ap.parse_args()
    if not (DIST / 'index.html').is_file():
        sys.exit(f'{DIST / "index.html"} not found: run "npm run build" (on a PC with Node) and copy dist here.')
    Handler.backend = urlsplit(args.backend)
    print(f'R-MPCR UI on http://localhost:{args.port}  (dist: {DIST}, backend: {args.backend})')
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()

"""Codex Token Monitor: local-only, dependency-free HTTP server."""
import json
import mimetypes
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
from codex_parser import Monitor

STATIC = Path(__file__).parent / 'static'


def make_server(monitor, port=8765):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass  # URLs can include local conversation identifiers.

        def respond(self, status, body, content_type):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; connect-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            # Reject DNS rebinding and cross-origin reads. No CORS, remote assets or writes.
            if self.headers.get('Host', '') not in (f'localhost:{self.server.server_port}', f'127.0.0.1:{self.server.server_port}'):
                self.respond(403, b'Local host required', 'text/plain'); return
            route = urlsplit(self.path).path
            if route in ('/api/overview', '/api/refresh'):
                if route == '/api/refresh':
                    monitor.refresh()
                payload = monitor.snapshot()
            elif route.startswith('/api/conversations/'):
                payload = monitor.snapshot(unquote(route[len('/api/conversations/'):]))
                if payload is None:
                    self.respond(404, b'Conversation not found', 'text/plain'); return
            else:
                names = {'/': 'index.html', '/index.html': 'index.html', '/style.css': 'style.css', '/app.js': 'app.js', '/favicon.png': 'favicon.png', '/favicon.ico': 'favicon.ico'}
                if route not in names:
                    self.respond(404, b'Not found', 'text/plain'); return
                path = STATIC / names[route]
                mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
                self.respond(200, path.read_bytes(), mime + ('; charset=utf-8' if mime.startswith('text/') or mime in ('application/javascript', 'application/x-javascript') else '')); return
            self.respond(200, json.dumps(payload, ensure_ascii=True).encode(), 'application/json; charset=utf-8')
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    return server


def main():
    monitor = Monitor()
    try:
        server = make_server(monitor)
    except OSError as e:
        print(f'Cannot start Codex Token Monitor on 127.0.0.1:8765: {e.strerror}.')
        print('If port 8765 is occupied, stop the other process and try again.')
        return 1
    monitor.refresh()
    stop = threading.Event()

    def poll():
        while not stop.wait(3):
            try:
                monitor.refresh()
            except Exception as e:
                # Keep serving last good data; do not print sensitive record contents.
                with monitor.lock:
                    monitor.data['errors'] = [f'Refresh failed ({type(e).__name__}); showing last good data.']
    worker = threading.Thread(target=poll, daemon=True)
    worker.start()
    print('Codex Token Monitor: http://localhost:8765', flush=True)
    print(f'Reading {len(monitor.files)} session files. Refreshing every 3 seconds. Stop with Ctrl+C.', flush=True)
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print('\nStopping Codex Token Monitor.')
    finally:
        stop.set()
        server.server_close()
        worker.join()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

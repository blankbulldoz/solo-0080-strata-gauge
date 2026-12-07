from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

from ..model.errors import GaugeError
from ..model.layers import canonical
from ..store.database import Database
from .codec import request_body
from .routes import route_request

_STATIC = Path(__file__).resolve().parents[1] / 'static'
_FILES = {'/': ('index.html', 'text/html; charset=utf-8'), '/gauge.css': ('gauge.css', 'text/css; charset=utf-8'),
          '/desk.js': ('desk.js', 'text/javascript; charset=utf-8'), '/drawing.js': ('drawing.js', 'text/javascript; charset=utf-8'),
          '/requests.js': ('requests.js', 'text/javascript; charset=utf-8'), '/actions.js': ('actions.js', 'text/javascript; charset=utf-8')}


class Server(ThreadingHTTPServer):
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def emit(self, status, content, extra=None, media='application/json; charset=utf-8'):
        self.send_response(status)
        self.send_header('Content-Type', media)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(content)

    def handle_request(self, method):
        try:
            parsed = urlsplit(self.path)
        except ValueError:
            self.emit(400, canonical({'error': 'invalid', 'message': '无法识别请求地址。'}))
            return
        if method == 'GET' and parsed.path in _FILES:
            filename, media = _FILES[parsed.path]
            self.emit(200, (_STATIC / filename).read_bytes(), media=media)
            return
        try:
            body = request_body(self.headers, self.rfile, parsed.path) if method == 'POST' else None
            status, reply, headers = route_request(self.server.database, method, parsed.path, parsed.query, body)
        except GaugeError as exc:
            reply = {'error': exc.code, 'message': str(exc)}
            if exc.details:
                reply.update(exc.details)
            status, reply, headers = exc.status, reply, {}
        except sqlite3.OperationalError as exc:
            if getattr(exc, 'sqlite_errorcode', 0) & 255 not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            status, reply, headers = 503, {'error': 'busy', 'message': '卷仓繁忙，请稍后重试。'}, {}
        self.emit(status, canonical(reply), headers)

    def do_GET(self):
        self.handle_request('GET')

    def do_POST(self):
        self.handle_request('POST')


def make_server(port, db_path):
    database = Database(db_path)
    server = Server(('127.0.0.1', port), Handler)
    server.database = database
    return server

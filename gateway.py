# -*- coding: utf-8 -*-
"""
Beibei Gateway - Host 路由网关 (Windows / Python 3.11)
-----------------------------------------------------------
在 80 端口接管流量，按 Host 头分流：

  chongqingbeibei.top / www.chongqingbeibei.top
        -> 直接从 C:\\beibei-homepage 提供静态主页（带 ETag / Cache-Control / gzip）
  其它 (IP 直访、Kronos 域名)
        -> 反向代理到 127.0.0.1:7070 (Kronos Flask)

部署：计划任务 "Beibei Gateway" 常驻，netsh portproxy 80 -> 8099
"""
import http.server
import socketserver
import urllib.parse
import http.client
import sys
import threading
import time
import os
import gzip
import hashlib
import io

LISTEN_HOST = '0.0.0.0'
LISTEN_PORT = 8099

ROOT = r'C:\beibei-homepage'
SITE_HOSTS = {
    'chongqingbeibei.top',
    'www.chongqingbeibei.top',
}
KRONOS = ('127.0.0.1', 7070)

HOP_BY_HOP = {
    'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
    'te', 'trailers', 'transfer-encoding', 'upgrade', 'content-encoding',
    'content-length',
}

MIME = {
    '.html': 'text/html; charset=utf-8',
    '.css': 'text/css; charset=utf-8',
    '.js': 'application/javascript; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
    '.gif': 'image/gif', '.webp': 'image/webp', '.svg': 'image/svg+xml',
    '.ico': 'image/x-icon', '.mp4': 'video/mp4', '.webm': 'video/webm',
    '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf',
    '.txt': 'text/plain; charset=utf-8',
}

log_lock = threading.Lock()
_etag_cache = {}


def log(msg):
    with log_lock:
        sys.stdout.write('[%s] %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
        sys.stdout.flush()


def is_site(host_header):
    h = (host_header or '').split(':')[0].strip().lower()
    return h in SITE_HOSTS, h


def etag_for(path, st):
    key = path
    v = _etag_cache.get(key)
    tag = 'W/"%s-%d-%d"' % (hashlib.md5(key.encode()).hexdigest()[:10],
                            int(st.st_mtime), st.st_size)
    return tag


# --------------------------------------------------------------- 静态主页
def serve_static(handler, path):
    rel = urllib.parse.unquote(path.split('?')[0]).lstrip('/')
    if rel == '':
        rel = 'index.html'
    full = os.path.normpath(os.path.join(ROOT, rel))
    if not full.lower().startswith(os.path.normpath(ROOT).lower()):
        handler.send_error(403)
        return True
    if os.path.isdir(full):
        full = os.path.join(full, 'index.html')
    if not os.path.isfile(full):
        return False

    ext = os.path.splitext(full)[1].lower()
    ctype = MIME.get(ext, 'application/octet-stream')
    with open(full, 'rb') as f:
        raw = f.read()

    etag = etag_for(full, os.stat(full))
    inm = handler.headers.get('If-None-Match')
    if inm and inm.strip() == etag:
        handler.send_response(304)
        handler.send_header('ETag', etag)
        handler.send_header('Content-Length', '0')
        handler.end_headers()
        return True

    gz = False
    accept = (handler.headers.get('Accept-Encoding') or '').lower()
    if 'gzip' in accept and (ext in ('.html', '.css', '.js', '.json', '.svg', '.txt')) \
            and len(raw) > 1024:
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode='wb', compresslevel=6, mtime=0) as g:
            g.write(raw)
        raw = buf.getvalue()
        gz = True

    handler.send_response(200)
    handler.send_header('Content-Type', ctype)
    handler.send_header('Content-Length', str(len(raw)))
    handler.send_header('ETag', etag)
    handler.send_header('Cache-Control', 'public, max-age=86400' if ext != '.html'
                        else 'public, max-age=600')
    if gz:
        handler.send_header('Content-Encoding', 'gzip')
    handler.end_headers()
    handler.wfile.write(raw)
    return True


# --------------------------------------------------------------- Kronos 反代
def proxy_kronos(handler, method):
    host_header = handler.headers.get('Host', '')
    up_host, up_port = KRONOS
    path = handler.path if handler.path.startswith('/') else '/' + handler.path

    length = handler.headers.get('Content-Length')
    body = None
    if length:
        try:
            n = int(length)
            body = handler.rfile.read(n) if n > 0 else b''
        except Exception:
            body = b''

    headers = {}
    for k, v in handler.headers.items():
        if k.lower() in HOP_BY_HOP:
            continue
        headers[k] = v
    headers['Host'] = '%s:%d' % (up_host, up_port)
    headers['X-Forwarded-Host'] = host_header
    headers['X-Forwarded-For'] = handler.client_address[0]
    headers['X-Forwarded-Proto'] = 'http'
    headers['X-Real-IP'] = handler.client_address[0]
    headers['Connection'] = 'close'

    conn = None
    try:
        conn = http.client.HTTPConnection(up_host, up_port, timeout=180)
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        status = resp.status
        rheaders = resp.getheaders()
    except Exception as e:
        log('ERR upstream %s -> %s:%d %s' % (path, up_host, up_port, e))
        msg = ('<html><head><meta charset="utf-8"><title>502</title></head>'
               '<body style="font-family:-apple-system,sans-serif;padding:60px">'
               '<h2>502 Kronos 服务暂时不可用</h2></body></html>')
        handler.send_response(502)
        handler.send_header('Content-Type', 'text/html; charset=utf-8')
        handler.send_header('Content-Length', str(len(msg)))
        handler.end_headers()
        handler.wfile.write(msg.encode('utf-8'))
        return

    out = {}
    for k, v in rheaders:
        if k.lower() in HOP_BY_HOP:
            continue
        out[k] = v

    # Location 改写回原始 Host（Flask 会生成 127.0.0.1:7070 的绝对地址）
    if 'Location' in out and host_header:
        try:
            pu = urllib.parse.urlsplit(out['Location'])
            nh = (pu.hostname or '').lower()
            if pu.netloc and nh in ('127.0.0.1', 'localhost', '0.0.0.0', up_host.lower()):
                rest = pu.path or '/'
                if pu.query:
                    rest += '?' + pu.query
                if pu.fragment:
                    rest += '#' + pu.fragment
                out['Location'] = 'http://%s%s' % (host_header, rest)
        except Exception:
            pass

    handler.send_response(status)
    for k, v in out.items():
        handler.send_header(k, v)
    handler.send_header('Content-Length', str(len(data)))
    handler.send_header('Connection', 'close')
    handler.end_headers()
    if method != 'HEAD':
        handler.wfile.write(data)
    log('%s %s host=%s -> kronos status=%s len=%d'
        % (method, path, host_header or '-', status, len(data)))
    try:
        conn.close()
    except Exception:
        pass


# --------------------------------------------------------------- Handler
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'BeibeiGateway/1.0'

    def log_message(self, fmt, *args):
        pass

    def _handle(self, method):
        site, hname = is_site(self.headers.get('Host', ''))
        # 静态主页只响应 GET/HEAD，其余方法透传给后端
        if site and method in ('GET', 'HEAD'):
            if serve_static(self, self.path):
                return
            # 静态未命中 -> 交给 Kronos 兜底
        proxy_kronos(self, method)

    def do_GET(self):
        self._handle('GET')

    def do_HEAD(self):
        self._handle('HEAD')

    def do_POST(self):
        self._handle('POST')

    def do_PUT(self):
        self._handle('PUT')

    def do_DELETE(self):
        self._handle('DELETE')

    def do_PATCH(self):
        self._handle('PATCH')

    def do_OPTIONS(self):
        self._handle('OPTIONS')


class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


if __name__ == '__main__':
    srv = ThreadedServer((LISTEN_HOST, LISTEN_PORT), Handler)
    log('Gateway up %s:%d  root=%s  site_hosts=%s  kronos=%s'
        % (LISTEN_HOST, LISTEN_PORT, ROOT, sorted(SITE_HOSTS), KRONOS))
    srv.serve_forever()

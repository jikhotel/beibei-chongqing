#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""山城问答墙 · 后端服务（Python 标准库 + SQLite，无第三方依赖）
公开页: /qa/
管理页: /qa/console/  (需登录)
"""
import os, json, sqlite3, hashlib, secrets, time, mimetypes, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, 'data')
UPLOAD_DIR = os.path.join(DATA_DIR, 'uploads')
DB_PATH = os.path.join(DATA_DIR, 'qa.db')
os.makedirs(UPLOAD_DIR, exist_ok=True)

# 管理员凭证（PBKDF2 哈希，明文不落盘）
ADMIN_USER = 'beibei'
ADMIN_SALT = 'a5f4ce65b98c4ffebb79a0b83140422c'
ADMIN_HASH = 'd9663ce266a54db0b32ec2ec6a97efae6ae20c59883a15d1eb4531bf9f4fc23b'

# 会话（内存，重启失效）
SESSIONS = {}

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS posts(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nickname TEXT NOT NULL,
            content TEXT NOT NULL,
            avatar TEXT,
            image TEXT,
            pinned INTEGER DEFAULT 0,
            reply TEXT,
            reply_image TEXT,
            created TEXT NOT NULL,
            ip TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS stats(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL,
            detail TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS counters(
            key TEXT PRIMARY KEY, value INTEGER DEFAULT 0
        )''')
        for k in ('views','clicks','submits'):
            c.execute('INSERT OR IGNORE INTO counters(key,value) VALUES(?,0)', (k,))
        # 置顶经典帖（首次）
        if c.execute('SELECT COUNT(*) FROM posts').fetchone()[0] == 0:
            now = datetime.now().strftime('%Y-%m-%d %H:%M')
            seeds = [
                ('山城土著·老周', '第一次来重庆，3天还是4天合适？不想每天换酒店。',
                 '🎒', '', 1,
                 '3天足够走完市区精华；想加武隆天坑和仙女山就4天，住市区不换酒店，我带的团都这么安排～', ''),
                ('火锅一级运动员', '洪崖洞几点去人最少？拍照机位在哪？',
                 '🌶️', '', 1,
                 '19点亮灯，但18点半就去11楼马路对面占位，能拍到亮灯瞬间；千厮门桥上拍全景更绝。', ''),
                ('轻轨穿楼观察员', '长江索道要提前约吗？现场排多久？',
                 '🚝', '', 1,
                 '要约！小程序提前买，旺季现场排队一小时起。傍晚那趟能看到两岸亮灯，最值。', ''),
            ]
            for nick, content, avatar, image, pinned, reply, rimg in seeds:
                c.execute('INSERT INTO posts(nickname,content,avatar,image,pinned,reply,reply_image,created) VALUES(?,?,?,?,?,?,?,?)',
                          (nick, content, avatar, image, pinned, reply, rimg, now))
    return

init_db()

def now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), 120000).hex()

def new_token():
    return secrets.token_urlsafe(24)

def json_resp(self, data, code=200):
    body = json.dumps(data, ensure_ascii=False).encode('utf-8')
    self.send_response(code)
    self.send_header('Content-Type', 'application/json; charset=utf-8')
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-store')
    self.end_headers()
    self.wfile.write(body)

def file_resp(self, path, ctype=None):
    if not os.path.isfile(path):
        self.send_error(404); return
    ctype = ctype or mimetypes.guess_type(path)[0] or 'application/octet-stream'
    with open(path, 'rb') as f:
        body = f.read()
    self.send_response(200)
    self.send_header('Content-Type', ctype)
    self.send_header('Content-Length', str(len(body)))
    self.send_header('Cache-Control', 'no-cache')
    self.end_headers()
    self.wfile.write(body)

class Handler(BaseHTTPRequestHandler):
    server_version = 'QAServer/1.0'

    # 把模块级辅助函数绑定为方法，兼容 self.xxx 调用
    json_resp = json_resp
    file_resp = file_resp

    def log_message(self, fmt, *args):
        pass  # 静默，避免日志噪音

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        q = urllib.parse.parse_qs(parsed.query)

        if path in ('/qa/', '/qa'):
            self.track('views', 'page')
            file_resp(self, os.path.join(HERE, 'index.html'), 'text/html; charset=utf-8')
            return
        if path == '/qa/console':
            self.track('views', 'console')
            file_resp(self, os.path.join(HERE, 'console.html'), 'text/html; charset=utf-8')
            return
        if path == '/qa/api/posts':
            with db() as c:
                rows = c.execute('SELECT id,nickname,content,avatar,image,pinned,reply,reply_image,created FROM posts ORDER BY pinned DESC,id DESC').fetchall()
            self.json_resp({'ok': True, 'posts': [dict(r) for r in rows]})
            return
        if path == '/qa/api/stats':
            if not self.authed():
                self.json_resp({'ok': False, 'error': 'unauthorized'}, 401); return
            with db() as c:
                counts = {r['key']: r['value'] for r in c.execute('SELECT key,value FROM counters')}
                total = c.execute('SELECT COUNT(*) FROM posts').fetchone()[0]
                today = datetime.now().strftime('%Y-%m-%d')
                today_views = c.execute("SELECT COUNT(*) FROM stats WHERE kind='views' AND ts LIKE ?", (today+'%',)).fetchone()[0]
                last7 = []
                for i in range(6, -1, -1):
                    d = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
                    v = c.execute("SELECT COUNT(*) FROM stats WHERE kind='views' AND ts LIKE ?", (d+'%',)).fetchone()[0]
                    last7.append({'date': d, 'views': v})
            self.json_resp({'ok': True, 'counts': counts, 'posts': total, 'today_views': today_views, 'last7': last7})
            return
        if path == '/qa/api/check':
            self.json_resp({'ok': True, 'authed': self.authed()})
            return
        if path.startswith('/qa/uploads/'):
            name = os.path.basename(path)
            file_resp(self, os.path.join(UPLOAD_DIR, name))
            return
        self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get('Content-Length', 0))
        raw = self.rfile.read(length) if length else b'{}'
        try:
            data = json.loads(raw.decode('utf-8')) if raw else {}
        except Exception:
            data = {}

        if path == '/qa/api/track':
            kind = data.get('kind', 'clicks')
            self.track(kind, data.get('detail', ''))
            self.json_resp({'ok': True}); return

        if path == '/qa/api/post':
            nick = (data.get('nickname') or '').strip()
            content = (data.get('content') or '').strip()
            if not content or len(content) > 500:
                self.json_resp({'ok': False, 'error': '内容为空或过长'}, 400); return
            if not nick:
                nick = '匿名山友#' + secrets.token_hex(2)
            if len(nick) > 20:
                nick = nick[:20]
            image = self.save_image(data.get('image'))
            ip = self.headers.get('X-Forwarded-For', self.client_address[0]).split(',')[0].strip()
            with db() as c:
                c.execute('INSERT INTO posts(nickname,content,avatar,image,created,ip) VALUES(?,?,?,?,?,?)',
                          (nick, content, data.get('avatar', ''), image, now(), ip))
            self.bump('submits')
            self.json_resp({'ok': True}); return

        if path == '/qa/api/login':
            user = data.get('user', '')
            pw = data.get('password', '')
            if user == ADMIN_USER and secrets.compare_digest(hash_pw(pw, ADMIN_SALT), ADMIN_HASH):
                token = new_token()
                SESSIONS[token] = time.time() + 3600 * 8
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Set-Cookie', 'qa_sid=' + token + '; Path=/qa; HttpOnly; SameSite=Lax; Max-Age=28800')
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
            else:
                self.json_resp({'ok': False, 'error': '账号或密码错误'}, 401)
            return

        if path == '/qa/api/logout':
            token = self.token()
            SESSIONS.pop(token, None)
            self.json_resp({'ok': True}); return

        # 以下需登录
        if not self.authed():
            self.json_resp({'ok': False, 'error': 'unauthorized'}, 401); return

        if path == '/qa/api/pin':
            pid = data.get('id')
            val = 1 if data.get('pinned') else 0
            with db() as c:
                c.execute('UPDATE posts SET pinned=? WHERE id=?', (val, pid))
            self.json_resp({'ok': True}); return

        if path == '/qa/api/reply':
            pid = data.get('id')
            reply = (data.get('reply') or '').strip()
            rimg = self.save_image(data.get('image'))
            with db() as c:
                if rimg:
                    c.execute('UPDATE posts SET reply=?,reply_image=? WHERE id=?', (reply or '贝贝已回复，详见图片', rimg, pid))
                else:
                    c.execute('UPDATE posts SET reply=? WHERE id=?', (reply, pid))
            self.json_resp({'ok': True}); return

        if path == '/qa/api/delete':
            pid = data.get('id')
            with db() as c:
                c.execute('DELETE FROM posts WHERE id=?', (pid,))
            self.json_resp({'ok': True}); return

        if path == '/qa/api/upload':
            name = self.save_image(data.get('image'))
            if name:
                self.json_resp({'ok': True, 'url': '/qa/uploads/' + name})
            else:
                self.json_resp({'ok': False, 'error': '图片格式不支持或过大'}, 400)
            return

        self.send_error(404)

    def token(self):
        cookie = self.headers.get('Cookie', '')
        for part in cookie.split(';'):
            k, _, v = part.strip().partition('=')
            if k == 'qa_sid':
                return v
        return ''

    def authed(self):
        t = self.token()
        exp = SESSIONS.get(t, 0)
        if exp > time.time():
            return True
        if t:
            SESSIONS.pop(t, None)
        return False

    def save_image(self, b64data):
        """保存 base64 图片，返回文件名；无或非法返回 None"""
        if not b64data:
            return None
        try:
            import base64
            if ',' in b64data and b64data.strip().startswith('data:'):
                b64data = b64data.split(',', 1)[1]
            raw = base64.b64decode(b64data)
            if len(raw) > 3 * 1024 * 1024:
                return None
            # 简单魔数校验
            ext = None
            if raw[:3] == b'\xff\xd8\xff': ext = '.jpg'
            elif raw[:8] == b'\x89PNG\r\n\x1a\n': ext = '.png'
            elif raw[:6] in (b'GIF87a', b'GIF89a'): ext = '.gif'
            elif raw[:4] == b'RIFF' and raw[8:12] == b'WEBP': ext = '.webp'
            if not ext:
                return None
            name = secrets.token_hex(12) + ext
            with open(os.path.join(UPLOAD_DIR, name), 'wb') as f:
                f.write(raw)
            return name
        except Exception:
            return None

    def track(self, kind, detail=''):
        with db() as c:
            c.execute('INSERT INTO stats(ts,kind,detail) VALUES(?,?,?)', (now(), kind, detail[:100]))

    def bump(self, key):
        with db() as c:
            c.execute('UPDATE counters SET value=value+1 WHERE key=?', (key,))

if __name__ == '__main__':
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8095
    print('QA server on 127.0.0.1:%d, data=%s' % (port, DATA_DIR))
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()

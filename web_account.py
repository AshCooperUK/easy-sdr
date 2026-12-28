"""Optional single-admin login for a direct Docker receiver behind the HTTPS proxy."""
from collections import deque
import contextlib
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import tempfile
import threading
import time


def private_write(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        try:
            f.write(value.encode())
            f.close()
            os.replace(f.name,path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(f.name)


class Account:
    lifetime = 24*3600

    def __init__(self,folder,origins):
        self.origins = origins
        self.lock = threading.RLock()
        self.sessions = {}
        self.failures = deque()
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        recovery = folder/'admin-token'
        if not recovery.exists():
            private_write(recovery,secrets.token_urlsafe(32)+'\n')
        self.token = recovery.read_bytes().strip()
        if len(self.token)<32:
            raise ValueError('Invalid admin token file')
        self.password = folder/'admin-password.json'

    @staticmethod
    def cookie(headers):
        cookies = SimpleCookie()
        try:
            cookies.load(headers.get('Cookie',''))
            return cookies['easy_sdr_session'].value
        except (KeyError,CookieError):
            return ''

    def valid(self,sid):
        with self.lock:
            issued = self.sessions.get(sid)
            return issued is not None and time.monotonic()-issued < self.lifetime

    @staticmethod
    def derive(secret,salt):
        return hashlib.pbkdf2_hmac('sha256',secret,salt,600000).hex()

    def login(self,secret):
        with self.lock:
            now = time.monotonic()
            while self.failures and now-self.failures[0]>=60:
                self.failures.popleft()
            if len(self.failures)>=10:
                return 429,'Too many attempts. Try again in a minute.'
            valid = hmac.compare_digest(self.token,secret.encode())
            if not valid and self.password.exists():
                try:
                    saved = json.loads(self.password.read_text())
                    valid = hmac.compare_digest(self.derive(secret.encode(),bytes.fromhex(saved['salt'])),saved['hash'])
                except (TypeError,KeyError,ValueError):
                    valid = False  # The server token can still reset the password.
            if not valid:
                self.failures.append(now)
                return 401,'Incorrect password or admin token.'
            self.failures.clear()
            self.sessions = {k:v for k,v in self.sessions.items() if now-v<self.lifetime}
            if len(self.sessions)>=128:
                self.sessions.pop(next(iter(self.sessions)))
            sid = secrets.token_urlsafe(32)
            self.sessions[sid] = now
            return 200,sid

    def change(self,sid,secret):
        with self.lock:
            if not self.valid(sid) or time.monotonic()-self.sessions[sid]>600:
                return 401,'Sign out and sign in again before changing your password.'
            if not 12<=len(secret)<=256 or not secret.strip():
                return 400,'Use 12 to 256 characters.'
            salt = secrets.token_bytes(16)
            private_write(self.password,json.dumps(dict(salt=salt.hex(),hash=self.derive(secret.encode(),salt))))
            self.sessions = {sid:self.sessions[sid]}
            return 200,'Password saved. Other sessions have been signed out.'


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,status,message='',cookie=None):
        body = json.dumps(dict(message=message)).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        if cookie is not None:
            age = self.server.account.lifetime if cookie else 0
            secure = '; Secure' if self.headers['Origin'].startswith('https://') else ''
            self.send_header('Set-Cookie',f'easy_sdr_session={cookie}; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}{secure}')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/account/recordings') and getattr(self.server,'activity',None):
            return self.server.activity.get(self)
        self.reply(404)

    do_HEAD = do_GET

    def do_POST(self):
        account = self.server.account
        origin = self.headers.get('Origin','')
        if (origin not in account.origins or origin.split('://',1)[1]!=self.headers.get('Host')
                or self.headers.get_content_type()!='application/json'):
            return self.reply(403,'Invalid origin or request type.')
        try:
            length = int(self.headers.get('Content-Length','0'))
            if not 0<length<=4096 or 'Transfer-Encoding' in self.headers:
                raise ValueError
            self.connection.settimeout(5)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data,dict) or not isinstance(data.get('secret',''),str):
                raise ValueError
            secret = data.get('secret','')
            secret.encode()
        except (ValueError,RecursionError):
            return self.reply(400,'Invalid request.')
        sid = account.cookie(self.headers)
        try:
            if self.path=='/account/recordings/delete' and getattr(self.server,'activity',None):
                if not account.valid(sid):
                    return self.reply(401,'Sign in again.')
                return self.server.activity.delete(self,data.get('id'))
            if self.path=='/account/login':
                status,result = account.login(secret)
                if status==200:
                    return self.reply(200,cookie=result)
                return self.reply(status,result)
            if self.path=='/account/logout':
                with account.lock:
                    account.sessions.pop(sid,None)
                return self.reply(200,cookie='')
            if self.path=='/account/password':
                return self.reply(*account.change(sid,secret))
        except OSError:
            return self.reply(503,'Could not access account storage.')
        self.reply(404)


def start(account,address,active,lock,stopping,data=None):
    # Only nginx can reach this port. Never publish 8081 on the host.
    server = ThreadingHTTPServer((address,8081),Handler)
    server.account = account
    if data is not None:
        from activity import Activity
        server.activity = Activity(data)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    def expire():
        while not stopping.wait(1):
            with lock:
                clients = list(active)
            for client in clients:
                if not account.valid(account.cookie(client.request.headers)):
                    with contextlib.suppress(OSError):
                        client.close(1008,'Sign in again')
    threading.Thread(target=expire,daemon=True).start()
    return server

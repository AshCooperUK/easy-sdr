"""Optional single-admin login for a direct Docker receiver behind the HTTPS proxy."""
from collections import deque
import contextlib
import hashlib
import html
from pathlib import Path
import hmac
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import re
import select
import socket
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


class RemoteLinks:
    """Persistent, channel-specific bearer links. Only an admin may issue or revoke."""
    def __init__(self,sharing,origin,path):
        self.sharing,self.origin,self.path = sharing,origin,path
        self.revoked = threading.Event()
        self.links = {}
        try:
            saved = json.loads(path.read_text())
            if isinstance(saved,dict):
                for key,row in saved.items():
                    if (key.isdecimal() and len(key)<=12 and isinstance(row,list) and len(row)==2
                            and isinstance(row[0],str) and re.fullmatch(r'[A-Za-z0-9_-]{43}',row[0])):
                        self.links[key] = row
        except (OSError,ValueError):
            pass  # Never accept a token that could not be loaded.

    @staticmethod
    def identity(item):
        return [item['mode'],item['hz'],item.get('sid')]

    def issue(self,key):
        with self.sharing.lock:
            server = self.sharing.server
            if not server or not self.sharing.rtsp:
                return 409,'Enable streaming and RTSP first.'
            item = server.catalogue().items.get(key) if type(key) is int else None
            if not item:
                return 404,'Select an available channel.'
            key = str(key)
            identity = self.identity(item)
            if key not in self.links or self.links[key][1]!=identity:
                updated = {**self.links,key:[secrets.token_urlsafe(32),identity]}
                private_write(self.path,json.dumps(updated))
                self.links = updated
            return 200,f'{self.origin}/account/live/{key}/{self.links[key][0]}.ts'

    def refresh(self):
        with self.sharing.lock:
            private_write(self.path,'{}')
            self.links = {}
            self.revoked.set()
            self.revoked = threading.Event()
        return 200,'Remote tokens refreshed. Copy new links for your devices.'

    def resolve(self,path,host):
        match = re.fullmatch(r'/account/live/([0-9]{1,12})/([A-Za-z0-9_-]{43})[.]ts',path)
        if not match or 'https://'+host!=self.origin:
            return
        key,token = match.groups()
        with self.sharing.lock:
            record = self.links.get(key)
            server = self.sharing.server
            if not server or not self.sharing.rtsp or not record or not hmac.compare_digest(record[0],token):
                return
            item = server.catalogue().items.get(int(key))
            if item and record[1]==self.identity(item):
                return server.hub,dict(item,remote_https=True),self.revoked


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
        if self.command!='HEAD':
            self.wfile.write(body)

    def player_page(self,item):
        nonce = secrets.token_urlsafe(24)
        page = Path(__file__).with_name('remote_player.html').read_text(encoding='utf8')
        body = page.replace('@nonce@',nonce).replace('@channel@',html.escape(item['name'])).encode()
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','private, no-store')
        self.send_header('Cloudflare-CDN-Cache-Control','no-store')
        self.send_header('Vary','Accept, Sec-Fetch-Dest')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Robots-Tag','noindex, nofollow, noarchive')
        self.send_header('Content-Security-Policy',
            f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
            "img-src data:; connect-src 'self'; media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        if self.command!='HEAD':
            self.wfile.write(body)

    def live(self,remote):
        mp4 = self.path.endswith('.mp4')
        path = self.path[:-4]+'.ts' if mp4 else self.path
        stream = remote.resolve(path,self.headers.get('Host',''))
        if not stream:
            return self.reply(404)
        hub,item,revoked = stream
        dest = self.headers.get('Sec-Fetch-Dest','').lower()
        accepts_html = any(part.split(';')[0].strip().lower()=='text/html'
                           for part in self.headers.get('Accept','').split(','))
        if not mp4 and (dest=='document' or (not dest and accepts_html)):
            return self.player_page(item)
        if mp4:
            item['browser_mp4'] = True
        self.connection.settimeout(8)
        self.close_connection = True
        started = False

        def output(chunk):
            nonlocal started
            if revoked.is_set():
                raise BrokenPipeError
            if not started:
                self.send_response(200)
                self.send_header('Content-Type','video/mp4' if mp4 else 'video/mp2t')
                self.send_header('Vary','Accept, Sec-Fetch-Dest')
                self.send_header('Cross-Origin-Resource-Policy','same-origin')
                self.send_header('Cache-Control','private, no-store, no-transform')
                self.send_header('Cloudflare-CDN-Cache-Control','no-store')
                self.send_header('Accept-Ranges','none')
                self.send_header('Connection','close')
                self.end_headers()
                started = True
            if chunk:
                self.wfile.write(chunk)

        def disconnected():
            try:
                return revoked.is_set() or (bool(select.select([self.connection],[],[],0)[0])
                    and not self.connection.recv(1,socket.MSG_PEEK))
            except OSError:
                return True

        try:
            if self.command=='HEAD':
                return output(None)
            hub.play(item,output,disconnected,client_ip=self.headers.get('X-Easy-SDR-Client',''))
            if not started:
                self.reply(503,'No signal')
        except OSError:
            pass

    def do_GET(self):
        if self.path.startswith('/account/live/') and getattr(self.server,'remote',None):
            return self.live(self.server.remote)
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
            if self.path in ('/account/remote-link','/account/refresh-links') and getattr(self.server,'remote',None):
                if not account.valid(sid):
                    return self.reply(401,'Sign in again.')
                if self.path=='/account/remote-link':
                    return self.reply(*self.server.remote.issue(data.get('channel')))
                if data.get('confirm') is not True:
                    return self.reply(400,'Confirm token refresh.')
                return self.reply(*self.server.remote.refresh())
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


def start(account,address,active,lock,stopping,data=None,sharing=None):
    # Only nginx can reach this port. Never publish 8081 on the host.
    server = ThreadingHTTPServer((address,8081),Handler)
    server.account = account
    origin = next((url for url in account.origins if url.startswith('https://')),None)
    server.remote = RemoteLinks(sharing,origin,account.password.with_name('remote-links.json')) if origin and sharing else None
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

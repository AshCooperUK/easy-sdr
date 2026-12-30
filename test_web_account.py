import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import scanner
import web_account


class LoginTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.origin = 'https://example.invalid'
        self.account = web_account.Account(self.path,[self.origin])
        self.token = (self.path/'admin-token').read_text().strip()

    def test_recovery_persistence_and_revocation(self):
        self.assertFalse(self.account.valid(''))
        self.assertEqual(self.account.change('bad','example-password')[0],401)
        sid = self.account.login(self.token)[1]
        second = self.account.login(self.token)[1]
        self.assertEqual(self.account.change(sid,'short')[0],400)
        self.assertEqual(self.account.change(sid,'example-password')[0],200)
        self.assertFalse(self.account.valid(second))
        self.assertTrue(self.account.valid(sid))
        self.assertNotIn('example-password',(self.path/'admin-password.json').read_text())
        account = web_account.Account(self.path,[self.origin])
        self.assertFalse(account.valid(sid))
        self.assertEqual(account.login('example-password')[0],200)
        recovery = account.login(self.token)[1]
        self.assertEqual(account.change(recovery,'different-password')[0],200)
        self.assertEqual(account.login('example-password')[0],401)
        account.sessions[recovery]-=601
        self.assertEqual(account.change(recovery,'another-password')[0],401)
        account.sessions[recovery]-=account.lifetime
        self.assertFalse(account.valid(recovery))

    def test_throttle(self):
        for _ in range(10):
            self.assertEqual(self.account.login('wrong')[0],401)
        self.assertEqual(self.account.login('wrong')[0],429)

    def test_dashboard_hosts_and_websockets(self):
        lan = '192.168.1.10:18085'
        public = 'example.invalid'
        alias = 'radio.lan:18085'
        sites = scanner.dashboard_origins(public,lan+', '+alias)
        self.assertEqual(sites,{public:self.origin,lan:'http://'+lan,alias:'http://'+alias})
        with self.assertRaises(ValueError):
            scanner.dashboard_origins(public,public)
        with self.assertRaises(ValueError):
            scanner.dashboard_origins('https://example.invalid',None)
        def respond(status,body):
            return SimpleNamespace(status=status,body=body,headers={'Content-Type':'text/plain'})
        def get(host,path='/',origin=None,cookie=''):
            headers = {'Host':host,'Cookie':cookie}
            if origin:
                headers['Origin'] = origin
            return scanner.request(SimpleNamespace(respond=respond),SimpleNamespace(headers=headers,path=path))
        with patch.multiple(scanner,DASHBOARDS=sites,ACCOUNT=self.account,ORIGINS=list(sites.values())):
            self.assertEqual(get('unlisted.invalid').status,403)
            cookie = 'easy_sdr_session='+self.account.login(self.token)[1]
            for host,ws,other in [(lan,'ws://',public),(alias,'ws://',lan),(public,'wss://',lan)]:
                self.assertIn('Sign in to Easy SDR',get(host).body)
                self.assertEqual(get(host,'/receivers',sites[host]).status,401)
                self.assertEqual(get(host,'/receivers',sites[other],cookie).status,403)
                self.assertIsNone(get(host,'/receivers',sites[host],cookie))
                for path in ('/','/check'):
                    result = get(host,path,cookie=cookie)
                    self.assertIn(f'data-stream="{host}"',result.body)
                    policy = result.headers['Content-Security-Policy']
                    self.assertIn(ws+host,policy)
                    self.assertNotIn(other,policy)

    def test_local_names_redirect_only_entry_pages_to_fixed_origin(self):
        address='192.168.1.10:18085'
        sites=scanner.dashboard_origins('example.invalid',address)
        def get(host,path='/',**headers):
            req=SimpleNamespace(path=path,headers=dict(headers,Host=host))
            conn=SimpleNamespace(respond=lambda status,_: SimpleNamespace(status=status,headers={}))
            return scanner.request(conn,req)
        with patch.multiple(scanner,DASHBOARDS=sites,BRIDGE=False):
            for name in ('RADIO','radio.lan','radio.home.arpa','my-server.local','box.unifi'):
                reply=get(name+':18085','/check')
                self.assertEqual(reply.status,302)
                self.assertEqual(reply.headers['Location'],'http://'+address+'/check')
            for name in ('unlisted.invalid:18085','radio.local:44','192.168.1.55:18085',
                         'radio.local@evil.lan:18085','evil.lan:18085/'):
                self.assertEqual(get(name).status,403)
            for path in ('/receivers','/library','/account/login','//bad.lan'):
                self.assertEqual(get('radio.lan:18085',path).status,403)
            self.assertEqual(get('radio.lan:18085',Upgrade='websocket').status,403)
        with patch.multiple(scanner,DASHBOARDS={},BRIDGE=False):
            reply=get('localhost:'+scanner.HOST.split(':')[1])
            self.assertEqual(reply.headers['Location'],scanner.URL+'/')

    def test_origin_rejection_cookie_and_logout(self):
        server = ThreadingHTTPServer(('127.0.0.1',0),web_account.Handler)
        server.account = self.account
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        def post(path,origin,cookie='',host='example.invalid'):
            c = http.client.HTTPConnection(*server.server_address,timeout=3)
            c.request('POST','/account/'+path,json.dumps(dict(secret=self.token)),
                      {'Host':host,'Origin':origin,'Cookie':cookie,'Content-Type':'application/json'})
            with c.getresponse() as response:
                return response.status,response.getheader('Set-Cookie','')
        self.assertEqual(post('login','https://bad.invalid')[0],403)
        self.account.origins.append('http://lan.invalid')
        self.assertEqual(post('login','http://lan.invalid')[0],403)
        status,cookie = post('login','http://lan.invalid',host='lan.invalid')
        self.assertEqual(status,200)
        self.assertNotIn('Secure',cookie)
        self.assertIn('HttpOnly',cookie)
        status,cookie = post('login',self.origin)
        self.assertEqual(status,200)
        for part in ('HttpOnly','Secure','SameSite=Strict'):
            self.assertIn(part,cookie)
        sid = self.account.cookie({'Cookie':cookie.split(';')[0]})
        self.assertTrue(self.account.valid(sid))
        self.assertEqual(post('logout',self.origin,cookie.split(';')[0])[0],200)
        self.assertFalse(self.account.valid(sid))

    def test_private_stream_lifecycle(self):
        address = self.path/'remote-links.json'
        items = {17:dict(name='A & <script>test</script>',mode='TV',hz=554000000,sid=17),18:dict(name='Radio',mode='NFM',hz=446006250)}
        ended = threading.Event()
        calls = []
        def play(item,write,stop,client_ip):
            calls.append((item['hz'],client_ip,item['remote_https']))
            write(b'test')
            for _ in range(150):
                if stop():
                    ended.set()
                    return
                threading.Event().wait(.02)
        hub = SimpleNamespace(play=play)
        sharing = SimpleNamespace(lock=threading.Lock(),rtsp=True,server=SimpleNamespace(
            catalogue=lambda:SimpleNamespace(items=items),hub=hub))
        server = ThreadingHTTPServer(('127.0.0.1',0),web_account.Handler)
        server.account = self.account
        def restart():
            server.remote = web_account.RemoteLinks(sharing,self.origin,address)
        restart()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        sid = self.account.login(self.token)[1]
        def request(method,path,body=None,cookie='',host='example.invalid',**headers):
            c = http.client.HTTPConnection(*server.server_address,timeout=5)
            self.addCleanup(c.close)
            c.request(method,path,json.dumps(body) if body else None,{'Host':host,
                'Content-Type':'application/json','Origin':self.origin,'Cookie':cookie,'X-Easy-SDR-Client':'192.0.2.2',**headers})
            return c.getresponse()
        def post(path,body,auth=True,status=200):
            response = request('POST','/account/'+path,body,'easy_sdr_session='+sid if auth else '')
            self.assertEqual(response.status,status)
            return json.loads(response.read())['message'].removeprefix(self.origin)
        post('remote-link',dict(channel=17),False,401)
        post('remote-link',dict(channel=999),status=404)
        post('refresh-links',dict(confirm=True),False,401)
        post('refresh-links',dict(confirm=False),status=400)
        path = post('remote-link',dict(channel=17))
        other = post('remote-link',dict(channel=18))
        restart()
        self.assertEqual(path,post('remote-link',dict(channel=17)))
        self.assertEqual(request('HEAD',path).status,200)
        mp4 = path[:-3]+'.mp4'
        for headers in ({'Accept':'text/html,application/xhtml+xml'},{'Sec-Fetch-Dest':'document'}):
            html = request('GET',path,**headers)
            self.assertEqual(html.status,200)
            self.assertEqual(html.getheader('Content-Type'),'text/html; charset=utf-8')
            self.assertIn('no-store',html.getheader('Cache-Control'))
            self.assertIn('nonce-',html.getheader('Content-Security-Policy'))
            page = html.read()
            self.assertIn(b'A &amp; &lt;script&gt;',page)
            self.assertNotIn(b'<script>test',page)
            self.assertNotIn(path.encode(),page)
        self.assertEqual(request('HEAD',mp4,Accept='text/html').getheader('Content-Type'),'video/mp4')
        self.assertEqual(request('HEAD',path,Accept='*/*').getheader('Content-Type'),'video/mp2t')
        self.assertEqual(request('GET',mp4.replace('/17/','/18/')).status,404)
        self.assertFalse(calls)
        self.assertEqual(request('GET',path.replace('/17/','/18/')).status,404)
        self.assertEqual(request('GET',path,host='other.invalid').status,404)
        self.assertEqual(request('GET',path+'?another').status,404)
        sharing.rtsp = False
        self.assertEqual(request('GET',path).status,404)
        sharing.rtsp = True
        items[17]['hz'] += 1
        self.assertEqual(request('GET',path).status,404)
        items[17]['hz'] -= 1
        stream = request('GET',path)
        self.assertEqual(stream.getheader('Content-Type'),'video/mp2t')
        self.assertIn('no-store',stream.getheader('Cache-Control'))
        self.assertEqual(stream.read(4),b'test')
        self.assertEqual(calls,[(554000000,'192.0.2.2',True)])
        post('refresh-links',dict(confirm=True))
        self.assertTrue(ended.wait(1))
        restart()
        self.assertEqual(request('GET',path).status,404)
        self.assertEqual(request('HEAD',other).status,404)
        self.assertEqual(request('GET',mp4).status,404)
        self.assertEqual(request('GET',path,Accept='text/html').status,404)
        self.assertNotEqual(path,post('remote-link',dict(channel=17)))

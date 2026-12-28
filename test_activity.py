"""Serve only completed library recordings, using temporary fixtures."""
import datetime as dt
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from websockets.sync.client import connect
from websockets.sync.server import serve
from websockets.exceptions import InvalidStatus

import recording
import remote_recording
import scanner
import web_account
from activity import Activity, ROOT


class ActivityTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.store=Activity(self.root)
        self.auth=web_account.Account(self.root/'login',['http://example.invalid'])
        sid=self.auth.login((self.root/'login'/'admin-token').read_text().strip())[1]
        self.cookie='easy_sdr_session='+sid
        server=self.server=ThreadingHTTPServer(('127.0.0.1',0),web_account.Handler)
        server.account=self.auth
        server.activity=self.store
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever,args=(.02,),daemon=True).start()

    def make(self,hz=446006250,day=28):
        freq,name=recording.filename(hz,dt.datetime(2026,12,day,18,35,12))
        with recording.create_file(self.root/'recordings'/freq,name) as f:
            with recording.encoder(f,'PMR446 CH 01') as encoder:
                encoder.communicate(b'\x10\x20\x50\x00'*25000)
            return Path(f.name)

    def req(self,path='',*,cookie=True,origin='http://example.invalid',key=None,part=None,method='GET'):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=4)
        headers={'Host':'example.invalid','Origin':origin,'Content-Type':'application/json'}
        if cookie:
            headers['Cookie']=self.cookie
        if part:
            headers['Range']=part
        body=None
        if key is not None:
            method='POST'
            path='/delete'
            body=json.dumps({'id':key})
        try:
            connection.request(method,ROOT+path,body,headers)
            response=connection.getresponse()
            return response.status,dict(response.getheaders()),response.read()
        finally:
            connection.close()

    def test_receiver_library(self):
        file=self.make()
        with serve(self.store.session,'127.0.0.1',0,process_request=scanner.request,
                   origins=[scanner.URL],compression=None) as server:
            host='127.0.0.1:'+str(server.socket.getsockname()[1])
            threading.Thread(target=server.serve_forever,daemon=True).start()
            def client(origin=scanner.URL):
                return connect('ws://'+host+'/activity',origin=origin,proxy=None,open_timeout=3)
            with patch.multiple(scanner,HOST=host,DASHBOARDS={},EXTERNAL=False,ORIGINS=[scanner.URL]):
                with self.assertRaises(InvalidStatus):
                    client('https://elsewhere.invalid')
                with client() as ws:
                    ws.send('list')
                    clip,=json.loads(ws.recv(timeout=3))['clips']
                with client() as ws:
                    ws.send('read:'+clip['id'])
                    data=bytearray()
                    for msg in ws:
                        if isinstance(msg,str):
                            self.assertEqual(json.loads(msg)['size'],len(data))
                            break
                        data.extend(msg)
                    self.assertEqual(bytes(data),file.read_bytes())
                for key,ok in [('../presets.json',False),(clip['id'],True),(clip['id'],False)]:
                    with client() as ws:
                        ws.send('delete:'+key)
                        self.assertEqual(json.loads(ws.recv(timeout=3))['ok'],ok)
                self.assertFalse(file.exists())

    def test_library_routes(self):
        conn=SimpleNamespace(respond=lambda status,body:SimpleNamespace(
            status=status,body=body,headers={'Content-Type':'text/plain'}))
        def get(path):
            return scanner.request(conn,SimpleNamespace(path=path,headers={'Host':scanner.HOST,'Origin':scanner.URL}))
        with patch.multiple(scanner,DASHBOARDS={},BRIDGE=False,EXTERNAL=True,STREAM='127.0.0.1:8787'):
            self.assertIn('data-receiver="127.0.0.1:8787"',get('/').body)
            self.assertEqual(get('/activity').status,404)
            with patch.multiple(scanner,BRIDGE=True,EXTERNAL=False,ORIGINS=[scanner.URL]):
                self.assertIsNone(get('/activity'))
            with patch.multiple(scanner,DASHBOARDS={scanner.HOST:scanner.URL},ACCOUNT=Mock(),EXTERNAL=False):
                self.assertNotIn('data-receiver=',get('/').body)
                self.assertEqual(get('/activity').status,404)

    def test_no_clips_and_newest_first(self):
        self.assertEqual(json.loads(self.req()[2]),[])
        self.make(day=26)
        self.make()
        self.make()
        clips=json.loads(self.req()[2])
        self.assertEqual(len(clips),3)
        self.assertEqual(len({c['id'] for c in clips}),3)
        self.assertEqual(clips[0]['start'],'2026-12-28T18:35:12')
        self.assertEqual(clips[-1]['start'],'2026-12-26T18:35:12')
        self.assertEqual(clips[0]['title'],'PMR446 CH 01')
        self.assertAlmostEqual(clips[0]['seconds'],2,delta=.1)

    def test_protected_play_and_download(self):
        path=self.make()
        clip=self.store.index()[0]
        url='/'+clip['id']
        for resource in ('',url+'/play',url+'/download'):
            self.assertEqual(self.req(resource,cookie=False)[0],401)
            self.assertEqual(self.req(resource,origin='http://other.invalid')[0],403)
        status,headers,body=self.req(url+'/download')
        self.assertEqual(status,200)
        self.assertEqual(body,path.read_bytes())
        self.assertIn(path.name,headers['Content-Disposition'])
        self.assertIn('no-store',headers['Cache-Control'])
        status,headers,part=self.req(url+'/play',part='bytes=16-400')
        self.assertEqual(status,206)
        self.assertEqual(part,body[16:401])
        self.assertEqual(headers['Content-Range'],f'bytes 16-400/{len(body)}')
        self.assertEqual(self.req(url+'/play',part='bytes=-15')[2],body[-15:])
        self.assertEqual(self.req(url+'/play',part='bytes=9999999-')[0],416)
        self.assertEqual(self.req(url+'/play',method='HEAD')[2],b'')
        self.assertEqual(self.req('/../admin-token/play')[0],404)

    def test_delete_guards_and_stale_link(self):
        file=self.make()
        key=self.store.index()[0]['id']
        self.assertEqual(self.req(key=key,cookie=False)[0],401)
        self.assertEqual(self.req(key=key,origin='http://elsewhere')[0],403)
        self.assertEqual(self.req(key='../../presets.json')[0],400)
        self.assertTrue(file.exists())
        with self.store.file(key):
            self.assertEqual(self.req(key=key)[0],409)
        file.unlink()
        replacement=self.make()
        self.assertEqual(self.req(key=key)[0],404)
        self.assertTrue(replacement.exists())
        other=self.make(day=27)
        key=self.store.index()[0]['id']
        self.assertEqual(self.req(key=key)[0],200)
        self.assertFalse(replacement.exists())
        self.assertTrue(other.exists())

    def test_skip_active_and_linked_files(self):
        file=self.make()
        other=file.parent/file.name.replace('18-35','18-36')
        try:
            other.symlink_to(file)
        except OSError as error:
            if getattr(error,'winerror',None)!=1314:
                raise
            # Windows without developer privileges still supports hard links.
            other.hardlink_to(file)
            self.assertEqual(self.store.index(),[])
            other.unlink()
        else:
            folder=self.root/'recordings'/'90 MHz'
            folder.symlink_to(file.parent,target_is_directory=True)
        with recording.create_file(file.parent,file.name) as active:
            active.write(file.read_bytes())
            active.flush()
            self.assertEqual(len(self.store.index()),1)
        self.assertEqual(len(self.store.index()),2)
        key=next(c['id'] for c in self.store.index() if c['name']==file.name)
        file.rename(self.root/'outside')
        if other.is_symlink():
            file.symlink_to(self.root/'outside')
        else:
            file.hardlink_to(self.root/'outside')
        self.assertEqual(self.req(key=key)[0],404)
        self.assertTrue((self.root/'outside').exists())

    def test_new_remote_recording_keeps_group(self):
        calls=remote_recording.Conversations(self.root)
        calls.scan=Mock(flags={'manual':False},index=0,windows=[('US CB · AM',[(27185000,'AM')],{0:19})])
        try:
            for _ in range(10):
                calls.push(27185000,b'\x00\x20\x00\xe0'*400,0)
            self.assertEqual(self.store.index(),[])
        finally:
            calls.finish()
        self.assertEqual(self.store.index()[0]['title'],'US CB CH 19')

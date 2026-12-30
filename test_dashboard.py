import contextlib
import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import iptv, tuners, scanner

class ReceiverDashboard(unittest.TestCase):
    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.data=Path(base.name)
        self.radios=[Mock(tabs={},recording_tab=None,tv_active=False) for _ in range(6)]
        self.ids=[str(i) for i in range(6)]
        self.radios[0].device.side_effect=self.radios.__getitem__
        self.assignments=tuners.Assignments(self.data,lambda i:('Test',self.ids[i]))
        self.hub=iptv.Hub(self.radios[0],self.data,count=lambda:len(self.ids),assignments=self.assignments)

    def test_identity_and_first_connection_survive_reorder_and_restart(self):
        key='serial:1'
        first=self.hub.settings({key:'radio'})['receivers'][1]['firstSeen']
        self.assertGreater(first,0)
        self.hub.settings({key:dict(alias=' Loft ',note='Vertical')})
        self.ids.clear()
        self.hub.settings()
        self.ids.extend(['1','2'])
        with patch('tuners.time.time',return_value=first+3600):
            row=self.hub.settings()['receivers'][0]
            self.assertEqual((row['alias'],row['note'],row['role'],row['firstSeen']),
                             ('Loft','Vertical','radio',first))
            again=tuners.Assignments(self.data,self.assignments.describe)
            again.detect(2)
            self.assertEqual(again.devices[0]['firstSeen'],first)
            self.assertEqual(again.labels[key]['alias'],'Loft')
            again.save({key:'tv'})
            self.assertEqual(again.labels[key]['note'],'Vertical')
            again.save({key:dict(alias='',note='')})
            self.assertNotIn(key,again.labels)
            self.assertEqual(again.role(0),'tv')

    def test_receiver_validation_and_duplicate_serial(self):
        for obj in [dict(alias='X'*41),dict(note='abc\n'),dict(firstSeen=1),dict(alias=2)]:
            with self.assertRaises(ValueError):
                self.hub.settings({'serial:1':obj})
        self.ids[:]=['1','1','']
        for row in self.hub.settings()['receivers']:
            self.assertIsNone(row['firstSeen'])
            with self.assertRaises(ValueError):
                self.hub.settings({row['id']:dict(note='Cannot tell')})

    def test_service_boundaries(self):
        h=self.hub
        h.settings(dict(zip(['serial:'+i for i in self.ids],['web','record','guide','iptv','rtsp','both'])))
        self.assertIs(h.radio_device(),self.radios[0])
        self.assertIs(h.radio_device(True),self.radios[1])
        self.assertIs(h.guide_device(),self.radios[2])
        for kind in ('TV','WFM'):
            key=(kind,97100000,None)
            self.assertEqual(h.choose(key,6,'iptv').index,3)
            self.assertEqual(h.choose(key,6,'rtsp').index,4)
            self.assertEqual(h.choose(key,6,'web').index,0)
            h.feeds[3]=iptv.Feed(3,key)
            self.assertIsNot(h.choose(key,6,'rtsp'),h.feeds[3])
            self.assertIsNot(h.choose(key,6,'web'),h.feeds[3])
            self.assertIs(h.choose(key,6,'iptv'),h.feeds[3])
            h.feeds.clear()
        self.ids[:]=['3']
        self.assertIsNone(h.radio_device())
        self.assertIsNone(h.radio_device(True))
        self.assertIsNone(h.guide_device())
        self.assertIsNone(h.available(1,'tv','web'))
        self.assertIsNone(h.choose(key,1,'rtsp'))
        self.assertEqual(h.choose(key,1,'iptv').index,0)
        client=Mock()
        h.panel(client)
        client.close.assert_called_once()
        self.radios[0].handle.assert_not_called()

    def test_one_allowed_receiver_waits_on_existing_stream(self):
        import threading
        self.ids[:]=['0','1']
        for active in (0,1):
            h=self.hub
            h.settings({'serial:'+str(active):'web','serial:'+str(1-active):'disabled'})
            r=self.radios[active]
            r.index=active
            r.lock=threading.Condition()
            r.tv_active='iptv'
            h.feeds[active]=iptv.Feed(active,('NFM',446006250,None))
            client=Mock()
            def handle(sock,tab,allowed):
                self.assertTrue(allowed())
                self.assertEqual(tab.get_nowait(),'iptv:pause')
                self.assertIn(tab,r.tabs)
            r.handle.side_effect=handle
            h.panel(client)
            client.close.assert_not_called()
            r.handle.assert_called_once()
            r.tv_active=False
            h.feeds.clear()
            self.assertEqual(h.available(2,'tv','web'),active)
            self.assertIsNone(h.available(2,'tv','iptv'))
            r.tabs.clear()
        h.settings({'serial:0':'disabled','serial:1':'disabled'})
        h.panel(client)
        client.close.assert_called_once()
        self.assertIsNone(h.radio_device())

    def test_address_comes_from_peer_or_trusted_dashboard_proxy(self):
        ws=Mock(remote_address=('192.168.1.26',4123))
        ws.request.headers={'X-Easy-SDR-Client':'203.0.113.4'}
        with patch.multiple(scanner,CONTAINER=True,DASHBOARDS={'test':'http://test'}), patch.object(scanner.net,'gethostbyname',return_value='172.21.0.3'):
            self.assertEqual(scanner.client_address(ws),'192.168.1.26')
            ws.remote_address=('172.21.0.3',3213)
            self.assertEqual(scanner.client_address(ws),'203.0.113.4')
            ws.request.headers['X-Easy-SDR-Client']='2001:db8::5'
            self.assertEqual(scanner.client_address(ws),'2001:db8::5')
            ws.request.headers['X-Easy-SDR-Client']='203.0.113.4, 192.168.1.99'
            self.assertEqual(scanner.client_address(ws),'')

    def test_receiver_clients_are_scoped_and_only_visible_in_settings(self):
        feed=iptv.Feed(1,('TV',554000000,None))
        self.hub.feeds[1]=feed
        for service,ip in [('iptv','192.168.1.10'),('rtsp','192.168.1.22'),('web','203.0.113.4'),('web','203.0.113.4')]:
            pipe=queue.Queue()
            pipe.service=service
            pipe.client_ip=ip
            pipe.emby=service=='iptv'
            feed.pipes.add(pipe)
        tab=queue.Queue()
        tab.client_ip='192.168.1.48'
        self.radios[0].tabs={tab:None}
        rows=self.hub.settings()['receivers']
        self.assertEqual(rows[1]['clients'],['Browser · 203.0.113.4 ×2','Emby server · 192.168.1.10','RTSP · 192.168.1.22'])
        self.assertEqual(rows[0]['clients'],['Browser · 192.168.1.48'])
        self.assertEqual(rows[2]['clients'],[])
        self.assertNotIn('192.168.',str(self.hub.busy_rows()))
        self.assertNotIn('203.0.',str(self.hub.busy_rows()))

    def test_shared_tracker_viewer_change_cancels_pending_stop(self):
        radio=self.radios[0]
        radio.tv_active='plane'
        radio.cancel_use.clients=('192.168.1.48',)
        row=self.hub.settings()['receivers'][0]
        self.assertEqual(row['clients'],['Browser · 192.168.1.48'])
        radio.cancel_use.clients+=('192.168.1.49',)
        self.assertIn('error',self.hub.release_session(row['id'],row['session']))
        radio.cancel_use.set.assert_not_called()

    def test_hotplug_and_display(self):
        self.hub.settings({'serial:1':'radio'})
        self.ids.clear()
        self.assertEqual(self.hub.settings()['receivers'],[])
        self.ids.extend(['1','4'])
        r=self.radios[0]
        tab=queue.Queue()
        tab.selected_hz=446018750
        r.tabs={tab:True}
        r.current_plan.return_value=[(446006250,'NFM'),(446018750,'NFM'),None]
        first,second=self.hub.settings()['receivers']
        self.assertEqual((first['role'],first['serial']),('radio','1'))
        self.assertEqual(first['frequencies'],[446018750,446006250])
        self.assertEqual(second['activity'],'Idle')
        self.assertEqual(second['role'],'both')
        feed=iptv.Feed(1,('TV',554000000,None))
        pipe=queue.Queue()
        pipe.service='rtsp'
        feed.pipes.add(pipe)
        self.hub.feeds[1]=feed
        row=self.hub.settings()['receivers'][1]
        self.assertEqual(row['services'],['rtsp'])
        self.assertEqual(row['frequencies'],[554000000])

    def test_public_install_files(self):
        from types import SimpleNamespace
        conn=SimpleNamespace(respond=lambda code,body:SimpleNamespace(status=code,body=body,headers={'Content-Type':'','Content-Length':''}))
        def get(path):
            return scanner.request(conn,SimpleNamespace(path=path,headers={'Host':scanner.HOST}))
        with patch.multiple(scanner,DASHBOARDS={scanner.HOST:scanner.URL},ACCOUNT=Mock(),BRIDGE=False):
            scanner.ACCOUNT.valid.return_value=False
            self.assertEqual(get('/activity.js').status,401)
            self.assertEqual(get('/drive.js').status,401)
            self.assertEqual(get('/worker.js').status,200)
            manifest=json.loads(get('/app.webmanifest').body)
            self.assertEqual(manifest['display'],'standalone')
            for image in manifest['icons']:
                response=get(image['src'])
                self.assertEqual(response.body[:4],b'\x89PNG')
                self.assertEqual(int.from_bytes(response.body[16:20],'big'),int(image['sizes'].split('x')[0]))

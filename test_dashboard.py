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

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import tempfile
import time
import iptv,plane,tuners


class PlaneMode(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)
        self.radio=Mock(tv_active=False,tabs={},recording_tab=None)
        @contextmanager
        def exclusive(mode):
            self.radio.tv_active=mode
            try: yield
            finally: self.radio.tv_active=False
        self.radio.exclusive=exclusive
        self.hub=iptv.Hub(self.radio,path,count=lambda:1,
            assignments=tuners.Assignments(path,lambda i:('Test','A')))
        self.tracker=plane.Tracker(SimpleNamespace(hub=self.hub))
        self.addCleanup(self.tracker.release)

    def test_shared_release(self):
        process=Mock()
        process.poll.return_value=None
        with patch('plane.decoder',return_value=process) as start:
            self.assertEqual(self.tracker.snapshot()['status'],'starting')
            path=self.tracker.path
            path.write_text('{"aircraft":[],"messages":42}')
            self.assertEqual(self.tracker.snapshot()['messages'],42)
            self.assertEqual(self.hub.settings()['receivers'][0]['activity'],'Plane mode')
            self.assertIsNone(self.hub.available(1))
            self.assertIsNone(self.hub.radio_device(True))
            self.assertIsNone(self.hub.guide_device())
            start.assert_called_once()
            self.tracker.release()
            self.assertFalse(path.exists())
            process.terminate.assert_called_once()
            self.assertEqual(self.hub.available(1),0)

    def test_does_not_interrupt_owners(self):
        with patch('plane.decoder') as start:
            self.radio.tabs[1]=None
            self.assertEqual(self.tracker.snapshot()['status'],'busy')
            self.radio.tabs.clear()
            self.hub.scans.add(0)
            self.assertEqual(self.tracker.snapshot()['status'],'busy')
            self.hub.scans.clear()
            self.hub.feeds[0]=iptv.Feed(0,('TV',500000000,None))
            self.assertEqual(self.tracker.snapshot()['status'],'busy')
            self.hub.feeds.clear()
            self.hub.settings({'serial:A':'iptv'})
            self.assertEqual(self.tracker.snapshot()['status'],'reserved')
            self.hub.count=lambda:0
            self.assertEqual(self.tracker.snapshot()['status'],'missing')
            start.assert_not_called()

    def test_tracking_reservations(self):
        import boat
        vessel=boat.Tracker(self.tracker.sharing)
        self.addCleanup(vessel.release)
        self.hub.settings({'serial:A':'plane'})
        with patch.object(self.tracker,'start',return_value=Mock()),patch.object(vessel,'start',return_value=Mock()):
            self.assertEqual(vessel.snapshot()['status'],'reserved')
            self.assertEqual(self.tracker.snapshot()['status'],'starting')
            self.hub.settings({'serial:A':'boat'})
            self.tracker.snapshot()
            self.assertIsNone(self.tracker.proc)
            self.assertEqual(vessel.snapshot()['status'],'starting')
            self.assertEqual(self.tracker.snapshot()['status'],'reserved')

    def test_decoder_failure_releases_receiver(self):
        with patch('plane.decoder',side_effect=OSError("Test")):
            self.assertEqual(self.tracker.snapshot()['status'],'error')
            self.assertFalse(self.radio.tv_active)

    def test_freshness_and_units(self):
        a=dict(hex="40621d",seen=0,seen_pos=1.2,lat=52,lon=0,alt_baro=38000,flight='KLM1023 ',gs=159.2)
        first,second=plane.traffic(dict(aircraft=[a,dict(a,seen_pos=38,alt_baro='ground'),dict(a,seen=90)]))
        self.assertEqual(first['pos'],[52,0])
        self.assertEqual(first['flight'],'KLM1023')
        self.assertEqual(first['speed'],159.2)
        self.assertNotIn('pos',second)
        self.assertEqual(second['alt'],'ground')

    def test_extended_flight_data(self):
        x=dict(hex='4d2223',seen=0,seen_pos=1,lat=52,lon=1,gs=402,alt_baro=30000,
               alt_geom=30700,tas=440,ias=291,mach=.752,ws=0,wd=0,oat=-44,baro_rate=0,
               type='adsb_icao',mlat=['lat','lon'],nav_qnh=1013.2,roll=-1.3)
        a,b=plane.traffic(dict(aircraft=[x,dict(x,mlat=[],alt_baro=None,ias=-20,mach=True,ws=9999,oat=float('nan'))]))
        self.assertEqual((a['source'],a['alt'],a['alt_geom'],a['climb']),('MLAT',30000,30700,0))
        for key in ('ias','tas','mach','oat','wd','ws','nav_qnh','roll'):self.assertEqual(x[key],a[key])
        self.assertEqual((b['source'],b['alt'],b['geometric']),('ADS-B',30700,True))
        for key in ('ias','mach','ws','oat'):self.assertNotIn(key,b)

    def test_network_cache_and_expiry(self):
        feed=plane.Online()
        with patch("plane.urlopen") as call:
            get=call.return_value.__enter__.return_value
            get.read.return_value=json.dumps(dict(ac=[],now=time.time()*1000))
            self.assertEqual(feed.lookup(52.704,1.21)['status'],'online')
            self.assertEqual(feed.lookup(52.7,1.2)['status'],'online')
            call.assert_called_once()
            self.assertTrue(call.call_args.args[0].full_url.endswith('/52.7/1.2/85'))
            with self.assertRaises(ValueError):feed.lookup(90,1)
            feed.next_request=0
            get.read.return_value=json.dumps(dict(ac=[],now=time.time()-100))
            self.assertEqual(feed.lookup(51,1)['status'],'delayed')

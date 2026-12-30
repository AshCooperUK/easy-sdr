import json, tempfile, threading
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from contextlib import contextmanager
import numpy as np
import spectrum as s
import iptv,tuners

class Spectrum(TestCase):
    def test_grid(self):
        for span in (50000, 750000, 1000000, 20500000,30000000):
            for centre in (s.LOW+span//2, 446006250, s.HIGH-span//2):
                start=centre-span//2
                for lo,off,size in s.tiles(centre,span):
                    self.assertTrue(s.LOW<=lo<=s.HIGH)
                    self.assertEqual(lo+off*s.BIN,start)
                    self.assertTrue(0<off<off+size<4096 or -4096<off<off+size<0)
                    start+=size*s.BIN
                self.assertEqual(start,centre+span//2)
    def test_signal(self):
        for offset in (-900,192):
            tone=offset+221
            x=127.5+0.5*127.5*np.exp(2j*np.pi*tone*np.arange(s.N*4)/s.N).astype(np.complex64).view('f')
            power,clip=s.measure(x.round().astype(np.uint8),offset,550)
            self.assertEqual(np.argmax(power),221)
            self.assertAlmostEqual(power[221],-6.02,places=1)
            self.assertEqual(clip,0)
            peaks=np.tile(power,20)
            out=s.packet(peaks,100000000,len(peaks)*s.BIN,30,0)
            self.assertIn(221,out['bins'])
            self.assertEqual(max(out['levels']),-60)
            self.assertLessEqual(len(out['levels']),1600)
    def test_limits(self):
        for x in (None,{},[],dict(centre=0,span=100000,gain=30),dict(centre=300000000,span=600000000,gain=30)):
            with self.assertRaises(ValueError):s.config(json.dumps(x))
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path=Path(temp.name)
        self.radios=[]
        def create(i):
            r=SimpleNamespace(index=i,tabs={},tv_active=False,recording_tab=None,device=lambda k:self.radios[k])
            @contextmanager
            def exclusive(owner):
                self.assertFalse(r.tv_active)
                r.tv_active=owner
                try:yield
                finally:r.tv_active=False
            r.exclusive=exclusive
            return r
        self.radios=[create(0),create(1)]
        self.hub=iptv.Hub(self.radios[0],path,count=lambda:2,assignments=tuners.Assignments(path,lambda i:('Fake',str(i))))
    def test_prefer_idle_and_release(self):
        self.radios[0].tabs['a']=1
        with s.reserve(self.hub) as a:
            self.assertEqual(a.index,1)
            with s.reserve(self.hub) as b:
                self.assertEqual(b.index,0)
                with self.assertRaises(iptv.Busy):
                    with s.reserve(self.hub):pass
                self.assertIsNone(self.hub.available(2))
        self.assertFalse(self.hub.priority)
        self.assertFalse(a.tv_active or b.tv_active)
    def test_mode_reservations(self):
        hub=self.hub
        hub.settings({'serial:0':'plane','serial:1':'boat'})
        for kind,index in [('plane',0),('boat',1)]:
            self.assertEqual(hub.available(2,kind),index)
        self.assertIsNone(hub.radio_device())
        self.assertIsNone(hub.guide_device())
        self.assertIsNone(hub.available(2))
        with self.assertRaises(iptv.Busy):
            with s.reserve(hub):pass
        hub.settings({'serial:0':'spectrum','serial:1':'both'})
        with s.reserve(hub) as r:
            self.assertEqual(r.index,0)
        hub.settings({'serial:0':'datv','serial:1':'freeview'})
        self.assertEqual(hub.available(2),1)
        self.assertEqual(hub.available(2,'datv'),0)
        with hub.exclusive(kind='datv') as tuner:
            self.assertEqual(tuner,0)
        self.assertEqual(hub.choose(('TV',554000000,None),2).index,1)
        hub.settings({'serial:0':'radio','serial:1':'disabled'})
        self.assertIsNone(hub.available(2,'datv'))
        self.assertIsNone(hub.available(2,'plane'))
        self.assertEqual(hub.available(2,'radio'),0)
        self.assertIsNone(hub.available(2))
    def test_explicit_choice_and_scoped_override(self):
        h=self.hub
        h.settings({'serial:1':'tv'})
        with self.assertRaises(s.SelectionError):
            with s.reserve(h,'serial:1'):pass
        with self.assertRaises(s.SelectionError):
            with s.reserve(h,'serial:1','boat'):pass
        with s.reserve(h,'serial:1','tv') as picked:
            self.assertEqual(picked.index,1)
            self.assertEqual(h.assignments.role(1),'tv')
            with s.reserve(h) as other:
                self.assertEqual(other.index,0)
        self.assertFalse(h.priority)
        self.assertEqual(h.available(2),1)
        self.assertEqual(h.assignments.role(1),'tv')
        with self.assertRaises(s.SelectionError):
            with s.reserve(h,'serial:missing'):pass
        h.settings({'serial:1':'disabled'})
        with self.assertRaises(s.SelectionError):
            with s.reserve(h,'serial:1','disabled'):pass
        for obj in [dict(receiver=1),dict(receiver=[]),dict(override='tv'),dict(receiver='x',override=True)]:
            with self.assertRaises(s.SelectionError):s.receiver_choice(obj)

    def test_choice_by_identity_and_duplicate_serial(self):
        h=self.hub
        with s.reserve(h,'serial:1') as picked:self.assertEqual(picked.index,1)
        h.assignments.describe=lambda i:('Test',str(1-i))
        h.assignments.detect(0)
        with s.reserve(h,'serial:1') as picked:self.assertEqual(picked.index,0)
        h.assignments.describe=lambda i:('Test','same')
        h.assignments.detect(0)
        rows=h.settings()['receivers']
        key=rows[1]['spectrumKey']
        with s.reserve(h,key) as picked:self.assertEqual(picked.index,1)
        h.assignments.detect(0)
        with self.assertRaises(s.SelectionError):
            with s.reserve(h,key):pass

    def test_takeover(self):
        hub=self.hub
        self.radios[0].recording_tab='record'
        feed=hub.feeds[1]=iptv.Feed(1,('TV',554000000,None))
        def release():
            if feed.stop.wait(2):
                with hub.lock:
                    hub.feeds.pop(1)
                    hub.lock.notify_all()
        t=threading.Thread(target=release)
        t.start()
        with s.reserve(hub) as r:
            self.assertTrue(feed.stop.is_set())
            self.assertEqual(r.index,1)
        t.join()
        self.assertFalse(hub.priority)

    def test_scan_cancels_before_open(self):
        hub=self.hub
        hub.count=lambda:1
        event=threading.Event()
        def scan():
            with hub.exclusive(event):
                ready.set()
                event.wait(2)
        ready=threading.Event()
        t=threading.Thread(target=scan)
        t.start()
        self.assertTrue(ready.wait(1))
        with s.reserve(hub) as r:
            self.assertTrue(event.is_set())
            self.assertFalse(hub.scans)
            self.assertEqual(r.tv_active,'spectrum')
        t.join()
        self.assertFalse(hub.scan_stops)

    def test_failure_releases_tuner(self):
        with self.assertRaises(OSError):
            with s.reserve(self.hub):
                raise OSError('USB device removed')
        self.assertFalse(self.hub.priority)
        self.assertFalse(any(r.tv_active for r in self.radios))

    def test_locked_marker_survives_moving_peaks(self):
        config = dict(centre=443000000,span=2000000,gain=20)
        self.assertIsNone(s.config(json.dumps(config))[1])
        config['marker']=443000000
        tune,marker=s.config(json.dumps(config))
        power=np.full(8000,-80.)
        power[4001]=-14.
        for level in (-27.,-64.,-78.):
            power[4000]=level
            out=s.packet(power,*tune,0,marker)
            self.assertEqual(out['markerLevel'],level)
            self.assertEqual(out['marker'],443000000)
            self.assertNotIn(4000,out['bins'])
        for wrong in ('443000000',False,444000000,441000000):
            with self.assertRaises(ValueError):
                s.config(json.dumps(dict(config,marker=wrong)))

"""Radio video checks with synthetic RF. Never require a tuner."""
import os
import queue
import subprocess
import threading
import time
import unittest
from types import SimpleNamespace

import numpy as np

import dab
import iptv
import radio_display as rd
import receiver


class DisplayTests(unittest.TestCase):
    def measure(self,mode,offset,amplitude=.1,noise=0):
        hz = 446006250
        plan = ((hz,mode),)+(None,)*15
        h = rd.History(mode,hz)
        digital = mode=='DAB'
        n,rate = (dab.BLOCK,dab.RATE) if digital else (receiver.BLOCK,receiver.RATE)
        device = SimpleNamespace(center=hz) if digital else receiver.decoder(plan)
        wave = 127.5*amplitude*np.exp(2j*np.pi*(hz-device.center+offset)*np.arange(n)/rate)
        if noise:
            wave += np.random.default_rng(3).normal(0,noise,n*2).view(np.complex128)
        if digital:
            device.waterfall_fft = np.fft.fft(wave)
            packet = bytes(672)
        else:
            packet = device.frame(wave)
        for _ in range(3):
            h.observe(device,packet)
        self.assertFalse(h.failed)
        return h

    def test_channel_level_and_offset(self):
        for mode,offset in [('NFM',1250),('AM',-2500),('WFM',25000),('DAB',-256000)]:
            with self.subTest(mode=mode):
                h=self.measure(mode,offset)
                db,gate,rows=h.snapshot()
                self.assertAlmostEqual(db,-20,delta=.07)
                peaks = np.where(np.frombuffer(rows[0],'u1')==255)[0]
                self.assertAlmostEqual(float(np.mean(peaks)),h.width*(.5+offset/rd.span(mode)),delta=2)

    def test_other_channel_is_visible_but_excluded_from_meter(self):
        h=self.measure('NFM',-12500,noise=.2)
        db,gate,rows=h.snapshot()
        self.assertLess(db,-64)
        self.assertFalse(gate)
        self.assertEqual(rows[0][200],255)

    def test_stream_frame_is_independent_of_neighbouring_presets(self):
        h = self.measure('NFM',0,noise=.2)
        item = dict(mode='NFM',hz=h.hz,name='Test radio')
        frame = rd.Display(item,None,h).frame()
        item['nearby'] = (h.hz-12500,h.hz,h.hz+12500)
        self.assertTrue(frame == rd.Display(item,None,h).frame())

    def test_zero_input_does_not_fabricate_a_signal(self):
        h=self.measure('NFM',0,0.)
        db,gate,rows=h.snapshot()
        self.assertEqual((db,gate),(-120.,False))
        self.assertEqual(set(rows[0]),{0})
        self.assertEqual(h.rows.maxlen,154)

    @unittest.skipUnless(os.name=='posix','Linux FFmpeg pipe')
    def test_live_output_during_silence(self):
        item=dict(hz=446006250,mode='NFM',name='Test radio',emby_radio=True)
        pipe = queue.Queue()
        pipe.feed = iptv.Feed(0,iptv.tune_key(item))
        pipe.feed.preempted=True
        h=pipe.feed.history
        signal=receiver.decoder(((item['hz'],'NFM'),)+(None,)*15)
        rng=np.random.default_rng(23)
        samples=rng.normal(0,1,receiver.BLOCK*2).astype('f').view(np.complex64)
        chunks=bytearray()
        def send():
            for i in range(75):
                packet=signal.frame(np.roll(samples,i*271))
                h.observe(signal,packet)
                pipe.put(bytes(1600))
                time.sleep(.012)
            pipe.put(None)
        t=threading.Thread(target=send)
        t.start()
        deadline=time.monotonic()+7
        iptv.stream(pipe,item,chunks.extend,lambda:time.monotonic()>deadline)
        t.join()
        self.assertLess(time.monotonic(),deadline)
        result=subprocess.run([iptv.freeview.ffmpeg(),'-loglevel','error','-xerror','-i','pipe:0',
            '-map','0:v:0','-vf','fps=5','-pix_fmt','gray','-f','rawvideo','pipe:1',
            '-map','0:a:0','-f','null','-'],input=chunks,capture_output=True,timeout=7,check=True)
        frames=np.frombuffer(result.stdout,'u1').reshape(-1,540,960)
        self.assertGreaterEqual(len(frames),10)
        # Logo stays still, even while new RF data is arriving in the strip.
        diff=np.abs(frames[-1].astype(float)-frames[4])
        self.assertLess(diff[20:220].mean(),2)
        self.assertGreater(diff[355:374,50:910].mean(),2)

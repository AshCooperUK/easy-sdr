"""Simultaneous PMR in a single IQ stream, without real transmissions."""
from pathlib import Path
import json
import subprocess
import freeview
import tempfile
import time
import unittest
import numpy as np

from receiver import DEFAULT_PLAN, Receiver
from remote_recording import Conversations, Scan
from scanner import parse_plan, parse_gain, Radio
from test_receiver import signal
from test_remote_recording import config, window


def bank(**options):
    return config(**dict(dict(windows=[window(numbers=list(range(1,17)))]),**options))


def audio(*slots, weak=()):
    flags=bytes(int(i in slots) for i in range(16))
    levels=bytes((14 if i in weak else 50)*f for i,f in enumerate(flags))
    return bytes(16)+flags+bytes(640)+b''.join(
        np.full(800,500+i,dtype='<i2').tobytes() for i in range(16) if flags[i])+levels


class ParallelPMR(unittest.TestCase):
    def test_scan_all_only(self):
        def multi(**options):
            return Scan(bank(**options),parse_plan,parse_gain).parallel
        self.assertTrue(multi())
        for flag in ('manual','paused','tour','favourites'):
            self.assertFalse(multi(**{flag:True}))
        self.assertFalse(multi(scanning=False))
        self.assertFalse(multi(windows=[window()]))
        self.assertTrue(multi(windows=[window(plan=[(*c, True) for c in DEFAULT_PLAN[::-1]],numbers=range(1,17))]))
        self.assertTrue(multi(windows=[window(plan=[(hz,'AM') for hz,_ in DEFAULT_PLAN],numbers=range(1,17))]))

    def test_overlapping_and_squelch_and_skip(self):
        frames={}
        class Sink:
            def push(self,hz,pcm,offset):
                if pcm:
                    frames.setdefault(hz,[]).append(int.from_bytes(pcm[:2],'little'))
        s=Scan(bank(skip=['PMR',5]),parse_plan,parse_gain)
        for _ in range(6):
            s.frame(audio(0,1,4,15,weak=[1]),Sink())
        self.assertEqual(s.slot,0)
        for _ in range(4):
            s.frame(audio(15),Sink())
        self.assertEqual(s.slot,15)
        self.assertEqual(frames,{446006250:[500]*6,446193750:[515]*10})

    def test_sixteen_independent_mp3s(self):
        # Each carrier has its own tone. Decode every MP3 to detect a mixed
        # recording, shifted PCM offsets, truncated starts or a swapped name.
        tones={i+1:480+100*i for i in range(16)}
        rx=Receiver()
        scan=Scan(bank(),parse_plan,parse_gain)
        with tempfile.TemporaryDirectory() as root:
            calls=Conversations(Path(root))
            try:
                for i in range(24):
                    scan.frame(rx.frame(signal(i,tones)),calls)
                self.assertEqual(len(calls.calls),16)
                self.assertTrue(all(c.process for c in calls.calls.values()))
                for i in range(94):
                    scan.frame(audio(),calls)
                self.assertFalse(calls.recording)
            finally:
                calls.finish()
            clips=list(Path(root).glob('recordings/*/*.mp3'))
            self.assertEqual(len(clips),16)
            for n,tone in tones.items():
                freq=str(DEFAULT_PLAN[n-1][0]/1e6)+' MHz'
                file,=[c for c in clips if c.parent.name==freq]
                self.assertTrue(file.name.startswith(freq+' - '))
                decoded=subprocess.check_output([freeview.ffmpeg(),'-loglevel','error','-i',str(file),'-f','s16le','-ar','24000','-'])
                samples=np.frombuffer(decoded,'<i2')
                self.assertGreater(len(samples),17000)
                spectrum=abs(np.fft.rfft(samples[2500:14500].astype(float)*np.hanning(12000)))
                self.assertAlmostEqual(np.argmax(spectrum)*2,tone,delta=4)

    def test_background_hold_resume_and_stop(self):
        with tempfile.TemporaryDirectory() as root:
            def idle(publish,monitor,current):
                while current():
                    time.sleep(.01)
            radio=Radio(idle,Path(root))
            remote=radio.remote
            def wait(predicate):
                deadline=time.monotonic()+4
                while time.monotonic()<deadline and not predicate():
                    time.sleep(.01)
                self.assertTrue(predicate())
            def play(*slots):
                for _ in range(6):
                    radio.broadcast((DEFAULT_PLAN,audio(*slots)))
                wait(lambda:remote.tab.empty())
            try:
                remote.configure(bank())
                play(0,15)
                wait(lambda:len(remote.call.calls)==2 and remote.status()['recording'])
                remote.configure(bank(version=1,squelch=15))
                play(0,15)
                self.assertEqual(len(remote.call.calls),2)
                remote.configure(bank(version=2,paused=True))
                play(0,15)
                self.assertEqual(set(remote.call.calls),{446006250})
                remote.configure(bank(version=3))
                play(0,15)
                wait(lambda:len(remote.call.calls)==2)
            finally:
                remote.stop()
            self.assertFalse(remote.status()['recording'])
            self.assertFalse(radio.tabs)
            self.assertEqual(len(list(Path(root).glob('recordings/*/*.mp3'))),3)

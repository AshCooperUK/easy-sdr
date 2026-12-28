"""Isolated, generated RF tests for the 40-channel plans and wider groups."""
from pathlib import Path
import json
import subprocess
import freeview
import tempfile
import unittest
import numpy as np
from national import groups
from receiver import BLOCK, RATE, Receiver, decoder
from remote_recording import Conversations, Scan
from scanner import parse_plan, parse_gain
from test_remote_recording import config, window


def params(g):
    return tuple((c['hz'],c['mode']) for c in g['channels'])


def multi(plan):
    return window(plan=plan, numbers=[i+1 for i,ch in enumerate(plan) if ch])


def scan(*plans):
    return Scan(config(windows=[multi(p) for p in plans]),parse_plan,parse_gain)


class Banks(unittest.TestCase):
    def test_limits(self):
        for mode in ('AM','NFM','WFM'):
            span=400000 if mode=='WFM' else 440000
            def plan(extra):
                return json.dumps([[30000000,mode],[30000000+span+extra,mode]]+[None]*14)
            parse_plan(plan(0))
            with self.assertRaises(ValueError):
                parse_plan(plan(1))

    def test_rotate_quiet_and_active_windows(self):
        a=((145000000,'AM'),None,(145200000,'NFM'))+(None,)*13
        b=(None,)*4+((433000000,'NFM'),(433012500,'NFM'))+(None,)*10
        c=(None,)*8+((150000000,'NFM'),)+(None,)*7
        s=scan(a,b,c)
        with tempfile.TemporaryDirectory() as root:
            calls=Conversations(Path(root))
            try:
                for _ in range(9):
                    s.frame(bytes(672),calls)
                self.assertEqual(s.plan,b)
                flags=bytes(int(i in (4,5)) for i in range(16))
                for _ in range(12):
                    s.frame(bytes(16)+flags+bytes(640)+b'\x00\x20\x00\xe0'*800+bytes(x*60 for x in flags),calls)
                self.assertEqual(len(calls.calls),2)
                self.assertEqual(s.plan,b)
                for _ in range(97):
                    s.frame(bytes(672),calls)
                self.assertEqual(s.plan,c)
                self.assertFalse(s.parallel)
                self.assertFalse(calls.recording)
                for _ in range(9):
                    s.frame(bytes(672),calls)
                self.assertEqual(s.plan,a)
            finally:
                calls.finish()

    def test_wide_fm_spacing(self):
        def pair(delta):
            return ((90000000,'WFM'),(90000000+delta,'WFM'))+(None,)*14
        self.assertFalse(scan(pair(100000)).parallel)
        self.assertTrue(scan(pair(200000)).parallel)

    def test_single_caller_no_false_neighbours(self):
        for g in groups()[1:4]:
            plan=params(g)
            for slot in (0,18,22,23,24,39):
                rx=Receiver(plan)
                s=scan(plan)
                class Sink:
                    def push(self,hz,pcm,offset):
                        if pcm:
                            heard.add(hz)
                heard=set()
                hz,mode=plan[slot]
                for i in range(6):
                    t=(np.arange(BLOCK)+i*BLOCK)/RATE
                    carrier=np.exp(2j*np.pi*(hz-rx.center)*t)
                    angle=2*np.pi*1200*t
                    modulation=1+.65*np.cos(angle) if mode=='AM' else np.exp(1j*1.4*np.sin(angle))
                    rng=np.random.default_rng(i)
                    iq=carrier*modulation+.075*(rng.normal(size=BLOCK)+1j*rng.normal(size=BLOCK))
                    s.frame(rx.frame(iq.astype('complex64')),Sink())
                self.assertEqual(heard,{hz})

    def test_wide_fm_audio_and_rotation(self):
        plan=tuple((90000000+i*200000,'WFM') for i in range(3))+(None,)*13
        other=(None,)*3+((93200000,'WFM'),)+(None,)*12
        s=scan(plan,other)
        rx=decoder(plan)
        tones=[500,1000,1500]
        blocks={hz:[] for hz,_ in plan[:3]}
        class Sink:
            def push(self,hz,pcm,offset):
                if pcm:
                    blocks[hz].append(np.frombuffer(pcm,'<i2'))
            def finish(self):
                pass
        for i in range(8):
            t=(np.arange(BLOCK)+i*BLOCK)/RATE
            iq=sum(np.exp(2j*np.pi*(ch[0]-rx.center)*t+1j*30000/tone*np.sin(2*np.pi*tone*t))
                   for ch,tone in zip(plan,tones))
            frame=rx.frame(iq.astype('complex64'))
            s.frame(frame,Sink())
        for stream,tone in zip(blocks.values(),tones):
            y=np.concatenate(stream[1:])
            self.assertAlmostEqual(abs(np.fft.rfft(y)).argmax()*25000/len(y),tone,delta=5)
        for _ in range(185):
            if s.plan!=plan:
                break
            s.frame(frame,Sink())
        self.assertEqual(s.plan,other)

    def test_all_cb(self):
        for group in groups()[1:4]:
            with self.subTest(group=group['name']):
                self.check_bank(params(group))

    def check_bank(self,plan):
        s=scan(plan)
        self.assertTrue(s.parallel)
        rx=Receiver(s.plan)
        tones=420+np.arange(40)*50
        # All carriers coexist in one I/Q block. Give each a distinct tone
        # by channel number, including the US channel 23/24 frequency reversal.
        t=np.arange(BLOCK)/RATE
        carriers=np.exp(2j*np.pi*(np.array([ch[0] for ch in plan])-rx.center)[:,None]*t)
        rng=np.random.default_rng(20)
        with tempfile.TemporaryDirectory() as root:
            calls=Conversations(Path(root))
            try:
                for b in range(18):
                    phase=2*np.pi*tones[:,None]*(t+b*BLOCK/RATE)
                    mod=1+.6*np.cos(phase) if plan[0][1]=='AM' else np.exp(1j*1400/tones[:,None]*np.sin(phase))
                    iq=(carriers*mod).sum(axis=0)+.5*(rng.normal(size=BLOCK)+1j*rng.normal(size=BLOCK))
                    s.frame(rx.frame(iq.astype('complex64')),calls)
                self.assertEqual(len(calls.calls),40)
                self.assertTrue(all(c.process for c in calls.calls.values()))
            finally:
                calls.finish()
            files=list(Path(root).glob('recordings/*/*.mp3'))
            self.assertEqual(len(files),40)
            for (hz,_),tone in zip(plan,tones):
                freq=str(hz/1e6)+' MHz'
                file,=[p for p in files if p.parent.name==freq]
                audio=subprocess.check_output([freeview.ffmpeg(),'-loglevel','error','-i',str(file),'-f','s16le','-ar','24000','-'])
                samples=np.frombuffer(audio,'<i2').astype(float)
                self.assertGreaterEqual(len(samples),13000)
                spectrum=abs(np.fft.rfft(samples[2400:12000]*np.hanning(9600)))
                self.assertAlmostEqual(spectrum.argmax()*2.5,tone,delta=4)

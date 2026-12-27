"""DAB service selection, packet alignment and signal processing without USB."""
import io
import json
import struct
import unittest
from types import SimpleNamespace

import numpy as np
import dab
from receiver import decoder, RFHeadroom
from scanner import parse_plan


def plan(sid, size=16):
    return parse_plan(json.dumps([None, [225648000, "DAB", sid]]+[None]*(size-2)))


class TestDab(unittest.TestCase):
    def test_plans(self):
        for sid in (0,1,49700,65535):
            rx = decoder(plan(sid))
            self.assertIsInstance(rx,dab.Programme)
            self.assertIsNone(rx.meter.afc)
            self.assertEqual(rx.wanted,sid)
        for bad in (-1,65536,True,False,None,"49700",1.5):
            with self.assertRaises(ValueError):
                plan(bad)
        survey = parse_plan(json.dumps([[225648000,'DAB']]+[None]*39))
        self.assertNotIsInstance(decoder(survey),dab.Programme)

    def test_stable_gain(self):
        steps = [0, 19.7, 29.7, 38.6, 49.6]
        loud = np.array([40,215],dtype=np.uint8)
        weak = np.array([127,128],dtype=np.uint8)
        control = RFHeadroom(plan(0),steps)
        self.assertTrue(control.calibrate_dab(loud))
        self.assertEqual(control.setting,19.7)
        self.assertFalse(control.calibrate_dab(weak))
        self.assertEqual(control.setting,19.7)
        fixed = RFHeadroom(plan(0),steps,0)
        self.assertFalse(fixed.calibrate_dab(weak))
        self.assertEqual(fixed.setting,0)
        quiet = RFHeadroom(plan(0),steps)
        self.assertTrue(quiet.calibrate_dab(weak))
        self.assertEqual(quiet.setting,49.6)

    def test_reacquire_only_once_on_strong_unnamed_block(self):
        rx = decoder(plan(0))
        rx.count = 160
        self.assertFalse(rx.retry_needed())
        rx.meter.db[0] = 20
        self.assertTrue(rx.retry_needed())
        rx.retry = True
        self.assertFalse(rx.retry_needed())
        rx.retry = False
        rx.stations[49700] = 'BBC Radio4'
        self.assertFalse(rx.retry_needed())

    def test_pcm(self):
        for rate in (16000,24000,32000,48000):
            x = (10000*np.sin(np.arange(rate*120//1000)*(2*np.pi*500/rate))).astype('<i2')
            stereo = np.column_stack((x,np.zeros_like(x))).tobytes()
            mono = np.frombuffer(dab.mono_pcm(stereo,rate),'<i2')
            self.assertEqual(mono.size,3000)
            self.assertEqual(np.argmax(abs(np.fft.rfft(mono))),60)
            self.assertLessEqual(abs(mono).max(),5000)

    def test_metadata_and_pcm_offsets(self):
        for n in (16,40):
            rx = decoder(plan(49700,n))
            def record(kind, value, data):
                return struct.pack('<cII',kind,value,len(data))+data
            label = b'BBC Radio4      '
            stream = (record(b'S',49700,label)+record(b'P',49700,label)+
                      record(b'A',48000,b'')+record(b'A',48000,b'\1\0\1\0'*11520))
            rx.proc = SimpleNamespace(stdout=io.BytesIO(stream))
            rx.read()
            self.assertTrue(rx.failed)  # EOF
            self.assertEqual(rx.stations,{49700:'BBC Radio4'})
            self.assertEqual(rx.playing,49700)
            frame = bytes(n*42)+bytes([21])*n
            packet = rx.packet(frame)
            self.assertEqual(packet[n+1],1)
            self.assertEqual(packet[42*n:42*n+1600],b'\1\0'*800)
            self.assertEqual(packet[42*n+1600:43*n+1600],bytes([21])*n)
            self.assertEqual(json.loads(packet[43*n+1604:])['stations'],[[49700,'BBC Radio4']])
            rx.audio.clear()
            self.assertEqual(rx.packet(frame),frame)

    def test_offset(self):
        rng = np.random.default_rng(127)
        noise = rng.normal(size=dab.BLOCK)+1j*rng.normal(size=dab.BLOCK)
        self.assertEqual(dab.carrier_offset(noise),0)
        bins = np.zeros((26,2048),complex)
        bins[:,1:769] = np.exp(1j*rng.random((26,768))*2*np.pi)
        bins[:,-768:] = np.exp(1j*rng.random((26,768))*2*np.pi)
        symbols = np.fft.ifft(bins,axis=1)
        samples = np.hstack([symbols[:,-504:],symbols]).ravel()[:dab.BLOCK]
        for hz in (-1420,0,670):
            iq=samples*np.exp(2j*np.pi*hz*np.arange(dab.BLOCK)/dab.RATE)
            self.assertAlmostEqual(dab.carrier_offset(iq),hz,delta=35)

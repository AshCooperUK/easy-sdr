"""Amateur TV discovery, storage and switching without a USB device."""
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import datv
import freeview
from test_freeview import packet, table

SERVICE = dict(name='Test',hz=437000000,code='1/2',rate=333000,sid=5,number=None)


class AmateurTV(unittest.TestCase):
    def test_clipping_recovery_resets_per_tune(self):
        dev=MagicMock(valid_gains_db=[0,19.7,29.7,40.2],center_freq=146500000)
        dev.read_bytes.side_effect=lambda n: bytes([255 if dev.gain in ('auto',40.2) else 127])*n
        stop=threading.Event()
        self.assertEqual(datv.settle(dev,stop)[0],127)
        self.assertEqual(dev.gain,29.7)
        dev.read_bytes.side_effect=lambda n: bytes([123])*n
        self.assertEqual(datv.settle(dev,stop)[0],123)
        self.assertEqual(dev.gain,'auto')
        stop.set()
        dev.read_bytes.reset_mock()
        self.assertFalse(datv.settle(dev,stop))
        dev.read_bytes.assert_not_called()

    def test_noise_and_centre_spike_are_not_stations(self):
        rng = np.random.default_rng(43)
        noise = rng.normal(145,10,datv.BLOCK*3)
        self.assertEqual(datv.candidates(noise.astype('u1')),[])
        iq = noise.astype('f').view(np.complex64)
        spectrum = np.fft.fft(iq)
        spectrum[abs(np.fft.fftfreq(len(iq),1/datv.SAMPLE_RATE))<155000] *= 4
        spectrum[0] = 128*len(iq)*(1+1j)
        raw = np.fft.ifft(spectrum).astype('F').view('f').clip(0,255).astype('u1')
        self.assertIn(333000,datv.candidates(raw))

    def test_video_and_name_required(self):
        pat = packet(0,table(0,1,bytes([0,5,224,33])))
        pmt = packet(33,table(2,5,bytes([224,34,240,0,2,224,34,240,0])))
        sdt = packet(17,table(0x42,1,bytes([0,1,255,0,5,255,128,9,72,7,1,0,4])+b'Test'))
        with patch('datv.command'), patch('datv.subprocess.run') as run:
            run.return_value.returncode = 0
            for data in (b'',pat+sdt,pat+pmt,pat+pmt+sdt):
                run.return_value.stdout = data
                found = datv.identify(b'',437000000,333000,threading.Event())
                self.assertEqual(found,[SERVICE] if data==pat+pmt+sdt else [])

    def test_persistent_separate_list(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'datv.json'
            datv.save(path,[SERVICE])
            extra = dict(SERVICE,name='Another',hz=146500000)
            self.assertEqual(datv.save(path,[extra,SERVICE]),[extra,SERVICE])
            self.assertEqual(datv.save(path,[]),[extra,SERVICE])
            path.write_text(json.dumps([dict(SERVICE,code='other'),dict(SERVICE,rate=0)]))
            self.assertEqual(datv.load(path),[])

    def test_switch_modes_and_return_without_rescanning_freeview(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'freeview.json'
            original = [dict(sid=5,hz=554000000,name='TV')]
            path.write_text(json.dumps(original))
            socket = MagicMock()
            replies = queue.Queue()
            socket.send.side_effect = lambda raw: replies.put(json.loads(raw))

            def requests():
                self.assertEqual(replies.get(timeout=2)['channels'],original)
                yield json.dumps(dict(serial=1,action='datvList'))
                self.assertEqual(replies.get(timeout=2)['amateur'],[])
                yield json.dumps(dict(serial=2,action='datvScan'))
                self.assertEqual(replies.get(timeout=2)['amateur'],[SERVICE])
                yield json.dumps(dict(serial=3,action='datvPlay',index=0))
                self.assertEqual(replies.get(timeout=2)['playing'],0)
                yield json.dumps(dict(serial=4,action='stop'))
                self.assertEqual(replies.get(timeout=2)['channels'],original)

            socket.__iter__.side_effect = requests
            with patch('datv.scan',return_value=[SERVICE]), patch('datv.play') as play:
                freeview.session(socket,path)
                self.assertEqual(play.call_args.args[0],SERVICE)
            self.assertEqual(json.loads(path.read_text()),original)
            self.assertEqual(datv.load(path.with_name('datv.json')),[SERVICE])

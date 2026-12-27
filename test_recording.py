"""Exercise the actual MP3 encoder and WebSocket protocol with a synthetic tone."""
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

import numpy as np
from websockets.sync.client import connect
from websockets.sync.server import serve

import freeview
import recording
import scanner


class RecordingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.options = dict(hz=446006250, started='2026-12-27T01:23:45', remote=False)
        self.sample = (16000*np.sin(2*np.pi*500*np.arange(32000)/25000)).astype('<i2').tobytes()
        self.name = '446.00625 MHz - 01-23-45-27-12-2026.mp3'

    def run_session(self, remote):
        with serve(lambda ws: recording.session(ws, self.data), '127.0.0.1', 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with connect(f'ws://127.0.0.1:{server.socket.getsockname()[1]}/record', proxy=None) as ws:
                    ws.send(json.dumps(dict(self.options, remote=remote)))
                    for i in range(0,len(self.sample),1600):
                        ws.send(self.sample[i:i+1600])
                    ws.send('stop')
                    info = json.loads(ws.recv(timeout=5))
                    chunks = []
                    while (chunk := ws.recv(timeout=5))!='done':
                        self.assertIsInstance(chunk,bytes)
                        chunks.append(chunk)
                    return info,b''.join(chunks)
            finally:
                server.shutdown()
                thread.join(5)

    def check_audio(self, mp3):
        pcm = subprocess.check_output([freeview.ffmpeg(),'-loglevel','error','-f','mp3','-i','pipe:0',
                                      '-f','s16le','-ar','24000','pipe:1'],input=mp3)
        audio = np.frombuffer(pcm, dtype='<i2')
        self.assertAlmostEqual(len(audio)/24000,1.28,delta=.1)
        self.assertAlmostEqual(np.abs(np.fft.rfft(audio)).argmax()*24000/len(audio),500,delta=1)

    def test_local_no_server_file(self):
        info, mp3 = self.run_session(False)
        self.assertEqual(info,dict(folder='446.00625 MHz',name=self.name))
        self.check_audio(mp3)
        self.assertEqual(list(self.data.iterdir()),[])

    def test_remote_no_overwrite_or_browser_audio(self):
        for expected in (self.name,self.name[:-4]+' (2).mp3'):
            info, mp3 = self.run_session(True)
            self.assertEqual(mp3,b'')
            self.assertEqual(info['name'],expected)
            self.check_audio((self.data/'recordings'/'446.00625 MHz'/expected).read_bytes())

    def test_only_numeric_frequencies_and_valid_dates(self):
        for bad in [dict(hz='../escape'),dict(hz=0),dict(remote='false'),dict(started='2025-02-29T00:00:00')]:
            with self.assertRaises(ValueError):
                recording.metadata(json.dumps(dict(self.options,**bad)))
        self.assertEqual(recording.metadata(json.dumps(dict(self.options,hz=88000000)))[1],'88 MHz')
        page=scanner.page()
        self.assertLess(page.index('/recording.js'),page.index('/live.js'))
        self.assertNotIn('/recording.js',scanner.page(True))

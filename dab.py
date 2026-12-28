"""DAB Mode I playback. Only the scanner owns the dongle. No recordings or ports."""
import json
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading

import numpy as np

RATE = 2_048_000
BLOCK = 65536  # Exactly 32 ms
WORKER = Path(__file__).with_name('dab-worker.exe' if sys.platform == 'win32' else 'dab-worker')


def mono_pcm(data, rate):
    """Convert the decoder's stereo pairs to the existing 25 kHz mono stream."""
    pcm = np.frombuffer(data, dtype='<i2').reshape(-1, 2).mean(axis=1)
    count = round(len(pcm)*25000/rate)
    output = np.interp(np.arange(count)*(rate/25000), np.arange(len(pcm)), pcm)
    return output.astype('<i2').tobytes()


def carrier_offset(samples):
    """Estimate subcarrier phase and resolve 1 kHz ambiguity at the band edges."""
    x = samples - samples.mean()
    lag = np.vdot(x[:-2048], x[2048:])
    if abs(lag) < .05 * np.vdot(x,x).real:
        return 0
    fraction = np.angle(lag)*1000/(2*np.pi)
    # The 1536 carriers are spaced 1 kHz apart, either side of a DC null.
    power = abs(np.fft.fft(x.reshape(-1,8192)*np.hanning(8192),axis=1))**2
    power = np.mean(power,axis=0)
    shifts = np.arange(-6,7)*1000+fraction
    bins = np.rint(shifts/250).astype(int)[:,None]
    offsets = np.arange(1,5)
    def edge(side):
        pos = bins + side*3074
        return np.log((power[pos-side*offsets].mean(axis=1)+1e-20) /
                      (power[pos+side*offsets].mean(axis=1)+1e-20))
    scores = edge(1)+edge(-1)
    return round(float(shifts[np.argmax(scores)])) if max(scores)>2 else 0


class Programme:
    def __init__(self, plan, meter):
        channel = next(c for c in plan if c)
        self.center, _, self.wanted = channel
        self.index, self.n = plan.index(channel), len(plan)
        self.meter = meter
        self.pending = bytearray()
        self.audio = bytearray()
        self.rotation = None
        self.corrected = False
        self.retry = False
        self.step = 1
        self.phase = 1
        self.started = False
        self.stations = {}
        self.playing = 0
        self.lock = threading.Lock()
        self.input = queue.Queue(12)
        self.proc = None
        self.failed = False
        self.count = 0
        self.last = None

    def start(self):
        try:
            command = [str(WORKER),str(self.wanted)]
            if self.corrected and not self.retry:
                command.append('centred')
            self.proc = subprocess.Popen(command,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except OSError:
            self.failed = True
            return
        for target in (self.write, self.read):
            threading.Thread(target=target, daemon=True).start()

    def close(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            try:
                self.input.put_nowait(None)
            except queue.Full:
                pass

    def write(self):
        # A slow decoder must never block USB callbacks.
        try:
            with self.proc.stdin as stream:
                while (data := self.input.get()) is not None:
                    stream.write(data)
        except (OSError, ValueError):
            self.failed = True

    def read(self):
        try:
            with self.proc.stdout as stream:
                while header := stream.read(9):
                    kind, value, size = struct.unpack('<cII', header)
                    if size > 131072 or kind not in (b'S', b'P', b'A'):
                        break
                    data = stream.read(size)
                    if len(data) != size:
                        break
                    if kind == b'A':
                        if not size or size%4 or value not in (16000,24000,32000,48000):
                            continue
                        pcm = mono_pcm(data, value)
                        with self.lock:
                            self.audio.extend(pcm)
                            if len(self.audio)>50000:
                                del self.audio[:-24000]
                    else:
                        label = ' '.join(data.decode('utf8','replace').replace('\0','').split())[:64]
                        if label and 0 < value <= 65535:
                            with self.lock:
                                self.stations[value] = label
                                if kind == b'P':
                                    self.playing = value
        except (OSError, ValueError, struct.error):
            pass
        finally:
            self.failed = True

    def packet(self, frame):
        with self.lock:
            # DAB+ delivers up to 120 ms of PCM together. Prebuffer before playing.
            self.started = len(self.audio) >= (1600 if self.started else 12000)
            pcm = b''
            if self.started:
                pcm = bytes(self.audio[:1600])
                del self.audio[:1600]
            status = (self.playing, self.failed, tuple(self.stations.items()))
        if pcm:
            frame = bytearray(frame)
            frame[self.n+self.index] = 1
            frame[self.n*42:self.n*42] = pcm
        if self.last != status or self.count%30 == 0:
            self.last = status
            frame += b'DAB:'+json.dumps(dict(playing=status[0],error=status[1],
                                           stations=status[2]), separators=(',',':')).encode()
        self.count += 1
        return frame

    def retry_needed(self):
        # Try a fresh acquisition once on a strong block with no service names.
        return (self.count >= 160 and not self.retry and not self.failed and
                not self.stations and self.meter.db[0] >= 8)

    def feed(self, raw):
        self.pending.extend(raw.tobytes())
        if len(self.pending) < BLOCK*2:
            return None
        data = self.pending[:BLOCK*2]
        del self.pending[:BLOCK*2]
        samples = (np.frombuffer(data,np.uint8).astype(np.float32)-127.5).view(np.complex64)
        if self.rotation is None:
            offset = carrier_offset(samples)
            self.corrected = offset != 0
            omega = -2j*np.pi*offset/RATE
            self.rotation = np.exp(omega*np.arange(BLOCK)).astype(np.complex64)
            self.step = np.exp(omega*BLOCK)
        if self.step != 1:
            samples *= self.rotation*np.complex64(self.phase)
            self.phase *= self.step
            data = np.clip(samples.view(np.float32)+128,0,255).astype('u1').tobytes()
        if not self.proc and not self.failed:
            self.start()
        if not self.failed:
            try:
                self.input.put_nowait(data)
            except queue.Full:
                self.failed = True
        # Keep the central 1 MHz for the existing waterfall and guard detector.
        spectrum = np.fft.fft(samples)
        self.waterfall_fft = spectrum
        view = np.fft.ifft(np.concatenate((spectrum[:16000],spectrum[-16000:])))
        return self.packet(self.meter.frame(view))

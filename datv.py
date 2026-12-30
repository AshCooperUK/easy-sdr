"""Receive-only UK narrowband amateur TV. Owns the tuner only inside a TV job."""
import contextlib
import json
import logging
from pathlib import Path
import subprocess
import sys
import threading
import time

import numpy as np

import freeview

WORKER = Path(__file__).with_name('datv-worker.exe' if sys.platform=='win32' else 'datv-worker')
FLAGS = getattr(subprocess,'CREATE_NO_WINDOW',0)
SAMPLE_RATE = 2_000_000
BLOCK = 131072
# BATC activity centres, simplex and repeater frequencies (1 MHz output raster).
CENTRES = (437_000_000,146_500_000,71_000_000,1_255_000_000,1_275_000_000,
           1_248_000_000,1_248_500_000,1_249_000_000,
           *range(1_300_000_000,1_325_000_001,1_000_000))
RATES = (62500,125000,250000,333000,500000,1000000)
CODES = ('1/2','2/3','3/4','5/6','7/8','S2')


def command(rate, code):
    if not WORKER.is_file():
        raise RuntimeError('Amateur TV decoder is missing. Update the receiver helper.')
    mode = ['DVB-S2','--ldpc-bf','10'] if code=='S2' else ['DVB-S','--cr',code]
    return [str(WORKER),'-f',str(SAMPLE_RATE),'--sr',str(rate),'--standard',*mode,
            '--fastlock','--sampler','rrc']


def load(path):
    try:
        items = json.loads(path.read_text(encoding='utf8'))
        if isinstance(items,list):
            return [x for x in items if isinstance(x,dict) and x.get('hz') in CENTRES
                    and x.get('rate') in RATES and x.get('code') in CODES
                    and type(x.get('sid')) is int and 0<x['sid']<=65535
                    and isinstance(x.get('name'),str)]
    except (OSError,ValueError):
        pass
    return []


def save(path, found):
    # Portable stations may be off air on the next pass. Preserve past locks.
    saved = load(path)
    if not found:
        return saved
    merged = {(x['hz'],x['sid']):x for x in saved+found}
    items = sorted(merged.values(),key=lambda x:(x['name'].casefold(),x['hz']))
    path.parent.mkdir(parents=True,exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(items,indent=2),encoding='utf8')
    temp.replace(path)
    return items


def candidates(raw):
    """Compare both sides of a plausible QPSK passband to nearby noise.
    Ignore the DC spike and isolated narrow carriers. This only prioritises
    decoder trials, never supplies a station name or a positive detection.
    """
    iq = (np.frombuffer(raw,np.uint8).astype('f')-127.5).view(np.complex64)
    blocks = iq.reshape(-1,1024)*np.hanning(1024)
    power = np.mean(abs(np.fft.fft(blocks))**2,axis=0)
    db = 10*np.log10(power+1e-9)
    bins = np.fft.fftfreq(1024,1/SAMPLE_RATE)
    scores = []
    for rate in RATES:
        scores_lr = []
        for side in (-bins,bins):
            inside = db[(side>rate*.10)&(side<rate*.38)]
            outside = db[(side>rate*.71)&(side<min(rate,880000))]
            scores_lr.append(np.median(inside)-np.median(outside))
        if min(scores_lr)>2.0:
            scores.append((min(scores_lr),rate))
    return [rate for score,rate in sorted(scores,reverse=True)[:2]]


def identify(raw,hz,rate,stop):
    for code in CODES:
        if stop.is_set():
            break
        try:
            result = subprocess.run(command(rate,code),input=raw,stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL,timeout=4,creationflags=FLAGS)
        except subprocess.TimeoutExpired:
            raise RuntimeError('The amateur TV decoder took too long. Try again.')
        if result.returncode:
            raise RuntimeError('The amateur TV decoder stopped. Check the receiver installation.')
        directory = freeview.Directory()
        directory.feed(result.stdout)
        services = directory.services(hz)
        if services:
            return [dict(item,rate=rate,code=code) for item in services]
    return []


@contextlib.contextmanager
def receiver(device_index=0):
    from rtlsdr import RtlSdr
    with contextlib.closing(RtlSdr(device_index=device_index)) as dev:
        dev.sample_rate = SAMPLE_RATE
        yield dev


def capture(dev,blocks,stop):
    data = bytearray()
    for _ in range(blocks):
        if stop.is_set():
            break
        data.extend(bytes(dev.read_bytes(BLOCK)))
    return data


def settle(dev,stop):
    """Check the ADC before both discovery and playback, per frequency."""
    dev.gain = 'auto'
    gains = sorted(set(getattr(dev,'valid_gains_db',[]) or []))
    steps = list(dict.fromkeys(min(gains,key=lambda g:abs(g-t)) for t in (40,30,20,10,0))) if gains else []
    for gain in [None,*steps]:
        if stop.is_set():
            return bytearray()
        if gain is not None:
            dev.gain = gain
        capture(dev,3,stop)
        sample = capture(dev,3,stop)
        if not sample or stop.is_set():
            return bytearray()
        a = np.frombuffer(sample,dtype=np.uint8)
        if np.mean((a==0)|(a==255)) <= .0005:
            if gain is not None:
                logging.info('Amateur TV %d Hz overload cleared at %.1f dB',dev.center_freq,gain)
            return sample
    logging.warning('Amateur TV %d Hz still clipping',dev.center_freq)
    return sample


def scan(stop,progress,device_index=0):
    command(333000,'1/2')  # Verify the optional worker before opening USB.
    found = []
    with receiver(device_index) as dev:
        for n,hz in enumerate(CENTRES,1):
            if stop.is_set():
                break
            progress(n,hz,len(found))
            dev.center_freq = hz
            sample = settle(dev,stop)
            if stop.is_set():
                break
            rates = candidates(sample)
            if hz in (437_000_000,146_500_000):
                rates = list(dict.fromkeys([333000,*rates]))
            if not rates:
                continue
            logging.info('Amateur TV checking %d Hz at %s symbols/s',hz,rates)
            # Read a continuous burst. Reuse it for every code and rate.
            sample = capture(dev,84,stop)
            for rate in rates:
                services = identify(sample,hz,rate,stop)
                if services:
                    found.extend(services)
                    break
    return found


def play(item,stop,send,device_index=0):
    """Pipe IQ -> LeanDVB -> FFmpeg -> browser. Never record aerial samples."""
    options = dict(stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=FLAGS)
    decoder = command(item['rate'],item['code'])
    encoder = freeview.command(freeview.ffmpeg(),item['sid'])
    with receiver(device_index) as dev, contextlib.ExitStack() as stack:
        dev.center_freq = item['hz']
        settle(dev,stop)
        if stop.is_set():
            return
        demod = stack.enter_context(subprocess.Popen(decoder,stdin=subprocess.PIPE,**options))
        stack.callback(demod.kill)
        video = stack.enter_context(subprocess.Popen(encoder,stdin=demod.stdout,**options))
        stack.callback(video.kill)
        demod.stdout.close()
        last = time.monotonic()
        done = threading.Event()

        def guard():
            # A missing signal or a stalled encoder can block both pipes.
            while not done.wait(.1):
                if stop.is_set() or video.poll() is not None or time.monotonic()-last>18:
                    demod.kill()
                    video.kill()
                    return

        def output():
            nonlocal last
            try:
                while not stop.is_set():
                    chunk = video.stdout.read1(65536)
                    if not chunk:
                        break
                    send(chunk)
                    last = time.monotonic()
            except Exception:
                stop.set()

        reader = threading.Thread(target=output,daemon=True)
        watcher = threading.Thread(target=guard,daemon=True)
        reader.start()
        watcher.start()
        try:
            while not stop.is_set() and demod.poll() is None:
                demod.stdin.write(bytes(dev.read_bytes(BLOCK)))
        except BrokenPipeError:
            pass
        finally:
            done.set()
            watcher.join()
            demod.kill()
            video.kill()
            reader.join(timeout=2)
        if not stop.is_set():
            raise RuntimeError('No amateur TV picture. The station may be off air.')

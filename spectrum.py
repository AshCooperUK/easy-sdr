"""Priority, receive-only measurements. No radio presets or saved gains are written."""
from contextlib import contextmanager
import json
import logging
import time

import numpy as np
import iptv

RATE = 2048000
N = 8192
BIN = RATE // N
WINDOW = np.hanning(N).astype(np.float32)
POWER = (127.5 * WINDOW.sum()) ** 2
LOW, HIGH = 24000000, 1766000000


def config(raw):
    if not isinstance(raw, str) or len(raw) > 4096:
        raise ValueError
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError
    centre, span, gain = (obj.get(k) for k in ('centre','span','gain'))
    if not all(type(v) is int for v in (centre, span, gain)):
        raise ValueError
    if (not 50000 <= span <= 30000000 or span % 1000 or
            not LOW <= centre - span//2 < centre + span//2 <= HIGH or not 0 <= gain <= 50):
        raise ValueError
    marker = obj.get('marker')
    if marker is not None and (type(marker) is not int or not centre-span//2 <= marker < centre+span//2):
        raise ValueError
    return (centre, span, gain), marker


class SelectionError(Exception):
    pass


def receiver_choice(obj):
    target, override = obj.get('receiver'), obj.get('override')
    if target is not None and (not isinstance(target,str) or not target or len(target)>300):
        raise SelectionError('Invalid receiver. Select a connected SDR.')
    if override is not None and (not target or not isinstance(override,str) or not override):
        raise SelectionError('Select a receiver before overriding an assignment.')
    return target,override


def matches(hub,index,target,override):
    devices = hub.assignments.devices
    if index>=len(devices) or (target and devices[index]['spectrumKey']!=target):
        return False
    role = hub.assignments.role(index)
    if role=='disabled':
        return False
    if override is not None:
        return bool(target and role==override)
    return index in hub.assignments.candidates('spectrum',service='web')


@contextmanager
def reserve(hub,target=None,override=None):
    with hub.lock:
        # A rapid Freeze / Resume can beat the previous socket's final USB read.
        def options():
            hub.assignments.detect(hub.count())
            return [i for i in range(len(hub.assignments.devices)) if matches(hub,i,target,override)]
        def available():
            return [i for i in options() if i not in hub.priority and hub.device(i).tv_active!='spectrum']
        if hub.priority and not available():
            hub.lock.wait_for(lambda: hub.closed or available(),timeout=.55)
        def rank(i):
            r = hub.device(i)
            cost = (5 if r.recording_tab is not None else 4 if i in hub.scans else
                    3 if i in hub.feeds or r.tv_active else 2 if r.tabs else
                    1 if getattr(r,'guide_active',False) is True else 0)
            return cost, hub.assignments.role(i)!='spectrum', i
        choices = available()
        if target and not choices:
            if not any(d['spectrumKey']==target for d in hub.assignments.devices):
                raise SelectionError('Selected SDR disconnected. Choose another receiver.')
            if not options():
                raise SelectionError('Check the receiver assignment and select the SDR again.')
            raise SelectionError('Another analyser is using this receiver. Choose a different SDR.')
        if not choices or hub.closed:
            raise iptv.Busy()
        i = min(choices, key=rank)
        radio = hub.device(i)
        identity = hub.assignments.devices[i]['spectrumKey']
        # Mark pending before signalling a worker to stop. No waiting client
        # may jump into the gap between USB close and the exclusive context.
        hub.priority.add(i)
    try:
        with hub.lock:
            if i in hub.feeds:
                # Network viewers must wait on the same connection, not see EOF.
                hub.feeds[i].preempted = not hub.feeds[i].released
                hub.feeds[i].stop.set()
            if i in hub.scan_stops:
                hub.scan_stops[i].set()
            end = time.monotonic()+9
            while i in hub.feeds or i in hub.scans or radio.tv_active:
                if hub.closed or time.monotonic() > end:
                    raise iptv.Busy()
                hub.lock.wait(.1)
            if hub.closed:
                raise iptv.Busy()
            hub.assignments.detect(hub.count())
            if not matches(hub,i,identity,override):
                raise SelectionError('Receiver changed. Select an SDR again.')
        with radio.exclusive('spectrum'):
            yield radio
    finally:
        with hub.lock:
            radio.spectrum_hz = None
            hub.priority.discard(i)
            hub.lock.notify_all()


def tiles(centre, span):
    # Stay on one side of DC and out of the tuner's roll-off. Each tile
    # covers a half-open interval on the same frequency grid.
    base = centre-span//2
    count = span//BIN
    pieces = (count+2999)//3000
    for j in range(pieces):
        a,b = j*count//pieces,(j+1)*count//pieces
        offset = 384 if base+a*BIN-96000 >= LOW else -(b-a)-384
        yield base+(a-offset)*BIN, offset, b-a


def measure(raw, offset, size):
    samples = np.frombuffer(raw, np.uint8)
    clip = np.count_nonzero((samples == 0) | (samples == 255)) / len(samples)
    iq = (samples.astype(np.float32)-127.5).view(np.complex64).reshape(-1,N)
    fft = np.fft.fft(iq*WINDOW, axis=1)
    start = offset % N
    power = (np.abs(fft[:, start:start+size])**2).mean(axis=0)/POWER
    return 10*np.log10(np.maximum(power,1e-14)), clip


def packet(power, centre, span, gain, clip, marker=None):
    # Preserve the true peak bin within each display column for accurate markers.
    step = (len(power)+1599)//1600
    bins = np.pad(power,(0,-len(power)%step),constant_values=-np.inf).reshape(-1,step)
    indexes = np.argmax(bins,axis=1) + np.arange(len(bins))*step
    # Read the fixed frequency before reducing the trace to one peak per column.
    level = None
    if marker is not None:
        index = min(len(power)-1, round((marker-centre+span//2)/BIN))
        level = round(float(power[index]),1)
    return dict(marker=marker,markerLevel=level,centre=centre,span=span,gain=gain,clip=round(clip*100,3),bin=BIN,
                floor=round(float(np.median(power)),1),
                bins=indexes.tolist(),levels=np.rint(power[indexes]*10).astype(int).tolist())


def session(socket, sharing):
    from rtlsdr import RtlSdr
    from rtlsdr.librtlsdr import librtlsdr
    def send(**data):
        socket.send(json.dumps(data,separators=(',',':')))
    try:
        raw = socket.recv(timeout=6)
        requested, marker = config(raw)
        target,override = receiver_choice(json.loads(raw))
        hub = sharing.hub
        send(status='acquiring')
        with reserve(hub,target,override) as radio:
            with hub.lock:
                identity = hub.assignments.devices[radio.index]['spectrumKey']
                radio.cancel_use.clients = (getattr(socket,'client_ip',''),)
            sdr = RtlSdr(device_index=radio.index)
            try:
                sdr.sample_rate = RATE
                last = None
                current = None
                heartbeat = time.monotonic()
                send(status='live',device=radio.index+1,receiver=identity)
                while not hub.closed:
                    centre,span,gain = requested
                    if current != requested:
                        applied = min(sdr.valid_gains_db,key=lambda g:abs(g-gain))
                        sdr.gain = applied
                        radio.spectrum_hz = centre
                        current = requested
                        last = None
                    parts, peak_clip = [],0
                    for lo,offset,size in tiles(centre,span):
                        try:
                            msg = socket.recv(timeout=0)
                            heartbeat = time.monotonic()
                            if msg != 'ping':
                                requested, marker = config(msg)
                                if requested != current:
                                    break
                        except TimeoutError:
                            if time.monotonic()-heartbeat>20:
                                return
                        if radio.cancel_use.is_set():
                            send(error='Stopped in Advanced settings. Press Retry to start again.')
                            return
                        if hub.closed:
                            return
                        if last != lo:
                            sdr.center_freq = lo
                            if librtlsdr.rtlsdr_reset_buffer(sdr.dev_p):
                                raise OSError('SDR buffer reset failed')
                            sdr.read_bytes(65536)
                            last = lo
                        raw = sdr.read_bytes(262144 if span<=750000 else 65536)
                        power,clip = measure(raw,offset,size)
                        parts.append(power)
                        peak_clip = max(peak_clip,clip)
                    else:
                        send(requested=gain,**packet(np.concatenate(parts),centre,span,applied,peak_clip,marker))
            finally:
                sdr.close()
    except SelectionError as exc:
        send(error=str(exc))
    except iptv.Busy:
        send(error='No SDR available. Check assignments in Advanced settings or close another analyser.')
    except (TimeoutError,ValueError):
        send(error='Use a range between 24 and 1766 MHz and a span of 0.05 to 30 MHz.')
    except Exception as exc:
        from websockets.exceptions import ConnectionClosed
        if not isinstance(exc,ConnectionClosed):
            logging.warning('Spectrum receiver: %s',exc)
            send(error='Receiver unavailable. Check the dongle and try again.')

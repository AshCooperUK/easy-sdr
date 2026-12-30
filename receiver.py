"""Receive one window of up to 40 analogue voice presets from an RTL-SDR."""
from concurrent.futures import ThreadPoolExecutor
import struct
import numpy as np
import dab
from rds import ProgrammeService

RATE = 1_000_000
# Keep DC outside PMR446 and move the strongest clipping images (-3 times
# each carrier offset, wrapped at RATE) outside all 16 preset passbands.
CENTER = 446_225_000
CHANNELS = 446_006_250 + 12_500 * np.arange(16)
BLOCK = 32_000        # 32 ms, also a whole number of USB packets
DEFAULT_PLAN = tuple((int(hz),'NFM') for hz in CHANNELS)
FFT = 40_000
AUDIO = 25_000
SAMPLES = 800


class FineTuner:
    """Per-channel baseband correction, independent of the USB tuner centre."""
    def __init__(self, plan):
        self.enabled = np.array([bool(ch and len(ch)==3 and ch[2]) for ch in plan])
        self.hz = np.zeros(len(plan), dtype=np.int32)
        self.history = np.full((len(plan), 6), np.nan)
        self.wide = any(ch and ch[1]=='WFM' for ch in plan)
        self.limit = 12500 if self.wide else 2500
        self.tolerance = 450 if self.wide else 75

    def measure(self, indices, error, db):
        # Add the residual error to the correction already in use. Reject
        # weak signals, nearby channels and estimates that follow speech.
        h = self.history
        h[:, :-1] = h[:, 1:]
        h[:, -1] = np.nan
        estimate = self.hz[indices] + error
        valid = self.enabled[indices] & (db >= 9) & (abs(estimate) <= self.limit)
        h[indices[valid], -1] = estimate[valid]
        self.hz[np.isnan(h).all(axis=1)] = 0
        ready = np.flatnonzero(np.isfinite(h).all(axis=1))
        if not ready.size:
            return
        recent = h[ready]
        target = np.median(recent, axis=1)
        steady = np.median(abs(recent-target[:,None]), axis=1) < self.tolerance
        move = steady & (abs(target-self.hz[ready]) >= self.tolerance)
        self.hz[ready[move]] = np.rint(target[move]/25).astype(int)*25

    def trailer(self):
        return b'AFC:'+self.hz.astype('<i2').tobytes()


def fine_tuner(plan):
    return FineTuner(plan) if any(ch and len(ch)==3 and ch[2] is True for ch in plan) else None


class Receiver:
    def __init__(self, plan=DEFAULT_PLAN):
        self.afc = fine_tuner(plan)
        self.enabled = np.array([item is not None for item in plan])
        self.am = np.array([bool(item and item[1]=='AM') for item in plan])
        freqs = [item[0] for item in plan if item]
        # Leave DC clear, including at the upper end of the tuner range.
        self.center = ((max(freqs)+31250+124)//125)*125
        if self.center > 1_750_000_000:
            self.center = ((min(freqs)-31250)//125)*125
        offsets = np.array([(item[0] if item else freqs[0])-self.center for item in plan])
        # Each column is a slice centred on its own preset in keypad order.
        fft_centers = np.rint(offsets*BLOCK/RATE).astype(int)
        self.columns = fft_centers[:,None]+np.arange(-200,200)
        self.reference = (np.arange(-12800,-400) if self.center>max(freqs)
                          else np.arange(400,12800))
        self.previous = np.zeros(FFT - BLOCK, dtype=np.complex64)
        self.window = np.hanning(BLOCK).astype(np.float32)
        self.open = np.zeros(len(plan), dtype=bool)
        self.levels = np.zeros(len(plan))
        self.gain = np.full(len(plan), 1.5)
        self.spectrum = np.zeros(40*len(plan))

        # The 25 Hz FFT grid leaves at most 12.5 Hz residual carrier
        # error. The discriminator and AM envelope are phase independent.
        center_bins = np.rint(offsets/25).astype(int)
        bins = np.rint(np.fft.fftfreq(1000)*1000).astype(int)
        self.passbands = center_bins[:, None] + bins
        taper = np.clip((abs(bins)*25-4000)/1700, 0, 1)
        self.rf_filter = (0.5 + 0.5*np.cos(np.pi*taper)).astype(np.float32)
        f = np.fft.rfftfreq(1000, 1/AUDIO)
        # Remove carrier error and sub-audible tones. Roll off the top of
        # the voice band and apply FM de-emphasis.
        self.voice = ((1-np.exp(-(f/240)**6)) / np.sqrt(1+(f/3000)**16)
                      / np.sqrt(1+(f/850)**2)).astype(np.float32)

    def demodulate(self, extended, channels):
        """Overlap-save frequency channeliser and NFM discriminator."""
        rf = np.fft.fft(extended)
        bins = self.passbands[channels]
        if self.afc:
            bins = bins + self.afc.hz[channels,None]//25
        iq = np.fft.ifft(rf[bins] * self.rf_filter, axis=1)
        deviation = np.angle(iq*np.roll(iq.conj(), 1, axis=1)) * (AUDIO/(2*np.pi*2500))
        am = self.am[channels]
        if self.afc:
            # Average the discriminator over the unpadded samples. For AM
            # use the carrier peak so envelope minima cannot bias the phase.
            self.error[channels] = deviation[:,101:900].mean(axis=1)*2500
            if am.any():
                carrier = abs(rf[bins[am]])**2
                peak = np.argmax(carrier,axis=1)
                self.error[channels[am]] = ((peak+500)%1000-500)*25
        if am.any():
            envelope = np.abs(iq[am])
            deviation[am] = envelope/np.maximum(envelope.mean(axis=1,keepdims=True),1e-9)-1
        filtered = np.fft.irfft(np.fft.rfft(deviation, axis=1)*self.voice, axis=1)
        audio = filtered[:,100:-100]
        rms = np.sqrt(np.mean(audio**2, axis=1))
        wanted = np.clip(0.18/np.maximum(rms,0.01),0.35,4)
        old = self.gain[channels]
        new = old + np.where(wanted < old, 0.65, 0.08)*(wanted-old)
        self.gain[channels] = new
        audio *= np.linspace(old,new,SAMPLES).T
        return (np.tanh(audio)*32000).astype('<i2')

    def frame(self, samples, monitor=False):
        # Estimate noise from a broad reference including both shoulders.
        # Clip nothing on the input. The median resists narrow carriers.
        power = np.abs(np.fft.fft(samples*self.window))**2
        self.waterfall_power = power
        floor = max(float(np.median(power[self.reference]))/np.log(2),1e-12)
        columns = self.columns
        if self.afc:
            self.error = np.full(len(self.enabled),np.nan)
            columns = columns + np.rint(self.afc.hz[:,None]*BLOCK/RATE).astype(int)
        band = power[columns]
        band[~self.enabled] = 0
        ratio = band[:,50:350].mean(axis=1)/floor
        db = 10*np.log10(np.maximum(ratio,1e-6))
        self.levels = np.maximum(db, self.levels*.60+db*.40)
        # Hysteresis keeps marginal signals from repeatedly opening the gate.
        self.open = db > np.where(self.open,3.5,6.0)
        # An open-squelch tab needs the genuine discriminator output from
        # quiet channels too. Leave signal detection independent of playback.
        present = self.enabled if monitor else self.open
        active = np.flatnonzero(present)
        row = band.reshape(-1,10).mean(axis=1)/floor
        self.spectrum = self.spectrum*.55 + .45*row
        pixels = np.clip(32+10*np.log10(self.spectrum+1e-8)*8,0,255).astype('u1')
        pixels.reshape(-1,40)[~self.enabled] = 0
        bars = np.clip(1+np.rint(self.levels/3),0,11).astype('u1')
        # Wire format: N meter bytes, N audio flags, 40*N waterfall bytes,
        # then 800 little-endian PCM samples for each flagged channel, in order.
        # An optional N-byte trailer carries instantaneous half-dB readings. The
        # display bars decay slowly and saturate, so can't rank new signals.
        pcm = b''
        if active.size:
            pcm = self.demodulate(np.concatenate((self.previous,samples)),active).tobytes()
        if active.size or self.afc:
            pcm += np.clip(np.rint(db*2),0,255).astype('u1').tobytes()
        if self.afc:
            pcm += self.afc.trailer()
            indices = np.flatnonzero(self.enabled)
            self.afc.measure(indices,self.error[indices],db[indices])
        self.previous[:] = samples[-len(self.previous):]
        return bars.tobytes()+present.astype('u1').tobytes()+pixels.tobytes()+pcm


class Broadcast:
    """Mono broadcast FM, or a silent DAB Mode I signal indicator."""
    def __init__(self, plan):
        self.afc = fine_tuner(plan)
        self.n = len(plan)
        self.indices = np.array([i for i,ch in enumerate(plan) if ch])
        freqs = np.array([ch[0] for ch in plan if ch])
        self.dab = any(ch and ch[1]=='DAB' for ch in plan)
        self.power_only = any(ch and ch[1]=='RF' for ch in plan)
        self.rds = ProgrammeService() if len(freqs)==1 and not (self.dab or self.power_only) else None
        self.center = int((max(freqs)+min(freqs))//2)
        self.offsets = freqs-self.center
        self.window = np.hanning(BLOCK).astype(np.float32)
        self.previous = np.zeros(FFT-BLOCK,dtype=np.complex64)
        self.db = np.zeros(len(freqs))
        # 200 kHz across a broadcast FM waterfall column. Exclude tuner DC.
        bins = np.rint(self.offsets*BLOCK/RATE).astype(int)
        self.columns = bins[:,None]+np.arange(-3200,3200)
        base = np.rint(self.offsets/25).astype(int)
        samples = np.fft.fftfreq(10000)*250000
        self.bins = base[:,None] + np.rint(samples/25).astype(int)
        self.passband = (.5+.5*np.cos(np.pi*np.clip((abs(samples)-80000)/18000,0,1)))
        f = np.fft.rfftfreq(1000,1/AUDIO)
        self.audio = ((1-np.exp(-(f/35)**4)) / np.sqrt(1+(2*np.pi*f*50e-6)**2)
                      * (.5+.5*np.cos(np.pi*np.clip((f-10000)/2000,0,1))))

    def fm(self, signal, active):
        # Extract complex baseband at 250 kS/s before the discriminator.
        bins = self.bins[active]
        if self.afc:
            bins = bins + self.afc.hz[self.indices[active],None]//25
        iq = np.fft.ifft(np.fft.fft(signal)[bins]*self.passband,axis=1)
        phase = np.angle(iq*np.roll(iq.conj(),1,axis=1))
        if self.afc:
            self.error[active] = phase[:,1001:9000].mean(axis=1)*(250000/(2*np.pi))
        if self.rds:
            self.rds.feed(phase[0,1000:9000])
        spectrum = np.fft.rfft(phase,axis=1)[:,:501]
        pcm = np.fft.irfft(spectrum*self.audio,n=1000,axis=1)[:,100:-100]/10
        return (np.tanh(pcm*.85)*32000).astype('<i2').tobytes()

    @staticmethod
    def dab_strength(x):
        # A DAB Mode I symbol repeats its last 246 us as a guard interval.
        # Fold the 1 ms delayed correlation over symbols, removing steady tones.
        a,b = x[1000:],x[:-1000]
        blocks = len(a)//1246
        corr = (a*b.conj())[:blocks*1246].reshape(blocks,1246).mean(axis=0)
        corr -= np.mean(corr)
        sums = np.cumsum(np.concatenate(([0],corr,corr[:199])))
        peak = np.max(np.abs(sums[200:]-sums[:-200]))/200
        return float(np.clip(20*np.log10(max(1,peak/(np.mean(abs(x)**2)+1e-12)/.04)),0,30))

    def frame(self, samples, monitor=False):
        x = samples-samples.mean()
        power = abs(np.fft.fft(x*self.window))**2
        power[0] = power[1]
        self.waterfall_power = power
        flags = np.zeros(self.n,dtype='u1')
        levels = np.zeros(self.n)
        pixels = np.zeros((self.n,40),dtype='u1')
        pcm = b''
        if self.power_only:
            # 40 power bins spanning 500 kHz. Never produce PCM or decode data.
            row = np.fft.fftshift(power)[8000:24000].reshape(40,-1).mean(axis=1)
            floor = max(np.percentile(row,20),1e-9)
            profile = 10*np.log10(row/floor+1e-10)
            db = np.array([profile.max()])
            pixels[self.indices] = np.clip(30+profile*7,0,255)
        elif self.dab:
            db = np.array([self.dab_strength(x)])
            row = np.fft.fftshift(power).reshape(1,40,-1).mean(axis=2)
            shape = 10*np.log10(row/np.maximum(np.median(row),1e-9)+1e-10)
            pixels[self.indices] = np.clip(30+(shape+db[:,None])*7,0,255)
        else:
            columns = self.columns
            if self.afc:
                self.error = np.full(len(self.indices),np.nan)
                columns = columns + np.rint(self.afc.hz[self.indices,None]*BLOCK/RATE).astype(int)
            band = power[columns]
            # Estimate floor in compact slices outside the centre of a station.
            floor = max(1e-9,np.percentile(power.reshape(-1,200).mean(axis=1),12))
            ratio = band[:,1200:5200].mean(axis=1)/floor
            db = 10*np.log10(np.maximum(ratio,1e-6))
            active = np.flatnonzero((db>3) | monitor)
            if active.size:
                flags[self.indices[active]] = 1
                pcm = self.fm(np.concatenate((self.previous,x)),active)
            self.previous[:] = x[-len(self.previous):]
            row = band.reshape(len(band),40,-1).mean(axis=2)
            pixels[self.indices] = np.clip(30+70*np.log10(row/floor+1e-10),0,255)
        self.db = np.maximum(db,self.db*.55+db*.45)
        levels[self.indices] = self.db
        bars = np.clip(np.rint(levels/3),0,11).astype('u1')
        # Optional suffix follows levels so the PCM offsets remain unchanged.
        tag=b'RDS:'+self.rds.name.encode('utf-8') if self.rds and self.rds.name else b''
        if self.afc:
            tag = self.afc.trailer()
            self.afc.measure(self.indices,self.error,db)
        return (bars.tobytes()+flags.tobytes()+pixels.tobytes()+pcm+
                np.clip(np.rint(levels*2),0,255).astype('u1').tobytes()+tag)


def decoder(plan):
    if any(ch and ch[1]=='DAB' and len(ch)==3 for ch in plan):
        return dab.Programme(plan, Broadcast(plan))
    return Broadcast(plan) if any(ch and ch[1] in ('WFM','DAB','RF') for ch in plan) else Receiver(plan)


class RFHeadroom:
    """Keep enough headroom for broadcast FM, narrow FM and AM without gain pumping."""
    def __init__(self, plan, gains, manual=None):
        self.gains = sorted(set(gains))
        self.manual = manual
        self.profile_key = None
        self.overloaded = False
        self.digital = any(ch and ch[1]=='DAB' and len(ch)==3 for ch in plan)
        self.wide = any(ch and ch[1]=='WFM' for ch in plan)
        # Nearby handhelds can clip the input and produce evenly spaced
        # images. Use AM's sustained overload and gradual recovery for NFM.
        self.protect = self.wide or any(ch and ch[1] in ('AM','NFM') for ch in plan)
        self.setting = self.nearest(manual) if manual is not None and self.gains else 'auto'
        # Tuner AGC can change gain within an OFDM frame. Pick a stable step
        # before starting the decoder, leaving the null symbols intact.
        self.calibrating = self.digital and manual is None and bool(self.gains)
        if self.calibrating:
            self.setting = self.nearest(30)
        self.hot = self.quiet = 0
        self.ceiling = 39 if self.wide else 36

    def nearest(self, target):
        return min(self.gains, key=lambda g: abs(g-target))

    def calibrate_dab(self, raw):
        if not self.calibrating:
            return False
        self.calibrating = False
        rms = float(raw.std())
        if 12 <= rms <= 38:
            return False
        delta = np.clip(20*np.log10(25/max(rms,1)), -12, 18)
        gain = self.nearest(self.setting + delta)
        if gain == self.setting:
            return False
        self.setting = gain
        return True

    def adjust(self, raw, samples):
        if not self.gains or not self.protect or self.manual is not None:
            return False
        clipped = np.count_nonzero((raw == 0) | (raw == 255)) / raw.size
        power = np.mean(samples.real**2 + samples.imag**2)
        self.overloaded = clipped > .002 or power > 84**2
        self.hot = self.hot+1 if self.overloaded else 0
        low = 5 if self.wide else 7
        self.quiet = self.quiet+1 if power < low**2 and clipped < .0001 else 0
        # Short FM overloads can recur several blocks apart. Do not wait for
        # two consecutive hot frames if the ADC has already hit its limits.
        if self.hot >= 2 or (self.wide and clipped > .002):
            if self.setting == 'auto':
                target = 30 if self.wide else 8
            else:
                target = self.setting - (5 if self.wide else 8)
                if self.wide:
                    # Avoid repeatedly testing a gain that just clipped.
                    self.ceiling = min(self.ceiling, self.nearest(target))
        elif self.setting != 'auto' and self.quiet >= 96:
            target = min(self.ceiling, self.setting+(5 if self.wide else 8))
        else:
            return False
        self.hot = self.quiet = 0
        gain = self.nearest(target)
        if gain == self.setting:
            return False
        self.setting = gain
        return True


def device_count():
    """Enumerate on demand without opening a device that might be playing."""
    try:
        from rtlsdr.librtlsdr import librtlsdr
        return librtlsdr.rtlsdr_get_device_count()
    except (ImportError,OSError):
        return 0


def waterfall_row(receiver):
    """Full tuner window, using the spectrum already calculated for this block."""
    if isinstance(receiver,dab.Programme):
        power = np.abs(receiver.waterfall_fft)**2
        span, width = dab.RATE, 1024
    else:
        power = receiver.waterfall_power
        span, width = RATE, 1000
    # Suppress the tuner DC spike only in the display. Leave the demodulator
    # and its power estimates untouched. Rotate after reducing to display bins.
    row = power.reshape(width,-1).mean(axis=1)
    row[0] = (row[1]+row[-1])*.5
    floor = max(float(np.partition(row,width//5)[width//5]),1e-12)
    pixels = np.clip(30+75*np.log10(row/floor+1e-10),0,255).astype('u1')
    return struct.pack('<4sII',b'WF1:',receiver.center,span)+np.roll(pixels,width//2).tobytes()


def capture(publish, monitoring, current_plan, *, gain_request=lambda: None, report_gain=None,
            device_index=0, wide_requested=None, gain_history=None, rf_observer=None):
    """Keep multiple USB reads in flight while the previous block is decoded."""
    from rtlsdr import RtlSdr
    from rtlsdr.librtlsdr import librtlsdr
    if not librtlsdr.rtlsdr_get_device_count():
        raise FileNotFoundError('No RTL-SDR')
    sdr = RtlSdr(device_index=device_index)
    receiver = None
    try:
        done = False
        failure = None
        plan = current_plan()
        if not plan:
            return
        receiver = decoder(plan)
        sdr.sample_rate = dab.RATE if isinstance(receiver,dab.Programme) else RATE
        history = gain_history() if gain_history else None

        def automatic_control(target, manual):
            control = RFHeadroom(target, sdr.valid_gains_db, manual)
            if history:
                history.restore(control, target)
            return control

        headroom = automatic_control(plan, gain_request())
        sdr.gain = headroom.setting
        if report_gain:
            report_gain(headroom)
        sdr.center_freq = receiver.center
        settling = 16
        pending = None

        def retune(target, gain):
            # WinUSB can invalidate the handle when cancelling a transfer.
            # Keep the stream running and change the tuner from another
            # thread, never from inside the USB completion callback.
            updated = decoder(target)
            if isinstance(receiver,dab.Programme):
                receiver.close()
            wide = isinstance(updated,dab.Programme)
            changed_rate = wide != isinstance(receiver,dab.Programme)
            if changed_rate:
                sdr.sample_rate = dab.RATE if wide else RATE
            if changed_rate or updated.center != receiver.center:
                sdr.center_freq = updated.center
            control = automatic_control(target, gain)
            if control.setting != headroom.setting:
                sdr.gain = control.setting
            return target, updated, control, 16 if changed_rate or wide else 4 if target!=plan else 2

        def reacquire():
            receiver.close()
            updated = decoder(plan)
            updated.retry = True
            return plan, updated, headroom, 0

        def change_gain():
            # Like a frequency change, this USB operation must run outside
            # the async completion callback. Drop unsettled blocks and old IQ.
            sdr.gain = headroom.setting
            if headroom.digital:
                return plan, receiver, headroom, 16
            return plan, decoder(plan), headroom, 2

        def on_read(buffer, _):
            nonlocal settling, failure, done, plan, receiver, pending, headroom
            # A ctypes callback can't propagate exceptions to Python's caller.
            try:
                target = current_plan()
                if pending:
                    if not pending.done():
                        return
                    plan,receiver,headroom,settling = pending.result()
                    pending = None
                    if report_gain:
                        report_gain(headroom)
                if not target:
                    done = True
                    sdr.cancel_read_async()
                    return
                gain = gain_request()
                if target!=plan or headroom.manual!=gain:
                    pending=worker.submit(retune,target,gain)
                    return
                if settling:
                    settling -= 1
                    return
                raw = np.frombuffer(buffer, dtype=np.uint8)
                if raw.size != BLOCK*2 or raw.min() == raw.max():
                    raise OSError('Incomplete data from receiver')
                if isinstance(receiver,dab.Programme):
                    if headroom.calibrate_dab(raw):
                        pending=worker.submit(change_gain)
                        return
                    if receiver.retry_needed():
                        pending=worker.submit(reacquire)
                        return
                    packet = receiver.feed(raw)
                    if packet is None:
                        return
                    if history:
                        history.observe(headroom, writer.submit, decoded=bool(receiver.stations))
                else:
                    samples = (raw.astype(np.float32)-127.5).view(np.complex64)
                    changed = headroom.adjust(raw, samples)
                    if history:
                        history.observe(headroom, writer.submit, changed=changed)
                    if changed:
                        pending=worker.submit(change_gain)
                        return
                    packet = receiver.frame(samples,monitor=monitoring())
                if rf_observer is not None:
                    rf_observer(receiver,packet)
                message = (plan,packet)
                if wide_requested and wide_requested():
                    keep = publish(message, spectrum=waterfall_row(receiver))
                else:
                    keep = publish(message)
                if keep:
                    return
                done = True
            except Exception as error:
                failure = error
            sdr.cancel_read_async()

        # Slow storage must never stall the USB callback or a gain correction.
        with ThreadPoolExecutor(max_workers=1) as worker, ThreadPoolExecutor(max_workers=1) as writer:
            try:
                sdr.read_bytes_async(on_read, BLOCK*2)
            except OSError:
                # Some WinUSB versions report NOT_FOUND on normal shutdown.
                if not done and failure is None:
                    raise
        if failure is not None:
            raise failure
    finally:
        if isinstance(receiver,dab.Programme):
            receiver.close()
        sdr.close()

"""Offline checks. No transmitter, recordings or USB device required."""
import unittest
import queue
import struct
import dab
from receiver import waterfall_row
import numpy as np
from receiver import AUDIO, BLOCK, CENTER, CHANNELS, RATE, Receiver, RFHeadroom, DEFAULT_PLAN, decoder
from scanner import Radio, parse_plan, parse_gain
from unittest.mock import Mock
import threading
import json


def signal(block, frequencies):
    """Known NFM carriers plus thermal noise, generated entirely in memory."""
    t = (np.arange(BLOCK)+block*BLOCK)/RATE
    rng = np.random.default_rng(block)
    x = rng.normal(size=BLOCK) + 1j*rng.normal(size=BLOCK)
    for channel, tone in frequencies.items():
        offset = CHANNELS[channel-1]-CENTER
        phase = 2*np.pi*offset*t + 1500/tone*np.sin(2*np.pi*tone*t)
        x += 2*np.exp(1j*phase)
    return x.astype(np.complex64)


class TestWaterfall(unittest.TestCase):
    def row(self,rx,span,width):
        packet = waterfall_row(rx)
        self.assertEqual(struct.unpack('<4sII',packet[:12]),(b'WF1:',rx.center,span))
        self.assertEqual(len(packet),12+width)
        return np.frombuffer(packet[12:],np.uint8)

    def test_full_span_and_unmodified_audio(self):
        for plan in (DEFAULT_PLAN, ((99_000_000,'WFM'),)+(None,)*15, ((99_000_000,'RF'),)+(None,)*15):
            rx, baseline = decoder(plan), decoder(plan)
            t = np.arange(BLOCK)/RATE
            x = (np.exp(-2j*np.pi*200000*t)+np.exp(2j*np.pi*300000*t)).astype(np.complex64)
            self.assertEqual(rx.frame(x),baseline.frame(x))
            before = rx.waterfall_power.copy()
            row = self.row(rx,RATE,1000)
            self.assertGreater(row[300],200)
            self.assertGreater(row[800],200)
            self.assertLess(row[250],100)
            np.testing.assert_array_equal(rx.waterfall_power,before)
            self.assertEqual(rx.frame(x),baseline.frame(x))

    def test_dab_includes_outer_carriers(self):
        rx = decoder(((225648000,'DAB',49697),)+(None,)*15)
        rx.failed = True
        rx.rotation = 1
        x = 100*np.exp(2j*np.pi*700000*np.arange(dab.BLOCK)/dab.RATE)
        raw = (x.view(np.float64)+127.5).astype('u1')
        self.assertIsNotNone(rx.feed(raw))
        row = self.row(rx,dab.RATE,1024)
        self.assertGreater(row[862],200)
        self.assertLess(row[860],100)


class TestScrolling(unittest.TestCase):
    def setUp(self):
        # No capture thread: exercise the server command queue between USB frames.
        self.radio = Radio.__new__(Radio)
        self.radio.lock = threading.Condition()
        self.radio.tv_active = self.radio.capturing = False
        self.tab = object()
        self.radio.tabs = {self.tab: DEFAULT_PLAN}
        self.radio.monitors = set()
        self.radio.gain_requests = {}

    def read(self, *commands):
        socket = Mock()
        socket.recv.side_effect = [*commands, TimeoutError()]
        return self.radio.read_controls(socket, self.tab)

    def test_wide_rows_only_for_subscribed_tabs(self):
        self.radio.wide_tabs = set()
        self.tab, other = queue.Queue(), queue.Queue()
        self.radio.tabs = {self.tab: DEFAULT_PLAN, other: DEFAULT_PLAN}
        message = (DEFAULT_PLAN,b'old')
        self.assertEqual(self.read('waterfall:wide'),(None,False))
        self.radio.broadcast(message,spectrum=b'wide')
        self.assertEqual(self.tab.get_nowait(),message+(b'wide',))
        self.assertEqual(other.get_nowait(),message)
        self.read('waterfall:off')
        self.radio.broadcast(message,spectrum=b'late')
        self.assertEqual(self.tab.get_nowait(),message)
        self.assertFalse(self.radio.wide_tabs)

    def test_scroll_uses_final_station_with_gain_and_squelch(self):
        plans = [json.dumps([[225648000,'DAB',sid]]+[None]*15)
                 for sid in range(49697,49739)]
        request, gain_changed = self.read('monitor', 'gain:29.7',
            *('tune:'+plan for plan in plans), 'squelch', 'gain:0')
        self.assertEqual(request,parse_plan(plans[-1]))
        self.assertEqual(self.radio.current_plan(),request)
        self.assertTrue(gain_changed)
        self.assertEqual(self.radio.current_gain(),0)
        self.assertNotIn(self.tab,self.radio.monitors)
        self.assertEqual(self.read('monitor','gain:auto'),(None,True))
        self.assertIsNone(self.radio.current_gain())
        self.assertIn(self.tab,self.radio.monitors)
        self.assertEqual(self.radio.current_plan(),request)

    def test_invalid_tune_cannot_bypass_validation_in_burst(self):
        with self.assertRaisesRegex(ValueError,'Invalid preset'):
            self.read('tune:[]','tune:'+json.dumps(DEFAULT_PLAN))
        self.assertEqual(self.radio.current_plan(),DEFAULT_PLAN)


class TestRFHeadroom(unittest.TestCase):
    plan = [(135_375_000, "AM")] + [None]*39
    gains = [0, 7.7, 14.4, 22.9, 29.7, 36.4]

    def feed(self, control, amplitude, blocks):
        raw = np.full(2*BLOCK, 128, dtype=np.uint8)
        raw[::2] = 128+amplitude
        samples = (raw.astype(np.float32)-127.5).view(np.complex64)
        return sum(control.adjust(raw, samples) for _ in range(blocks))

    def test_am_gain_stable_during_speech(self):
        control = RFHeadroom(self.plan, self.gains)
        self.assertEqual(self.feed(control, 127, 1), 0)
        self.assertEqual(self.feed(control, 20, 4), 0)
        self.assertEqual(control.setting, 'auto')
        self.assertEqual(self.feed(control, 127, 2), 1)
        self.assertEqual(control.setting, 7.7)
        for level in [42, 70, 12, 62, 35, 1, 60]:
            self.assertEqual(self.feed(control, level, 20), 0)
        self.assertEqual(self.feed(control, 2, 96), 1)
        self.assertEqual(control.setting, 14.4)

    def test_overload_at_low_gain_and_tuner_limits(self):
        control = RFHeadroom(self.plan, self.gains)
        self.assertEqual(self.feed(control, 100, 12), 2)
        self.assertEqual(control.setting, 0)
        self.assertEqual(self.feed(control, 3, 96*6), 5)
        self.assertEqual(control.setting, 36.4)

    def test_weak_am_and_other_modes_keep_auto(self):
        for plan,level,gains in [(self.plan,3,self.gains),(self.plan,127,[]),
                                  (DEFAULT_PLAN,35,self.gains),(DEFAULT_PLAN,127,[]),
                                  ([(433_000_000,'RF')],127,self.gains),([(95_000_000,'WFM')],4,self.gains)]:
            control = RFHeadroom(plan, gains)
            self.assertEqual(self.feed(control, level, 120), 0)
            self.assertEqual(control.setting, 'auto')


    def test_pmr_sustained_overload_and_recovery(self):
        control = RFHeadroom(DEFAULT_PLAN, self.gains)
        self.assertEqual(self.feed(control,127,1),0)
        self.assertEqual(self.feed(control,22,6),0)
        self.assertEqual(control.setting,'auto')
        self.assertEqual(self.feed(control,127,2),1)
        self.assertEqual(control.setting,7.7)
        self.assertEqual(self.feed(control,127,2),1)
        self.assertEqual(control.setting,0)
        self.assertEqual(self.feed(control,127,5),0)
        self.assertEqual(self.feed(control,3,95),0)
        self.assertEqual(self.feed(control,3,1),1)
        self.assertEqual(control.setting,7.7)

    def test_pmr_single_carrier_clipping_images(self):
        # Model one channel 1 carrier hitting the ADC, then the same carrier
        # after attenuation. No changes to the waterfall pixels or scanner gates.
        control = RFHeadroom(DEFAULT_PLAN, self.gains)
        t = np.arange(BLOCK)/RATE
        carrier = np.exp(2j*np.pi*(CHANNELS[0]-CENTER)*t).astype(np.complex64)
        noise = np.random.default_rng(17).normal(0,2,BLOCK*2)
        def sample(amplitude):
            raw = np.clip(128+noise+(amplitude*carrier).view(np.float32),0,255).astype('u1')
            signal = (raw.astype(np.float32)-127.5).view(np.complex64)
            changed = control.adjust(raw,signal)
            rx = decoder(DEFAULT_PLAN)
            rx.frame(signal)
            row = np.frombuffer(waterfall_row(rx)[12:],np.uint8)
            self.assertGreater(row[281],200)
            return changed, np.count_nonzero(np.delete(row,np.s_[275:288])>160)
        self.assertFalse(sample(240)[0])
        changed,images = sample(240)
        self.assertTrue(changed)
        self.assertGreater(images,2)
        self.assertEqual(sample(40),(False,0))

    def test_broadcast_bursts_and_recovery(self):
        control = RFHeadroom([(88_800_000, "WFM")], self.gains)
        self.assertEqual(self.feed(control, 127, 1), 1)
        self.assertEqual(control.setting, 29.7)
        self.assertEqual(self.feed(control, 8, 120), 0)
        self.assertEqual(self.feed(control, 127, 1), 1)
        self.assertLess(control.setting,29.7)
        self.assertEqual(self.feed(control, 3, 110),0)

    def test_manual_override_and_auto(self):
        for mode in ("AM","NFM","WFM"):
            control = RFHeadroom([(88_800_000, mode)], self.gains, parse_gain('14.5'))
            self.assertEqual(control.setting,14.4)
            self.assertEqual(self.feed(control,127,6),0)
            self.assertEqual(self.feed(control,2,120),0)
            self.assertEqual(control.setting,14.4)
        self.assertIsNone(parse_gain('auto'))
        self.assertEqual(parse_gain('0'),0)
        for bad in ('nan','inf','-500','1000','manual'):
            with self.assertRaises(ValueError):
                parse_gain(bad)


class TestFineTuner(unittest.TestCase):
    def test_offset_carriers(self):
        for mode, hz, error in [('AM',135375000,925),('NFM',446006250,-1475),
                                ('WFM',98500000,7400)]:
            with self.subTest(mode=mode):
                plan = [None]*40
                plan[16] = [hz,mode,True]
                rx = decoder(parse_plan(json.dumps(plan)))
                for k in range(12):
                    t = (np.arange(BLOCK)+BLOCK*k)/RATE
                    phase = 2*np.pi*(hz-rx.center+error)*t
                    tone = np.sin(2*np.pi*1000*t)
                    if mode=='AM':
                        x = (1+.45*tone)*np.exp(1j*phase)
                    else:
                        x = np.exp(1j*(phase+(35 if mode=='WFM' else 1.5)*tone))
                    frame = rx.frame(x)
                self.assertEqual(frame[56],1)
                self.assertEqual(frame[3320:3324],b'AFC:')
                shifts = np.frombuffer(frame[3324:],'<i2')
                self.assertEqual(len(shifts),40)
                self.assertEqual(np.count_nonzero(shifts),1)
                self.assertAlmostEqual(shifts[16],error,delta=50)
                self.assertGreater(np.std(np.frombuffer(frame[1680:3280],'<i2')),1000)
                self.assertEqual(plan[16][0],hz)
                for k in range(8):
                    frame = rx.frame(np.zeros(BLOCK,dtype='F'))
                self.assertEqual(rx.afc.hz[16],0)

    def test_reject_adjacent_and_noise(self):
        rx = Receiver([(135375000,'AM',True)]+[None]*15)
        rng = np.random.default_rng(98)
        for k in range(16):
            x = rng.standard_normal(BLOCK)+1j*rng.standard_normal(BLOCK)
            if k>7:
                t = (np.arange(BLOCK)+BLOCK*k)/RATE
                x += 5*np.exp(2j*np.pi*(135375000-rx.center+3900)*t)
            rx.frame(x,monitor=True)
            self.assertFalse(rx.afc.hz.any())

    def test_independent_corrections(self):
        rx = Receiver([(135375000,'AM',True),(135400000,'NFM',True)]+[None]*14)
        for k in range(12):
            t = (np.arange(BLOCK)+BLOCK*k)/RATE
            x = np.exp(2j*np.pi*(135375000-rx.center+1250)*t)
            x += np.exp(2j*np.pi*(135400000-rx.center-875)*t)
            rx.frame(x)
        self.assertEqual(list(rx.afc.hz[:2]),[1250,-875])

    def test_reject_invalid_flag(self):
        for bad in [[135375000,'AM',1],[135375000,'NFM',False],[225648000,'DAB',True]]:
            with self.assertRaises(ValueError):
                parse_plan(json.dumps([bad]+[None]*15))


class TestPMR(unittest.TestCase):
    def test_quiet_and_open(self):
        receiver = Receiver()
        for i in range(25):
            self.assertEqual(len(receiver.frame(signal(i, {}))), 672)
        for channel in range(1,17):
            frame = receiver.frame(signal(channel, {channel:1000}))
            self.assertEqual(list(frame[16:32]),[int(i==channel) for i in range(1,17)])
            self.assertEqual(len(frame),2288)
            self.assertEqual(np.argmax(list(frame[-16:]))+1,channel)
            peak = np.argmax(np.frombuffer(frame[32:672],dtype='u1'))
            self.assertEqual(peak//40,channel-1)
        self.assertEqual(len(receiver.frame(signal(42, {}))),672)

    def test_parallel_audio(self):
        receiver = Receiver()
        carriers = {1:500, 5:1000, 6:1500, 16:2000}
        pcm = []
        for i in range(25):
            frame = receiver.frame(signal(i,carriers))
            pcm.append(np.frombuffer(frame[672:-16],'<i2').reshape(4,-1))
        for samples, expected in zip(np.concatenate(pcm[1:],axis=1), carriers.values()):
            spectrum = abs(np.fft.rfft(samples))
            peak = np.argmax(spectrum)
            self.assertAlmostEqual(peak*AUDIO/len(samples),expected)
            self.assertGreater(spectrum[peak]**2/np.sum(spectrum**2),.90)
            self.assertGreater(np.std(samples),2000)

    def test_strength_does_not_follow_slow_meter(self):
        receiver = Receiver()
        strong = signal(0, {2:1000})
        weak = signal(1, {5:500})
        receiver.frame(weak*20)
        frame = receiver.frame(strong + weak*.24)
        self.assertEqual([i+1 for i,v in enumerate(frame[16:32]) if v],[2,5])
        self.assertGreater(frame[-16+1],frame[-16+4]+12)

    def test_open_squelch_passes_real_noise_without_activating_scan(self):
        receiver = Receiver()
        frame = receiver.frame(signal(0, {}), monitor=True)
        self.assertEqual(sum(frame[16:32]),16)
        noise = np.frombuffer(frame[672:-16],'<i2').reshape(16,800)
        self.assertTrue((np.std(noise,axis=1)>1000).all())
        self.assertFalse(receiver.open.any())
        self.assertLess(max(frame[-16:]),12)
        self.assertEqual(len(receiver.frame(signal(1, {}))),672)

    def test_strong_carrier_third_order_images_miss_the_bank(self):
        images = CENTER + ((-3*(CHANNELS-CENTER)+RATE//2)%RATE-RATE//2)
        self.assertFalse(((images>=446_000_000) & (images<=446_200_000)).any())


class TestCustomGroup(unittest.TestCase):
    def test_only_preset_19(self):
        slots = [None]*40
        slots[18] = [27_780_000, 'NFM']
        receiver = Receiver(parse_plan(json.dumps(slots)))
        t = np.arange(BLOCK)/RATE
        carrier = np.exp(2j*np.pi*(slots[18][0]-receiver.center)*t)
        frame = receiver.frame(carrier+.1*signal(0,{}))
        self.assertEqual(len(frame),1680+1600+40)
        self.assertEqual(np.flatnonzero(list(frame[40:80])).tolist(),[18])
        pixels = np.frombuffer(frame[80:1680],dtype='u1').reshape(40,40)
        self.assertEqual(np.flatnonzero(pixels.max(axis=1)).tolist(),[18])
        self.assertEqual(np.argmax(list(frame[-40:])),18)

    def test_full_group(self):
        slots = [[27_600_000+i*10_000,'NFM'] for i in range(40)]
        receiver = Receiver(parse_plan(json.dumps(slots)))
        frame = receiver.frame(signal(0,{}),monitor=True)
        self.assertEqual(frame[40:80],bytes([1])*40)
        self.assertEqual(len(frame),1680+1600*40+40)
        with self.assertRaises(ValueError):
            parse_plan(json.dumps(slots+[None]))

    def test_two_nonconsecutive_keys_and_mixed_modes(self):
        slots = [None]*16
        slots[1] = [145_875_000, 'AM']
        slots[15] = [145_525_000, 'NFM']
        receiver = Receiver(parse_plan(json.dumps(slots)))
        blocks = []
        for k in range(9):
            t = (np.arange(BLOCK)+BLOCK*k)/RATE
            am = (1+.65*np.cos(2*np.pi*750*t))*np.exp(2j*np.pi*(slots[1][0]-receiver.center)*t)
            fm = np.exp(2j*np.pi*(slots[15][0]-receiver.center)*t+1j*np.sin(2*np.pi*1250*t))
            frame = receiver.frame(am+fm+.1*signal(k,{}),monitor=True)
            self.assertEqual(np.flatnonzero(list(frame[16:32])).tolist(),[1,15])
            pixels = np.frombuffer(frame[32:672],dtype='u1').reshape(16,40)
            self.assertEqual(np.flatnonzero(pixels.max(axis=1)).tolist(),[1,15])
            blocks.append(np.frombuffer(frame[672:-16],'<i2').reshape(2,-1))
        for samples,tone in zip(np.concatenate(blocks[1:],axis=1),[750,1250]):
            peak = abs(np.fft.rfft(samples)).argmax()*AUDIO/len(samples)
            self.assertAlmostEqual(peak,tone)

    def test_window_validation(self):
        for bad in [[10,'AM'],[120_000_000,'WFM'],[121_000_000,'AM'],[120_000_000,'AM']]:
            with self.assertRaises(ValueError):
                parse_plan(json.dumps([[120_000_000,'NFM'],bad]+[None]*14))


if __name__ == '__main__':
    unittest.main()

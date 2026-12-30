"""Transport tables, exclusive USB ownership and TV channel storage without a tuner."""
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

from freeview import (Directory, Guide, FREQUENCIES, TransportFilter, load_channels,
                      save_favourite, load_favourites, session, refresh_guide,
                      clean_reception, sample_reception, enable_tv_agc,
                      reduce_front_end_gain, tv_receiver)
from scanner import Radio, DEFAULT_PLAN


def table(kind, ident, payload, section=0):
    size = 9+len(payload)
    data = bytearray([kind,0xb0|(size>>8),size&255,ident>>8,ident&255,0xc1,section,0])+payload
    crc = 0xffffffff
    for x in data:
        for i in range(7,-1,-1):
            bit = (crc>>31) ^ ((x>>i)&1)
            crc = (crc<<1)&0xffffffff
            if bit:
                crc ^= 0x04c11db7
    return data+crc.to_bytes(4,'big')


def packet(pid,section):
    return (bytes([71,64,pid,16,0])+section).ljust(188,b'\xff')


class TestGuide(unittest.TestCase):
    def event(self, title, minute=0, kind=0x4e, sid=4167, section=0):
        # 2000-01-01, a 30 minute event in the first hour of the UTC day
        desc = bytes([0x4d,len(title)+5])+b'eng'+bytes([len(title)])+title+b'\x00'
        info = bytes([0,1,0,2,1,kind])
        event = bytes([0,5,0xc9,0x58,0,minute,0,0,0x30,0,0x80,len(desc)])
        return table(kind,sid,info+event+desc,section)

    def test_parallel_guide_writers_keep_both_multiplexes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'guide.json'
            lineup = [dict(sid=4167),dict(sid=5000)]
            a,b = Guide(lineup,path),Guide(lineup,path)
            a.feed(packet(18,self.event(b'One',sid=4167)))
            b.feed(packet(18,self.event(b'Two',sid=5000)))
            a.save(946684801)
            b.save(946684801)
            self.assertEqual(set(Guide(lineup,path).schedule(946684801)),{4167,5000})

    def test_actual_other_and_rollover(self):
        guide = Guide([dict(sid=4167),dict(sid=5000)])
        data = b''.join(packet(18,event) for event in (
            self.event(b'Current'), self.event(b'Following',0x30,section=1),
            self.event(b'Other',kind=0x4f,sid=5000),
            self.event(b'Ignored',sid=3000), self.event(b'Schedule',kind=0x50)))
        for i in range(0,len(data),137):
            guide.feed(data[i:i+137])
        now = guide.snapshot(946684801)
        self.assertEqual(set(now),{4167,5000})
        self.assertEqual(now[4167],[[946684800,946686600,'Current'],
                                   [946686600,946688400,'Following']])
        self.assertEqual(now[5000][0][2],'Other')
        self.assertEqual(guide.snapshot(946686600)[4167],[now[4167][1],None])
        self.assertFalse(guide.snapshot(946688400))

    def test_full_schedule_kept_beyond_now_next(self):
        now = 946684801
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'guide.json'
            guide = Guide([dict(sid=4167)],path)
            guide.cached[4167] = [[now-1,now+1799,'Old'],[now+3599,now+5399,'Later']]
            block = packet(18,self.event(b'Current'))+packet(18,self.event(b'Next',0x30,section=1))
            with patch('freeview.time.time',return_value=now):
                guide.update(block,Mock())
            restored = Guide([dict(sid=4167)],path)
            self.assertEqual([e[2] for e in restored.snapshot(now)[4167]],['Current','Next'])
            self.assertEqual([e[2] for e in restored.schedule(now)[4167]],['Current','Next','Later'])

    def test_idle_refresh_one_tune_per_multiplex_and_save(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            channels = [dict(sid=sid,hz=hz,name='Test') for sid,hz in
                        [(4167,554000000),(4168,554000000),(5000,602000000)]]
            (data/'freeview.json').write_text(json.dumps(channels))
            native = MagicMock()
            device = native.Device.open.return_value.__enter__.return_value
            device.read.side_effect = [packet(18,self.event(b'One')),
                                       packet(18,self.event(b'Two',sid=5000))]
            with patch.dict(sys.modules,{'sdrnative':native}), patch('freeview.tune',return_value=True) as tune, \
                    patch('freeview.time.monotonic',side_effect=[0,1,16,17,18,33]), \
                    patch('freeview.time.time',return_value=946684801):
                self.assertTrue(refresh_guide(data,lambda:False,seconds=15))
            self.assertEqual([call.args[1] for call in tune.call_args_list],[554000000,602000000])
            cache = Guide(channels,data/'freeview-guide.json').schedule(946684801)
            self.assertEqual([cache[k][0][2] for k in (4167,5000)],['One','Two'])

    def test_idle_guide_yields_to_viewers_and_retries(self):
        radio = Radio.__new__(Radio)
        radio.index = 2
        radio.lock = threading.Condition()
        radio.tabs = {}
        radio.tv_active = radio.capturing = False
        stop = threading.Event()
        started = threading.Event()
        def collect(data,interrupted,device_index):
            self.assertEqual(device_index,2)
            started.set()
            with radio.lock:
                radio.lock.wait_for(interrupted,timeout=1)
            return False
        with patch('scanner.freeview.refresh_guide',side_effect=collect) as collect_mock:
            worker = threading.Thread(target=radio.refresh_guide,args=(None,stop))
            worker.start()
            self.assertTrue(started.wait(1))
            with radio.exclusive('iptv'):
                self.assertFalse(radio.capturing)
                self.assertFalse(radio.refresh_guide(None,stop))
            worker.join(1)
            radio.tabs[object()] = None
            self.assertFalse(radio.refresh_guide(None,stop))
            collect_mock.assert_called_once()
        stopping = Mock()
        stopping.wait.side_effect = [False,False,False,True]
        with patch.object(radio,'refresh_guide',side_effect=[False,True,True]):
            radio.guide_loop(None,stopping)
        self.assertEqual([c.args[0] for c in stopping.wait.call_args_list],[30,60,1800,1800])

    def test_invalid_bcd_and_corrupt_section_ignored(self):
        guide = Guide([dict(sid=4167)])
        bad = self.event(b'Damaged')
        bad[-1] ^= 4
        guide.feed(packet(18,bad)+packet(18,self.event(b'Invalid',0x6a)))
        self.assertFalse(guide.snapshot(946684801))

    def test_split_guide_and_cache(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'guide.json'
            stations = [dict(sid=4167)]
            guide = Guide(stations,path)
            section = self.event(b'\x15'+b'X'*180)
            data = packet(18,section[:183])+(bytes([71,0,18,17])+section[183:]).ljust(188,b'\xff')
            send = Mock()
            with patch('freeview.time.time',return_value=946684801):
                guide.update(data,send)
                guide.update(data,send)
            send.assert_called_once()
            restored = Guide(stations,path)
            self.assertEqual(restored.snapshot(946684801)[4167][0][2],'X'*160)
            self.assertFalse(restored.snapshot(946686600))


class TestFreeviewScan(unittest.TestCase):
    def setUp(self):
        self.stop = threading.Event()
        self.api = MagicMock()
        self.api.version.return_value = '0.1.0'
        self.api.SDRNativeError = OSError
        self.devices = []
        def open_device(index):
            self.assertEqual(index, 3)
            d = MagicMock()
            d.__enter__.return_value = d
            d.profile.demod_family = self.api.DemodFamily.RTL2832
            d.profile.tuner_family = self.api.TunerFamily.R820T_FAMILY
            d.wait_lock.return_value = 11
            d.demod_read.return_value = bytes([0])
            q = d.signal_quality.return_value
            q.fsm_stage,q.strength_percent,q.snr_db,q.ber = 11,97,20,19000
            self.devices.append(d)
            return d
        self.api.Device.open.side_effect = open_device
        self.enterContext(patch.dict(sys.modules,sdrnative=self.api))
        self.read = self.enterContext(patch('freeview.inspect_mux'))
        self.report = Mock()

    def directory(self, sid):
        d = Directory()
        d.ts = 1
        d.names[1,sid] = 'Service '+str(sid)
        d.video.add(sid)
        d.numbers[1,sid] = sid
        return d

    def run_scan(self, n=1, saved=()):
        import freeview
        with patch('freeview.FREQUENCIES',FREQUENCIES[:n]):
            return freeview.scan(self.stop,self.report,3,saved)

    def test_overloaded_then_weak(self):
        self.read.side_effect = [Directory(),self.directory(1),self.directory(2),Directory()]
        result = self.run_scan(2)
        self.assertEqual([x['number'] for x in result],[1,2])
        self.assertEqual(len(self.devices),2)
        self.devices[0].__exit__.assert_called_once()
        self.devices[1].dvbt_start.assert_called_once_with(FREQUENCIES[1],8000000)
        self.report.assert_called_with(2,2)

    def test_gain_write_error_preserves_standard_services(self):
        def read(device,*args):
            device.i2c_write_reg.side_effect = OSError('USB')
            return self.directory(3)
        self.read.side_effect = read
        with self.assertLogs(level='WARNING'):
            self.assertEqual(self.run_scan()[0]['number'],3)

    def test_unsupported_hardware_and_duplicate_services(self):
        self.read.side_effect = [self.directory(1),self.directory(1)]
        self.api.version.return_value = 'other'
        self.assertEqual(len(self.run_scan()),1)
        self.devices[0].i2c_write_reg.assert_not_called()
        self.api.version.return_value = '0.1.0'
        self.read.side_effect = [self.directory(1),self.directory(1)]
        self.assertEqual(len(self.run_scan()),1)

    def test_cancel_prevents_retry(self):
        def cancel(*args):
            self.stop.set()
            return Directory()
        self.read.side_effect = cancel
        self.assertEqual(self.run_scan(2),[])
        self.devices[0].i2c_write_reg.assert_not_called()

    def test_retry_on_saved_frequency_with_missing_number(self):
        d = self.directory(5)
        d.numbers.clear()
        self.read.return_value = d
        with patch('freeview.tune',return_value=False):
            result = self.run_scan(2,[dict(hz=FREQUENCIES[1],sid=5,number=102)])
        self.assertEqual(result[0]['number'],102)
        self.read.assert_called_once()


class TestRegionalFreeview(unittest.TestCase):
    def test_region_priorities_alternates_and_moving(self):
        from freeview import regional_channels
        east,west = 554000000,626000000
        rows = [dict(hz=west,number=1,sid=111,name='BBC One West'),
                dict(hz=east,number=1,sid=222,name='BBC One East'),
                dict(hz=west,number=800,sid=333,name='Other')]
        plan = {east:(.9,'East',None),west:(.3,'West',None)}
        local = regional_channels(rows,plan)
        self.assertEqual([(c['number'],c['sid']) for c in local],[(1,222),(800,333),(801,111)])
        moved = regional_channels(local,{west:(.8,'West',None)})
        self.assertEqual(moved[0]['sid'],111)
        self.assertEqual(moved[-1]['sid'],222)

    def test_ofcom_postcode_plan_and_offline_fallback(self):
        from freeview import regional_plan
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(regional_plan(root),{})
            location = root/'receiver-location.json'
            location.write_text('[52.92, 1.26]')
            plan = regional_plan(root)
            self.assertEqual(plan[554000000][1],'East')
            self.assertEqual(plan[602000000][2],'Anglia East')
            location.write_text('null')
            self.assertEqual(regional_plan(root),{})

    def test_guide_excludes_wrong_region_transport(self):
        g = Guide([dict(sid=4167,transport_id=2)])
        g.feed(packet(18,TestGuide().event(b'Wrong region')))
        self.assertFalse(g.pages)
        g.transports[4167] = 1
        g.feed(packet(18,TestGuide().event(b'Local news')))
        self.assertTrue(g.pages)

    def test_live_meter_accumulates_faults_and_forgets_stale_windows(self):
        from freeview import TVMeter
        readings = []
        meter = TVMeter(readings.append)
        meter.tuned = dict(rf=96,snr=20)
        meter.add(meter.deadline-.5,1000,25,False)
        self.assertEqual(readings,[])
        meter.add(meter.deadline,1000,0,True)
        self.assertEqual(readings[-1],dict(rf=96,snr=20,total=2000,bad=25,gap=True))
        meter.add(meter.deadline,2000,0,False)
        self.assertEqual(readings[-1],dict(rf=96,snr=20,total=2000,bad=0,gap=False))
        meter.add(meter.deadline,0,0,False)
        self.assertEqual(readings[-1]['total'],0)


class TestTelevision(unittest.TestCase):
    def test_tv_shortcuts_follow_services_after_rescan(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'freeview-favourites.json'
            stations = [dict(sid=3),dict(sid=9)]
            self.assertEqual(load_favourites(path),[None]*4)
            for slot in range(1,5):
                save_favourite(path,stations,slot,9 if slot%2 else 3)
            stations.reverse()
            self.assertEqual(load_favourites(path),[9,3,9,3])
            for slot,sid in [(0,3),(5,3),(True,3),(1,100),(4,False)]:
                with self.assertRaises(ValueError):
                    save_favourite(path,stations,slot,sid)
            save_favourite(path,stations,2,None)
            self.assertEqual(load_favourites(path),[9,None,9,3])

    def test_favourite_save_does_not_interrupt_playback(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'freeview.json'
            station = dict(sid=5,hz=554000000,name='TV')
            path.write_text(json.dumps([station]))
            socket = MagicMock()
            started = threading.Event()
            stopped = threading.Event()
            def watch(item,stop,*args):
                started.set()
                stop.wait(3)
                stopped.set()
            def requests():
                yield json.dumps(dict(action='play',serial=1,index=0))
                self.assertTrue(started.wait(1))
                yield json.dumps(dict(action='favourite',serial=1,slot=3,sid=5))
                self.assertFalse(stopped.is_set())
            socket.__iter__.side_effect = requests
            with patch('freeview.play',watch):
                session(socket,path)
            self.assertTrue(stopped.is_set())
            self.assertEqual(load_channels(path),[station])
            self.assertEqual(json.loads(socket.send.call_args.args[0])['favourites'],[None,None,5,None])

    def test_gain_fallback_reopens_before_playing(self):
        from unittest.mock import MagicMock
        api = MagicMock()
        api.version.return_value = '0.1.0'
        api.SDRNativeError = OSError
        def tuner():
            dev = MagicMock()
            dev.__enter__.return_value = dev
            dev.profile.demod_family = api.DemodFamily.RTL2832
            dev.profile.tuner_family = api.TunerFamily.R820T_FAMILY
            dev.demod_read.return_value = bytes([0])
            dev.wait_lock.return_value = 11
            return dev
        for result in [(0,31),None,(0,14),(0.02,33),OSError('lost USB')]:
            first,second = tuner(),tuner()
            api.Device.open.side_effect = [first,second]
            with (patch.dict(sys.modules,sdrnative=api),
                  patch('freeview.sample_reception',side_effect=[result]),
                  patch('freeview.logging.warning')):
                with tv_receiver(554000000,threading.Event(),device_index=2) as active:
                    self.assertTrue(all(c.args==(2,) for c in api.Device.open.call_args_list))
                    if result==(0,31):
                        self.assertIs(active,first)
                    else:
                        self.assertIs(active,second)
                        first.__exit__.assert_called_once()
                        second.i2c_write_reg.assert_not_called()
                    active.__exit__.assert_not_called()
                active.__exit__.assert_called_once()

    def test_gain_bit_only(self):
        device = Mock()
        device.demod_read.side_effect = [bytes([0xa0]),bytes([0xa1])]
        enable_tv_agc(device)
        enable_tv_agc(device)
        device.demod_write.assert_called_once_with(1,0x11,bytes([0xa1]))

    def test_tuner_gate_closed_on_error(self):
        device = Mock()
        device.i2c_write_reg.side_effect = [None,OSError('USB')]
        with self.assertRaises(OSError):
            reduce_front_end_gain(device)
        device.i2c_gate.assert_called_with(False)

    def test_measure_after_settling_and_check_signal_margin(self):
        device = Mock()
        quality = device.signal_quality.return_value
        quality.fsm_stage,quality.snr_db = 11,29
        block = packet(42,b'stream')*1024
        damaged = bytearray(block)
        damaged[1] |= 128
        def check(chunks):
            device.read.side_effect = chunks
            return clean_reception(sample_reception(device,threading.Event()))
        self.assertTrue(check([damaged]*4+[block]*12))
        self.assertFalse(check([block]*15+[damaged]))
        self.assertFalse(check([b'']*16))
        quality.snr_db = 16
        self.assertFalse(check([block]*16))
        quality.fsm_stage,quality.snr_db = 7,29
        self.assertFalse(check([block]*16))

    def test_preserve_good_packets_and_drop_only_transport_errors(self):
        packets = [packet(35,bytes([i])) for i in range(9)]
        bad = bytearray(packets[4])
        bad[1] |= 128
        data = b''.join(packets[:4])+bad+b''.join(packets[5:])
        for size in [1, 63, 188, 1024, len(data)]:
            stream = TransportFilter()
            output = b''.join(stream.feed(data[i:i+size]) for i in range(0,len(data),size))
            self.assertEqual(output,b''.join(packets[:4]+packets[5:]))
            self.assertFalse(stream.tail)

    def test_restore_sync_across_reads_after_lost_bytes(self):
        good = packet(42,b'stream')
        stream = TransportFilter()
        data = b'Gjunk'+good*4+b'\x00Gjunk'+good*4
        output = b''.join(stream.feed(data[i:i+109]) for i in range(0,len(data),109))
        self.assertEqual(output,good*8)

    def test_uk_grid(self):
        self.assertEqual(len(FREQUENCIES),28)
        self.assertEqual(FREQUENCIES[10],554000000)
        self.assertEqual(FREQUENCIES[-1],690000000)

    def test_split_transport_and_corrupted_metadata(self):
        pat = table(0,1,bytes([0,5,224,33]))
        pmt = table(2,5,bytes([224,34,240,0,2,224,34,240,0]))
        sdt = table(0x42,1,bytes([0,1,255,0,5,255,128,9,72,7,1,0,4])+b'Test')
        nit = table(0x40,9,bytes([240,0,240,12,0,1,0,1,240,6,131,4,0,5,252,8]))
        mux = Directory()
        data = packet(0,pat)+packet(33,pmt)+packet(16,nit)
        for i in range(0,len(data),43):
            mux.feed(data[i:i+43])
        bad = bytearray(sdt)
        bad[-1] ^= 4
        mux.feed(packet(17,bad))
        self.assertFalse(mux.services(554000000))
        mux.feed(packet(17,sdt))
        self.assertEqual(mux.services(554000000),
                         [dict(sid=5,name='Test',hz=554000000,number=8)])

    def test_radio_restored_even_after_failed_tv(self):
        radio = Radio.__new__(Radio)
        radio.lock = threading.Condition()
        radio.capturing = radio.tv_active = False
        tab = queue.Queue()
        radio.tabs = {tab: DEFAULT_PLAN}
        def failed(*args):
            self.assertTrue(radio.tv_active)
            self.assertIsNone(radio.current_plan())
            raise OSError('test')
        with patch('scanner.freeview.session',failed), self.assertRaises(OSError):
            radio.television(None)
        self.assertEqual(radio.current_plan(),DEFAULT_PLAN)
        self.assertEqual([tab.get_nowait(),tab.get_nowait()],['tv:pause','tv:resume'])

    def test_tv_list_is_separate_and_checked(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'freeview.json'
            self.assertEqual(load_channels(path),[])
            item = dict(sid=1234,hz=602000000,name='Example',number=3)
            path.write_text(json.dumps([item,dict(item,hz=15),dict(item,sid=-1)]))
            self.assertEqual(load_channels(path),[item])

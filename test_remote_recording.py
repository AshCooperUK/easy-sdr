"""Remote recorder tests use generated radio packets and no USB hardware."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from websockets.sync.client import connect
from websockets.sync.server import serve

from scanner import DEFAULT_PLAN, Radio, parse_plan, parse_gain
from remote_recording import Call, Scan


def window(name='PMR',plan=DEFAULT_PLAN,numbers=(1,2)):
    return dict(group=name,plan=json.dumps(plan),numbers=numbers)


def config(**values):
    return dict(dict(action='set',version=0,group='PMR',number=1,squelch=12,
                     gain=14.4,offset=0,scanning=True,windows=[window()]),**values)


def packet(slot=-1, level=55, size=16):
    flags = bytes(int(i==slot) for i in range(size))
    pcm = b'\x00\x20\x00\xe0'*400 if slot>=0 else b''
    return bytes(size)+flags+bytes(size*40)+pcm+bytes(level*x for x in flags)


class TestBackground(unittest.TestCase):
    def test_remote_recording_follows_radio_role_and_holds_its_receiver(self):
        import iptv
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            radio = Radio(lambda *args:time.sleep(.01),data)
            secondary = radio.device(1)
            secondary.source = radio.source
            sharing = iptv.Sharing.__new__(iptv.Sharing)
            sharing.radio,sharing.lock = radio,threading.Lock()
            assignments = iptv.tuners.Assignments(data,lambda i:('Test',str(i)))
            hub = sharing.hub = iptv.Hub(radio,data,count=lambda:2,assignments=assignments)
            self.addCleanup(hub.close)
            self.addCleanup(radio.remote.stop)
            hub.settings({'serial:0':'tv','serial:1':'radio'})
            sharing.configure_record(config(),'192.168.1.54')
            self.assertEqual(hub.settings()['receivers'][1]['clients'],['Recording started by · 192.168.1.54'])
            self.assertIs(secondary.recording_tab,radio.remote.tab)
            self.assertIsNone(radio.recording_tab)
            self.assertIsNone(radio.current_plan())
            self.assertIsNotNone(secondary.current_plan())
            self.assertIsNone(hub.available(2,'radio'))
            hub.settings({'serial:1':'tv'})
            self.assertIsNotNone(secondary.current_plan())
            sharing.configure_record(dict(action='stop',version=1))
            sharing.configure_record(config(version=2))
            self.assertFalse(radio.remote.status()['active'])
            self.assertIn('No free SDR',radio.remote.status()['error'])

    def test_remote_name_uses_local_start_hour_across_midnight(self):
        with tempfile.TemporaryDirectory() as folder:
            call = Call(Path(folder))
            real_start = dt.datetime(2026,12,31,23,4,5,tzinfo=dt.timezone.utc)
            with patch('remote_recording.dt.datetime') as clock:
                clock.now.return_value = real_start
                for _ in range(4):
                    call.push(95100000,b'\x00\x20\x00\xe0'*400,60)
            call.finish()
            self.assertEqual(call.saved,'95.1 MHz - 00-04-05-01-01-2027.mp3')

    def test_scan_favourites_squelch_and_pause(self):
        call = Mock()
        scan = Scan(config(windows=[window(numbers=[1,3])]), parse_plan, parse_gain)
        for _ in range(4):
            scan.frame(packet(1),call)
            scan.frame(packet(2,10),call)
        call.push.assert_not_called()
        for _ in range(5):
            scan.frame(packet(2),call)
        self.assertTrue(scan.locked)
        self.assertEqual(scan.state()['number'],3)
        self.assertEqual(call.push.call_args.args[0],446031250)
        paused = Scan(config(paused=True),parse_plan,parse_gain)
        for _ in range(20):
            paused.frame(packet(1),call)
        self.assertEqual(paused.state()['number'],1)
        self.assertIsNone(call.push.call_args.args[1])

    def test_all_groups_and_sparse_numbers(self):
        plan = [None]*40
        plan[2] = (27601250,'NFM')
        scan = Scan(config(windows=[window(),window('CB',plan,[43])],tour=True),parse_plan,parse_gain)
        call = Mock()
        seen = set()
        for _ in range(27):
            seen.add((scan.state()['group'],scan.state()['number']))
            scan.frame(packet(size=len(scan.plan)),call)
        self.assertEqual(seen,{('PMR',1),('PMR',2),('CB',43)})
        self.assertEqual(scan.state()['group'],'PMR')
        with self.assertRaises(ValueError):
            Scan(config(windows=[window(numbers=[17])]),parse_plan,parse_gain)

    def test_disconnect_reconnect_tv_priority_and_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            ready = threading.Event()
            def source(publish,monitor,current):
                ready.set()
                while current():
                    time.sleep(.005)
            radio=Radio(source,data)
            remote=radio.remote
            def wait(condition):
                deadline=time.monotonic()+4
                while not condition() and time.monotonic()<deadline:
                    time.sleep(.01)
                self.assertTrue(condition())
            def play(slot,count):
                for _ in range(count):
                    wait(lambda:remote.tab.qsize()<20)
                    radio.broadcast((DEFAULT_PLAN,packet(slot)))
            with serve(remote.handle,'127.0.0.1',0) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                url=f'ws://127.0.0.1:{server.socket.getsockname()[1]}/remote-record'
                try:
                    with connect(url,proxy=None) as ws:
                        self.assertFalse(json.loads(ws.recv(timeout=3))['active'])
                        ws.send(json.dumps(config()))
                        self.assertTrue(json.loads(ws.recv(timeout=3))['active'])
                        self.assertTrue(ready.wait(2))
                        play(1,15)
                        wait(lambda:remote.status()['recording'])
                    # All UI sockets closed mid-call. Complete this one and
                    # record another frequency before opening a new socket.
                    self.assertEqual(radio.current_gain(),14.4)
                    play(1,20)
                    play(-1,100)
                    wait(lambda:bool(remote.status()['saved']))
                    self.assertEqual(len(list(data.rglob('*.mp3'))),1)
                    play(0,20)
                    wait(lambda:remote.tab.empty() and remote.status()['recording'])
                    with radio.exclusive('iptv'):
                        self.assertIsNone(radio.current_plan())
                        wait(lambda:not remote.status()['recording'])
                    self.assertEqual(radio.current_plan(),DEFAULT_PLAN)
                    files=list(data.rglob('*.mp3'))
                    self.assertEqual({f.parent.name for f in files},{'446.00625 MHz','446.01875 MHz'})
                    self.assertTrue(all(f.stat().st_size>3000 for f in files))
                    with connect(url,proxy=None) as ws:
                        snapshot=json.loads(ws.recv(timeout=3))
                        self.assertTrue(snapshot['active'] and snapshot['scanning'])
                        ws.send(json.dumps(dict(action='stop',version=snapshot['version'])))
                        while json.loads(ws.recv(timeout=3))['active']:
                            pass
                    self.assertIsNone(radio.current_plan())
                    self.assertFalse(radio.tabs)
                finally:
                    remote.stop()
                    server.shutdown()
                    thread.join(3)

"""Local streaming tests without a dongle or a connection to a real TV."""
import base64
import contextlib
import functools
import http.client
import ipaddress
import json
import re
from pathlib import Path
import socket
import subprocess
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree

import iptv
import rtsp
from preset_store import PresetStore


class Streaming(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.channel = dict(sid=11,hz=554000000,name='TV & Music',number=1)
        (self.data/'freeview.json').write_text(json.dumps([self.channel]))
        self.groups = [dict(name='Radio',channels=[
            dict(mode='DAB',name='Test',hz=225648000,sid=43,star=False),
            dict(mode='NFM',name='',hz=446006250,star=False),
            dict(mode='RF',name='No audio',hz=380000000,star=False)])]
        (self.data/'presets.json').write_text(json.dumps(dict(groups=self.groups)))
        self.hub = iptv.Hub(Mock(tv_active=False,tabs={}),self.data,count=lambda:1,
                            assignments=iptv.tuners.Assignments(self.data,lambda i:('Test','')))

    def test_catalogue_and_private_links(self):
        cat = iptv.Catalogue(self.data)
        self.assertEqual(len(cat.items),3)
        self.assertEqual(len(cat.streams('1')),1)
        self.assertNotIn('No audio',str(cat.streams('')))
        self.assertIn('Radio CH 02 · 446.00625 MHz',str(cat.streams('')))
        self.assertEqual(ElementTree.fromstring(cat.xml()).findtext('channel/display-name'),'TV & Music')
        self.groups[0]['channels'].reverse()
        (self.data/'presets.json').write_text(json.dumps(dict(groups=self.groups)))
        self.assertEqual(set(cat.items),set(iptv.Catalogue(self.data).items))
        share = iptv.Sharing(self.hub.radio,self.data)
        share.host = '192.168.1.10'
        share.password = 'example-only-secret'
        m3u = cat.playlist(share).decode()
        self.assertEqual(m3u.count('#EXTINF'),3)
        self.assertNotIn(share.password,m3u)
        self.assertIn('rtsp://192.168.1.10:8554/live/11/'+share.token('11'),m3u)
        self.assertNotIn(share.token('11'),cat.playlist(share,False).decode())
        self.assertNotEqual(share.token('list'),share.token('11'))

    def test_export_broadcast_numbers_in_both_formats(self):
        tv = [self.channel,dict(self.channel,sid=17,number=231,name='BBC NEWS'),
              dict(self.channel,sid=12,number=9,name='BBC FOUR')]
        (self.data/'freeview.json').write_text(json.dumps(tv))
        cat = iptv.Catalogue(self.data)
        self.assertEqual([c['num'] for c in cat.streams('1')],[1,231,9])
        self.assertEqual([c['num'] for c in cat.streams('')],[1,231,9,1001,1002])
        share = iptv.Sharing(self.hub.radio,self.data)
        self.assertIn('tvg-name="BBC NEWS" tvg-chno="231"',cat.playlist(share).decode())

    def test_m3u_group_images_are_separate_and_follow_custom_presets(self):
        logos = iptv.channel_icons
        self.assertEqual(len(logos.GROUPS),17)
        self.assertEqual(len(set(logos.GROUPS.values())),17)
        for file in logos.GROUPS.values():
            self.assertTrue(logos.FILES[file].startswith(b'\x89PNG'))
        share = iptv.Sharing(self.hub.radio,self.data)
        share.host = '192.168.1.10'
        def entries():
            cat = iptv.Catalogue(self.data)
            return [dict(re.findall(r'([a-z-]+)="([^"]*)"',line))
                    for line in cat.playlist(share,False).decode().splitlines()
                    if line.startswith('#EXTINF')]
        tv,first,second = entries()
        self.assertTrue(tv['group-logo'].endswith('/groups/'+logos.GROUPS['UK Freeview TV']))
        self.assertNotEqual(tv['group-logo'].split('/')[-1],tv['tvg-logo'].split('/')[-1])
        self.assertEqual(first['tvg-group-logo'],second['group-logo'])
        self.assertNotEqual(first['group-logo'],first['tvg-logo'].replace('/icons/','/groups/'))
        self.groups[0]['name']='UK PMR446'
        (self.data/'presets.json').write_text(json.dumps(dict(groups=self.groups)))
        _,renamed,_ = entries()
        self.assertTrue(renamed['group-logo'].endswith('/groups/'+logos.GROUPS['UK PMR446']))
        self.assertEqual(renamed['tvg-group'],renamed['group-title'])

    def test_badges_follow_live_library_and_preserve_station_logos(self):
        server = self.listener(iptv.Server,iptv.Handler)
        store = PresetStore(self.data/'presets.json')
        group = dict(name='Farm Radio',channels=[None]*18+[
            dict(mode='NFM',name='Tractor',hz=446006250)])
        store.path.write_text(json.dumps(dict(groups=[group],revision=1)))
        api = '/player_api.php?username=viewer&password=test-example%21&action='
        def get(url,status=200):
            conn = http.client.HTTPConnection(*server.server_address,timeout=3)
            conn.request('GET',url.removeprefix('http://127.0.0.1:8790'),headers={'Host':server.host})
            with conn.getresponse() as reply:
                self.assertEqual(reply.status,status)
                return reply.read()
        def urls():
            station = json.loads(get(api+'get_live_streams'))[1]
            category = json.loads(get(api+'get_live_categories'))[1]
            m3u = get('/tv.m3u').decode()
            logo,group_logo = station['stream_icon'],category['category_icon']
            self.assertEqual(category['icon'],group_logo)
            self.assertIn(f'tvg-logo="{logo}"',m3u)
            self.assertIn(f'tvg-group-logo="{group_logo}"',m3u)
            guide = ElementTree.fromstring(get('/tv.xml'))
            self.assertEqual(guide.findall('channel')[1].find('icon').get('src'),logo)
            return logo,group_logo
        old,one = urls()
        before = get(old)
        item = list(server.catalogue().items.values())[1]
        self.assertEqual(item['badge'],iptv.channel_icons.Badge(
            'Farm Radio',19,'Tractor','446.00625 MHz','NFM'))
        with iptv.station_picture(item) as path:
            self.assertEqual(path.read_bytes(),before)
        self.assertTrue(get(one).startswith(b'\x89PNG'))
        self.assertNotEqual(before,get(one))
        get(one.replace('/groups/','/icons/'),404)
        group['channels'][18]['name']='Harrows'
        store.transaction(dict(action='save',revision=1,groups=[group]))
        renamed,same = urls()
        self.assertEqual(one,same)
        self.assertNotEqual(old,renamed)
        self.assertNotEqual(before,get(renamed))
        get(old,404)
        group['channels'].append(dict(name='BBC Radio 2',mode='WFM',hz=89100000))
        store.transaction(dict(action='save',revision=2,groups=[group]))
        still,two = urls()
        self.assertEqual(still,renamed)
        self.assertNotEqual(one,two)
        get(one,404)
        station = json.loads(get(api+'get_live_streams'))[2]
        logos = iptv.channel_icons
        self.assertEqual(get(station['stream_icon']),logos.FILES[logos.INDEX['radio:bbcradio2']])
        group['name']='Farm & Yard'
        group['channels'].pop(18)
        store.transaction(dict(action='save',revision=3,groups=[group]))
        saved,final = urls()
        self.assertEqual(saved,station['stream_icon'])
        self.assertNotIn(final,(one,two))
        get(two,404)
        get(renamed,404)
        self.assertFalse(self.hub.viewers)

    def test_channel_art_tracks_slot_frequency_and_rescans(self):
        def badge():
            (self.data/'presets.json').write_text(json.dumps(dict(groups=self.groups)))
            cat = iptv.Catalogue(self.data)
            return next(c['badge'] for c in cat.items.values() if c['mode']=='NFM')
        first = badge()
        self.groups[0]['channels'].insert(0,None)
        second = badge()
        self.assertNotEqual(first.filename,second.filename)
        self.groups[0]['channels'][2]['hz']=1234567890
        third = badge()
        self.assertEqual(third.frequency,'1234.56789 MHz')
        self.assertNotEqual(second.filename,third.filename)
        tv = iptv.Catalogue(self.data).items[11]
        self.assertEqual(tv['badge'].title,'TV & Music')
        self.assertTrue(iptv.artwork(self.data,'icons',tv['logo']))
        self.channel['name'] = 'BBC ONE East'
        (self.data/'freeview.json').write_text(json.dumps([self.channel]))
        updated = iptv.Catalogue(self.data).items[11]
        self.assertEqual(updated['logo'],iptv.channel_icons.INDEX['tv:bbcone'])
        self.assertIsNone(iptv.artwork(self.data,'icons',tv['logo']))

    def test_single_capture_and_slow_viewer(self):
        self.hub.radio.exclusive.return_value = contextlib.nullcontext()
        item = dict(self.channel,mode='TV')
        with patch('iptv.source',side_effect=lambda c,d,s,p,r:s.wait(6)) as source:
            with self.hub.subscribe(item) as first, self.hub.subscribe(dict(item,sid=22)) as other:
                for n in range(120):
                    with self.hub.lock:
                        self.hub.feeds[0].publish(n)
                    self.assertEqual(first.get(timeout=1),n)
                self.assertEqual(other.qsize(),48)
                self.assertNotEqual(iptv.tune_key(item),iptv.tune_key(dict(item,hz=602000000)))
                self.assertNotEqual(iptv.tune_key(dict(item,mode='DAB')),
                                    iptv.tune_key(dict(item,mode='DAB',sid=22)))
            self.hub.close()
            self.assertEqual(source.call_count,1)
            self.assertFalse(self.hub.viewers)

    def pool(self,n):
        devices = [Mock(tv_active=False,tabs={}) for _ in range(n)]
        for radio in devices:
            radio.exclusive.side_effect = lambda owner: contextlib.nullcontext()
        devices[0].device.side_effect = devices.__getitem__
        hub = iptv.Hub(devices[0],self.data,count=lambda:len(devices),
                       assignments=iptv.tuners.Assignments(self.data,lambda i:('Test',str(i))))
        self.addCleanup(hub.close)
        return hub,devices

    def test_custom_radio_stream_uses_only_eligible_tuner_with_web_tab(self):
        hub,devices = self.pool(2)
        radio,tv = devices
        # The web panel is monitoring another band on the only radio.
        radio.tabs['web'] = [(446006250,'NFM')]
        radio.recording_tab = None
        hub.settings({'serial:0':'both','serial:1':'tv'})
        custom = dict(name='Custom',mode='NFM',hz=169087500)
        def source(item,data,stop,publish,report):
            publish(item['_tuner'])
            stop.wait(5)
        with patch('iptv.source',side_effect=source):
            with hub.subscribe(custom,timeout=0) as stream:
                self.assertEqual(stream.get(timeout=1),0)
                self.assertEqual(hub.choose(iptv.tune_key(custom),2,'rtsp').index,0)
                self.assertIsNone(hub.choose(('NFM',171562500,None),2))
                self.assertEqual(hub.available(2,'tv'),1)
                self.assertIs(hub.guide_device(),tv)
        radio.exclusive.assert_called_once_with('iptv')
        tv.exclusive.assert_not_called()

    def test_only_one_radio_for_service_respects_recordings_and_assignments(self):
        hub,devices = self.pool(2)
        for i in (0,1):
            radio=devices[i]
            radio.tabs['web'] = [(446006250,'NFM')]
            hub.settings({'serial:'+str(i):'radio','serial:'+str(1-i):'tv'})
            for service in ('iptv','rtsp'):
                radio.recording_tab = 'web'
                self.assertIsNone(hub.available(2,'radio',service))
                radio.recording_tab = None
                self.assertEqual(hub.available(2,'radio',service),i)
                radio.tv_active = 'spectrum'
                self.assertIsNone(hub.available(2,'radio',service))
                radio.tv_active = False
            hub.settings({'serial:'+str(i):'web'})
            self.assertIsNone(hub.available(2,'radio','iptv'))
            hub.settings({'serial:'+str(i):'both','serial:'+str(1-i):'both'})
            self.assertEqual(hub.available(2,'radio','iptv'),1-i)
            radio.tabs.clear()

    def test_multiple_tuners_share_only_compatible_streams(self):
        hub,devices = self.pool(9)
        stations = [dict(self.channel,mode='TV',hz=hz) for hz in (554000000,602000000)]
        stations += [dict(name='DAB',mode='DAB',hz=225648000,sid=sid) for sid in (71,72)]
        stations += [dict(name='Radio',mode='NFM',hz=446006250+i*12500) for i in range(5)]
        outputs = {}
        def source(item,data,stop,publish,report):
            index = item['_tuner']
            outputs[index] = publish
            publish((index,iptv.tune_key(item)))
            stop.wait(10)
        with patch('iptv.source',side_effect=source) as capture, contextlib.ExitStack() as stack:
            pipes = [stack.enter_context(hub.subscribe(s)) for s in stations]
            received = [pipe.get(timeout=2) for pipe in pipes]
            self.assertEqual([x[1] for x in received],list(map(iptv.tune_key,stations)))
            self.assertEqual({x[0] for x in received},set(range(9)))
            self.assertIsNone(hub.available(9))
            self.assertIsNone(hub.choose(('WFM',95000000,None),9))
            with hub.subscribe(dict(stations[0],sid=99)) as tv, hub.subscribe(stations[2]) as dab:
                self.assertEqual(len(hub.viewers),11)
                self.assertEqual(capture.call_count,9)
                outputs[received[0][0]](b'tv')
                outputs[received[2][0]](b'dab')
                for pipe in (tv,pipes[0]):
                    self.assertEqual(pipe.get(timeout=1),b'tv')
                for pipe in (dab,pipes[2]):
                    self.assertEqual(pipe.get(timeout=1),b'dab')
                self.assertTrue(all(p.empty() for p in pipes))
            self.assertEqual(len(hub.feeds),9)
        hub.close()
        self.assertFalse(hub.feeds)
        self.assertFalse(hub.viewers)
        for radio in devices:
            radio.exclusive.assert_called_once()

    def test_assignments_prefer_dedicated_then_shared_and_follow_serial(self):
        hub,devices = self.pool(3)
        self.assertEqual([r['role'] for r in hub.settings()['receivers']],['both']*3)
        hub.settings({'serial:0':'tv','serial:1':'radio'})
        self.assertIs(hub.guide_device(),devices[0])
        self.assertIs(hub.radio_device(),devices[1])
        self.assertEqual(hub.choose(('TV',554000000,None),3).index,0)
        self.assertEqual(hub.choose(('DAB',225648000,12),3).index,1)
        with hub.exclusive() as tuner:
            self.assertEqual(tuner,0)
            self.assertEqual(hub.available(3,'tv'),2)
            devices[2].tabs['panel'] = True
            self.assertIsNone(hub.available(3,'tv'))
            self.assertIsNone(hub.guide_device())
        saved = iptv.tuners.Assignments(self.data,lambda i:('Test',str(2-i)))
        saved.detect(3)
        self.assertEqual([saved.role(i) for i in range(3)],['both','radio','tv'])
        for changes in ({'serial:0':'both','bad':'tv'},{'serial:0':'invalid'},[]):
            with self.assertRaises(ValueError):
                hub.settings(changes)
        self.assertEqual(hub.assignments.role(0),'tv')
        hub.settings({'serial:0':'both'})
        self.assertEqual(hub.assignments.role(0),'both')

    def test_identical_serials_and_no_connected_radios(self):
        a = iptv.tuners.Assignments(self.data,lambda i:('RTL','00000001'))
        a.detect(2)
        self.assertFalse(any(d['unique'] for d in a.devices))
        a.save({'index:0':'tv','index:1':'radio'})
        self.assertEqual(list(a.candidates('radio')),[1])
        a.detect(0)
        self.assertEqual(list(a.candidates('tv')),[])
        a.detect(2)
        self.assertEqual(list(a.candidates('tv')),[0])

    def test_assignment_change_does_not_steal_a_live_stream(self):
        hub,devices = self.pool(2)
        hub.settings({'serial:0':'tv','serial:1':'radio'})
        tv = dict(self.channel,mode='TV')
        def source(item,data,stop,publish,report):
            publish(item['_tuner'])
            stop.wait(5)
        with patch('iptv.source',side_effect=source), hub.subscribe(tv) as first:
            self.assertEqual(first.get(timeout=1),0)
            hub.settings({'serial:0':'radio','serial:1':'tv'})
            with hub.subscribe(tv) as second:
                self.assertEqual(second.get(timeout=1),1)
                self.assertFalse(hub.feeds[0].stop.is_set())
                self.assertIsNone(hub.radio_device())

    def test_busy_emby_streams_play_video_and_announce_only_on_radio(self):
        server = self.listener(iptv.Server,iptv.Handler)
        server.emby = '127.0.0.1'
        self.hub.radio.tv_active = 'iptv'
        cat = server.catalogue()
        key = next(k for k,v in cat.items.items() if v['mode']=='NFM')
        exe = iptv.freeview.ffmpeg()
        with patch('iptv.PORT',server.server_port),patch('iptv.source') as capture:
            playlist = cat.playlist(server,emby=True).decode().splitlines()
            for kind,number in [('tv',11),('radio',key)]:
                url = next(line for line in playlist if line.endswith(f'/{number}.ts'))
                result = subprocess.run([exe,'-hide_banner','-analyzeduration','1000000',
                    '-i',url,'-t','2','-map','0:1','-ac','1','-ar','8000',
                    '-f','s16le','pipe:1','-map','0:0','-frames:v','1','-f','null','-'],
                    capture_output=True,timeout=14,check=True)
                size = b'1024x576' if kind=='tv' else b'960x540'
                self.assertRegex(result.stderr,rb'Stream #0:0\[0x100\]: Video: h264[^\n]*'+size)
                self.assertRegex(result.stderr,rb'Stream #0:1\[0x101\](?:\(und\))?: Audio: aac[^\n]*48000 Hz')
                self.assertGreater(len(result.stdout),29000)
                self.assertEqual(any(result.stdout),kind=='radio')
            capture.assert_not_called()
        self.assertFalse(self.hub.viewers)
        self.assertFalse(self.hub.feeds)

    def test_secondary_can_scan_and_reopen_without_disturbing_viewer(self):
        hub,devices = self.pool(3)
        devices[0].tabs['panel'] = True
        tv = dict(self.channel,mode='TV')
        def source(item,data,stop,publish,report):
            report(item['hz'])
            publish(item['_tuner'])
            stop.wait(8)
        with patch('iptv.source',side_effect=source), hub.subscribe(tv) as first:
            self.assertEqual(first.get(timeout=1),2)
            with hub.exclusive() as index:
                self.assertEqual(index,1)
                self.assertIsNone(hub.available(3))
            for hz in (95000000,99000000):
                with hub.subscribe(dict(name='FM',mode='WFM',hz=hz)) as second:
                    self.assertEqual(second.get(timeout=1),1)
            self.assertFalse(hub.feeds[2].stop.is_set())
            devices[0].exclusive.assert_not_called()

    def test_cancelled_wait_never_acquires_a_released_receiver(self):
        hub,devices = self.pool(1)
        devices[0].tv_active = True
        item = dict(self.channel,mode='TV')
        cancelled = threading.Event()
        with patch.object(hub,'choose',wraps=hub.choose) as choose, patch('iptv.source') as capture:
            tried = threading.Event()
            def attempt(key,total,service):
                tried.set()
                return None
            choose.side_effect = attempt
            viewer = threading.Thread(target=hub.play,args=(item,Mock(),cancelled.is_set))
            viewer.start()
            self.assertTrue(tried.wait(1))
            with hub.lock:
                cancelled.set()
                devices[0].tv_active = False
                choose.side_effect = None
                hub.lock.notify_all()
            viewer.join(2)
            self.assertFalse(viewer.is_alive())
            capture.assert_not_called()
            self.assertFalse(hub.viewers)

    def test_analyser_preempts_playing_m3u_then_resumes_on_same_connection(self):
        import spectrum
        hub,devices = self.pool(2)
        hub.settings({'serial:0':'both','serial:1':'tv'})
        item = next(c for c in iptv.Catalogue(self.data).items.values() if c['mode']=='NFM')
        item = dict(item,emby_radio=True)
        buffers = [bytearray() for _ in range(3)]
        phase = 0
        stopped = threading.Event()
        calls = []
        def samples(channel,data,stop,publish,report):
            calls.append(channel['_tuner'])
            while not stop.wait(.018):
                publish(bytes(1600))
        def write(block):
            buffers[phase].extend(block)
        def wait_video(n,count):
            until = time.monotonic()+6
            while time.monotonic()<until:
                data = bytes(buffers[n])
                if sum(iptv.packet_pts(data,i,True) is not None for i in range(0,len(data),188))>=count:
                    return
                time.sleep(.05)
            self.fail(f'No video in phase {n} ({len(buffers[n])} bytes)')
        with patch('iptv.source',side_effect=samples):
            viewer = threading.Thread(target=hub.play,args=(item,write,stopped.is_set),daemon=True)
            viewer.start()
            try:
                wait_video(0,20)
                with spectrum.reserve(hub,'serial:0'):
                    phase = 1
                    wait_video(1,38)
                    self.assertEqual(calls,[0])
                phase = 2
                until = time.monotonic()+4
                while len(calls)<2 and time.monotonic()<until:
                    time.sleep(.05)
                self.assertEqual(calls,[0,0])
                wait_video(2,42)
            finally:
                stopped.set()
                viewer.join(3)
        self.assertFalse(viewer.is_alive())
        self.assertFalse(hub.viewers)
        data = b''.join(buffers)
        times = [t for i in range(0,len(data),188) if (t:=iptv.packet_pts(data,i,True)) is not None]
        self.assertTrue(all(0<b-a<18000 for a,b in zip(times,times[1:])))
        result = subprocess.run([iptv.freeview.ffmpeg(),'-loglevel','error','-xerror','-i','pipe:0',
            '-map','0:v','-vf','scale=32:18,format=gray','-f','rawvideo','pipe:1',
            '-map','0:a','-f','null','-'],input=data,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        size = 32*18
        frames = [result.stdout[i:i+size] for i in range(0,len(result.stdout),size)]
        self.assertGreater(len(frames),90)
        # Lossy video encoding can change individual pixels between keyframes.
        diff = [sum(abs(x-y) for x,y in zip(frames[10],f))/size for f in frames]
        self.assertLess(diff[-10],2)
        self.assertGreater(sum(d>5 for d in diff),20)

    def test_analyser_moves_rtsp_viewers_to_free_radio_without_notice(self):
        import spectrum
        hub,devices = self.pool(2)
        item = dict(name='Test',hz=169087500,mode='NFM')
        def samples(channel,data,stop,publish,report):
            publish(channel['_tuner'])
            stop.wait(5)
        def stream(pipe,channel,write,stopped,offset):
            write(pipe.get(timeout=2))
            if not offset:
                hold.enter_context(spectrum.reserve(hub,'serial:1'))
                self.assertTrue(pipe.feed.preempted)
            return 10
        indexes = []
        with contextlib.ExitStack() as hold,patch('iptv.source',side_effect=samples),patch('iptv.stream',side_effect=stream), \
                patch('iptv.wait_for_tuner') as notice:
            hub.play(item,indexes.append,service='rtsp')
            notice.assert_not_called()
        self.assertEqual(indexes,[1,0])

    def test_shared_channel_reports_each_active_connection(self):
        hub,devices = self.pool(1)
        def samples(item,data,stop,publish,report):
            stop.wait(6)
        item = dict(self.channel,mode='TV')
        stop = threading.Event()
        stop.client_ip = '192.168.1.65'
        def clients():
            return hub.settings()['receivers'][0]['clients']
        with patch('iptv.source',side_effect=samples), hub.browser(item,stop,Mock()):
            with hub.subscribe(item,service='rtsp',client_ip='192.168.1.77'):
                with hub.subscribe(dict(item,emby_tv=True),client_ip='192.168.1.10'):
                    self.assertEqual(clients(),['Browser · 192.168.1.65','Emby server · 192.168.1.10','RTSP · 192.168.1.77'])
                self.assertEqual(clients(),['Browser · 192.168.1.65','RTSP · 192.168.1.77'])
            self.assertEqual(clients(),['Browser · 192.168.1.65'])

    def test_named_receiver_notice_only_includes_public_activity(self):
        hub,dev = self.pool(2)
        hub.settings({'serial:0':'spectrum','serial:1':dict(role='both',alias='Roof aerial',note='private comment')})
        def source(item,data,stop,publish,report):
            stop.wait(6)
        item = dict(hz=169087500,mode='NFM',name='Custom station')
        with patch('iptv.source',side_effect=source),hub.subscribe(item) as pipe:
            rows = hub.busy_rows()
            self.assertIn('Reserved · Signal analyser',rows[0][1])
            self.assertEqual(rows[1][0],'SDR 2 · Roof aerial')
            for text in ('Radio','IPTV','Custom station','169.0875 MHz'):
                self.assertIn(text,rows[1][1])
            self.assertNotIn('private',str(rows))
            self.assertNotIn('serial:',str(rows))
            for tv in (True,False):
                self.assertTrue(iptv.channel_icons.busy_card(rows,tv,0).startswith(b'\x89PNG'))
            with self.assertRaises(iptv.freeview.ReceiverBusy):
                with hub.browser(self.channel,threading.Event(),Mock()):
                    self.fail('Busy TV request opened a second receiver')
            row = hub.settings()['receivers'][1]
            with hub.subscribe(item) as second:
                self.assertIn('error',hub.release_session(row['id'],row['session']))
                self.assertFalse(pipe.feed.stop.is_set())
                new = hub.settings()['receivers'][1]
                self.assertIn('stopping',hub.release_session(new['id'],new['session']))
                self.assertIsNone(second.get(timeout=1))
                self.assertTrue(second.feed.released)
                self.assertFalse(second.feed.preempted)
            self.assertIn('error',hub.release_session(new['id'],new['session']))
            self.assertEqual(hub.available(2),1)

    def test_stop_on_dashboard_targets_only_selected_scan_or_viewer(self):
        hub,devices = self.pool(2)
        scan = threading.Event()
        def samples(item,data,stop,publish,report):
            publish(b'start')
            stop.wait(5)
        with patch('iptv.source',side_effect=samples),hub.exclusive(scan) as i:
            with hub.browser(self.channel,threading.Event(),Mock()) as blocks:
                self.assertEqual(next(blocks),b'start')
                rows = hub.settings()['receivers']
                self.assertIn('stopping',hub.release_session(rows[i]['id'],rows[i]['session']))
                self.assertTrue(scan.is_set() and scan.released)
                other = rows[1-i]
                self.assertFalse(hub.feeds[1-i].stop.is_set())
                self.assertIn('stopping',hub.release_session(other['id'],other['session']))
                with self.assertRaises(iptv.freeview.ReceiverStopped):
                    next(blocks)

    def test_stop_background_and_interactive_receivers(self):
        hub,devices=self.pool(1)
        rx=devices[0]
        for mode in ('plane','boat','spectrum','guide'):
            rx.tv_active=mode if mode!='guide' else False
            rx.guide_active=mode=='guide'
            event=rx.cancel_use=rx.cancel_guide=threading.Event()
            row=hub.settings()['receivers'][0]
            self.assertIn('stopping',hub.release_session(row['id'],row['session']))
            self.assertTrue(event.is_set())

    def test_busy_handover_keeps_one_decodable_timeline(self):
        # Start with a full pool. Release it only after the client receives
        # notice packets, then decode across the splice without reconnecting.
        hub,devices = self.pool(1)
        exe = iptv.freeview.ffmpeg()
        mux = subprocess.run([exe,'-loglevel','error','-f','lavfi','-i',
            'testsrc2=size=720x576:rate=25,setsar=64/45','-f','lavfi','-i',
            'anullsrc=r=48000:cl=stereo','-t','6','-c:v','mpeg2video','-g','12',
            '-c:a','mp2','-mpegts_service_id','11','-f','mpegts','pipe:1'],
            check=True,timeout=15,capture_output=True).stdout
        cat = iptv.Catalogue(self.data)
        def samples(item,data,stop,publish,report):
            if item['mode']=='TV':
                publish(mux)
                stop.wait(10)
            else:
                for _ in range(100):
                    if stop.wait(.005):
                        return
                    publish(bytes(1600))
                stop.wait(10)
        for mode in ('TV','DAB'):
            item = next(c for c in cat.items.values() if c['mode']==mode)
            item = dict(item,emby_radio=mode=='DAB',emby_tv=mode=='TV')
            devices[0].tv_active = True
            chunks = bytearray()
            def write(chunk):
                chunks.extend(chunk)
                devices[0].tv_active = False
            with patch('iptv.source',side_effect=samples) as capture, \
                    patch.object(hub,'subscribe',side_effect=functools.partial(
                        type(hub).subscribe,hub,timeout=0)):
                end = time.monotonic()+2.5
                hub.play(item,write,lambda:time.monotonic()>end)
                self.assertEqual(capture.call_count,1)
                self.assertEqual(capture.call_args.args[0]['hz'],item['hz'])
                self.assertFalse(hub.viewers)
            result = subprocess.run([exe,'-loglevel','error','-xerror','-i','pipe:0',
                '-map','0:v','-map','0:a','-t','2','-f','framecrc','pipe:1'],
                input=chunks,check=True,capture_output=True,timeout=10)
            self.assertGreater(result.stdout.count(b'\n0,'),42)
            self.assertGreater(result.stdout.count(b'\n1,'),80)

    def test_simultaneous_browser_signal_levels_are_separate(self):
        hub,devices = self.pool(2)
        def source(item,data,stop,publish,report):
            report(item['hz'])
            publish(b'packet')
            stop.wait(8)
        levels = []
        stop = threading.Event()
        with patch('iptv.source',side_effect=source), hub.browser(self.channel,stop,levels.append) as a, \
                hub.browser(dict(self.channel,hz=602000000),stop,levels.append) as b:
            self.assertEqual(next(b),b'packet')
            self.assertEqual(next(a),b'packet')
            self.assertEqual(levels,[602000000,554000000])

    def test_radio_source_uses_allocated_device(self):
        with patch('iptv.capture') as capture:
            iptv.source(dict(hz=95000000,mode='WFM',_tuner=3),self.data,threading.Event(),Mock(),Mock())
            self.assertEqual(capture.call_args.kwargs['device_index'],3)

    def test_squelch_and_pcm(self):
        frame = bytearray(16*42)
        self.assertEqual(iptv.pcm(frame),bytes(1600))
        frame[16] = 1
        self.assertEqual(iptv.pcm(frame+b'1'*1600+b'metadata'),b'1'*1600)

    def test_station_picture_in_audio_transport(self):
        try:
            exe = iptv.freeview.ffmpeg()
        except ImportError:
            self.skipTest('No FFmpeg')
        cat = iptv.Catalogue(self.data)
        item = next(c for c in cat.items.values() if c['mode']=='NFM')
        with iptv.station_picture(item) as path:
            self.assertTrue(path.is_file())
            result = subprocess.run(iptv.command(item,path),input=bytes(100000),
                                    capture_output=True,check=True,timeout=8)
        self.assertFalse(path.exists())
        args = [exe,'-hide_banner','-i','pipe:0','-map','0:v:0','-frames:v','1',
                '-pix_fmt','gray','-f','rawvideo','pipe:1','-map','0:a:0','-f','null','-']
        check = subprocess.run(args,input=result.stdout,capture_output=True,check=True,timeout=8)
        self.assertRegex(check.stderr,rb'Stream #0:1(?:\[0x101\])?: Video: h264[^\n]*25 fps')
        self.assertEqual(len(check.stdout),960*540)
        self.assertGreater(max(check.stdout)-min(check.stdout),100)
        # Emby keeps this explicit mapping for previously audio-only stations.
        audio = subprocess.run([exe,'-loglevel','error','-i','pipe:0','-map','0:0',
                                '-vn','-sn','-c:a','pcm_s16le','-f','s16le','pipe:1'],
                               input=result.stdout,capture_output=True,check=True,timeout=8)
        self.assertGreater(len(audio.stdout),48000*2*2)
        with iptv.station_picture(cat.items[11]) as picture:
            self.assertIsNone(picture)

    def test_rtp_framing(self):
        result = bytearray()
        packets = rtsp.Packets(2,result.extend)
        ts = (bytes([71])+bytes(187))*9
        packets.write(ts[:77])
        packets.write(ts[77:])
        actual = bytearray()
        while result:
            marker,channel,length,version,pt = struct.unpack('!BBHBB',result[:6])
            self.assertEqual((marker,channel,version,pt),(36,2,128,33))
            self.assertEqual((length-12)%188,0)
            actual.extend(result[16:4+length])
            del result[:4+length]
        self.assertEqual(bytes(actual),ts)

    def listener(self,cls,handler):
        server = cls(('127.0.0.1',0),handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        server.host = '127.0.0.1'
        server.network = ipaddress.ip_network('127.0.0.0/24')
        server.hub = self.hub
        server.username = 'viewer'
        server.password = 'test-example!'
        server.rtsp_enabled = True
        server.catalogue = lambda:iptv.Catalogue(self.data)
        server.token = iptv.Sharing(self.hub.radio,self.data).token
        threading.Thread(target=server.serve_forever,daemon=True).start()
        return server

    def test_xtream_and_m3u_do_not_tune(self):
        server = self.listener(iptv.Server,iptv.Handler)
        self.assertFalse(server.verify_request(None,('192.168.0.1',4321)))
        def get(path):
            h = http.client.HTTPConnection(*server.server_address,timeout=2)
            h.request('GET',path,headers={'Host':server.host})
            with h.getresponse() as reply:
                return reply.status,reply.read()
        path = '/player_api.php?username=viewer&password='
        self.assertEqual(get(path+'bad')[0],401)
        self.assertEqual(json.loads(get(path+'test-example%21')[1])['user_info']['auth'],1)
        for filename in ('channels.m3u','prompt.m3u'):
            self.assertEqual(get('/playlist/'+server.token('list')+'/'+filename)[0],404)
        status,m3u = get('/tv.m3u')
        self.assertEqual(status,200)
        self.assertTrue(m3u.startswith(b'#EXTM3U url-tvg="http://127.0.0.1:8790/tv.xml"'))
        self.assertIn(b'tvg-id="11" tvg-name="TV & Music" tvg-chno="1"',m3u)
        self.assertIn('Radio CH 02 · 446.00625 MHz',m3u.decode())
        rows = ElementTree.fromstring(get('/tv.xml')[1]).findall('channel')
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[0].get('id'),'11')
        stream_list = json.loads(get(path+'test-example%21&action=get_live_streams')[1])
        for row,entry in zip(rows,stream_list):
            icon = row.find('icon').get('src')
            self.assertIn(f'tvg-logo="{icon}"'.encode(),m3u)
            self.assertEqual(entry['stream_icon'],icon)
            self.assertTrue(get('/icons/'+icon.split('/')[-1])[1].startswith(b'\x89PNG'))
        self.assertEqual(get('/icons/index.json')[0],404)
        self.assertEqual(get('/icons/../presets.json')[0],404)
        badge = '/groups/'+iptv.channel_icons.GROUPS['UK Freeview TV']
        self.assertIn(('group-logo="http://127.0.0.1:8790'+badge+'"').encode(),m3u)
        self.assertEqual(get(badge),(200,iptv.channel_icons.FILES[badge[8:]]))
        self.assertEqual(get('/groups/../home-tv.json')[0],404)
        self.assertEqual(server.emby_group_request,0)
        art = self.data/'programme-art'
        art.mkdir()
        poster = '1'*64+'.jpg'
        (art/poster).write_bytes(b'\xff\xd8\xffx')
        self.assertEqual(get('/art/'+poster),(200,b'\xff\xd8\xffx'))
        self.assertEqual(get('/radio-art/'+poster)[0],404)
        radio_art = self.data/'radio-art'
        radio_art.mkdir()
        (radio_art/poster).write_bytes(b'\xff\xd8\xffy')
        self.assertEqual(get('/radio-art/'+poster),(200,b'\xff\xd8\xffy'))
        for invalid in ('index.json','../presets.json','2'*64+'.png'):
            self.assertEqual(get('/art/'+invalid)[0],404)
            self.assertEqual(get('/radio-art/'+invalid)[0],404)
        # Simulate a powered-off save with the same host and streaming instance.
        store = PresetStore(self.data/'presets.json')
        store.path.write_text(json.dumps(dict(groups=self.groups,revision=1)))
        self.groups[0]['channels'].append(dict(name='New & live',mode='WFM',hz=101100000))
        store.transaction(dict(action='save',revision=1,groups=self.groups))
        self.assertIn(b'New & live',get('/tv.m3u')[1])
        guide = ElementTree.fromstring(get('/tv.xml')[1])
        self.assertEqual(guide.findall('channel')[-1].findtext('display-name'),'New & live')
        self.assertFalse(guide.findall("programme[@channel='11']"))
        self.assertEqual(guide.findall('programme')[-1].findtext('title'),'New & live')
        self.groups[0]['channels'].pop()
        store.transaction(dict(action='save',revision=2,groups=self.groups))
        self.assertEqual(get('/tv.m3u')[1],m3u)
        self.assertEqual(len(ElementTree.fromstring(get('/tv.xml')[1]).findall('channel')),3)
        server.host = '127.0.0.2'
        self.assertEqual(get('/tv.m3u')[0],403)
        self.assertEqual(get('/tv.xml')[0],403)
        server.emby = '127.0.0.1'
        self.assertEqual(get('/tv.m3u')[0],200)
        self.assertGreater(server.emby_playlist_request,0)
        self.assertEqual(get(badge)[0],200)
        self.assertGreater(server.emby_group_request,0)
        self.assertEqual(get('/tv.xml')[0],200)
        server.rtsp_enabled = False
        self.assertEqual(get('/tv.m3u')[0],403)
        self.assertFalse(self.hub.viewers)

    def test_hourly_radio_guide_with_utc_rollover_and_real_listings(self):
        cat = iptv.Catalogue(self.data)
        dab,pmr = list(cat.items)[1:]
        with patch('time.time',return_value=1704153599):
            root = ElementTree.fromstring(cat.xml('localhost'))
            self.assertEqual(len(root.findall('programme')),50)
            for key in (dab,pmr):
                slots = root.findall(f"programme[@channel='{key}']")
                self.assertEqual(len(slots),25)
                self.assertEqual(slots[0].get('start'),'20240101230000 +0000')
                self.assertEqual(slots[0].get('stop'),'20240102000000 +0000')
                self.assertEqual(slots[0].get('stop'),slots[1].get('start'))
                self.assertEqual(slots[0].findtext('title'),cat.items[key]['name'])
                self.assertEqual(slots[0].find('icon').get('src'),cat.icon(cat.items[key],'localhost'))
                current,following = cat.epg(key)['epg_listings']
                self.assertEqual([current['now_playing'],following['now_playing']],[1,0])
                self.assertEqual(base64.b64decode(current['title']).decode(),cat.items[key]['name'])
                self.assertEqual(current['stop_timestamp'],following['start_timestamp'])
            real = {dab:[[1704153500,1704153900,'Actual programme']]}
            with patch('freeview.Guide.schedule',return_value=real):
                slots = ElementTree.fromstring(cat.xml()).findall(f"programme[@channel='{dab}']")
                self.assertEqual([s.findtext('title') for s in slots],['Actual programme'])
            self.assertFalse(cat.epg(11)['epg_listings'])
            self.assertFalse(cat.epg(9999999)['epg_listings'])

    def test_emby_only_transport_and_access_checks(self):
        server = self.listener(iptv.Server,iptv.Handler)
        def request(path,method='GET'):
            conn = http.client.HTTPConnection(*server.server_address,timeout=4)
            conn.request(method,path,headers={'Host':server.host})
            with conn.getresponse() as response:
                return response.status,response.read()
        original = request('/tv.m3u')[1]
        self.assertNotIn(b'/emby-radio/',original)
        self.assertNotIn(b'/emby-tv/',original)
        server.emby = '127.0.0.1'
        m3u = request('/tv.m3u')[1]
        self.assertEqual(m3u.count(b'/emby-radio/'),2)
        self.assertEqual(m3u.count(b'/emby-tv/'),1)
        self.assertNotIn(b'rtsp://',m3u)
        self.assertEqual(original.splitlines()[:2],m3u.splitlines()[:2])
        self.assertEqual(server.catalogue().playlist(server),original)
        self.assertEqual([x for x in original.splitlines() if x.startswith(b'#EXTINF')],
                         [x for x in m3u.splitlines() if x.startswith(b'#EXTINF')])
        cat = server.catalogue()
        key = str(next(k for k,c in cat.items.items() if c['mode']=='NFM'))
        tv = '/emby-tv/'+server.token('tv:11')+'/11.ts'
        self.assertIn(('http://127.0.0.1:8790'+tv).encode(),m3u)
        self.assertEqual(request(tv,'HEAD')[0],200)
        self.assertEqual(request(tv,'POST')[0],403)
        self.assertEqual(request(tv.replace('emby-tv','emby-radio'))[0],403)
        self.assertEqual(request('/emby-tv/'+server.token('tv:'+key)+'/'+key+'.ts')[0],404)
        token = server.token('radio:'+key)
        path = f'/emby-radio/{token}/{key}.ts'
        self.assertIn(('http://127.0.0.1:8790'+path).encode(),m3u)
        self.assertEqual(request(path,'HEAD')[0],200)
        self.assertEqual(request(path.replace(token,server.token(key)))[0],403)
        self.assertEqual(request(path.replace(key+'.ts','11.ts'))[0],403)
        self.assertEqual(request('/emby-radio/'+server.token('radio:11')+'/11.ts')[0],404)
        self.assertEqual(request(path,'POST')[0],403)
        server.emby = '127.0.0.2'
        self.assertEqual(request(path)[0],403)
        self.assertEqual(request(tv)[0],403)
        server.emby = '127.0.0.1'
        server.rtsp_enabled = False
        self.assertEqual(request(path)[0],403)
        self.assertEqual(request(tv)[0],403)
        self.assertFalse(self.hub.viewers)

    def test_emby_can_copy_video_and_audio_without_encoding(self):
        server = self.listener(iptv.Server,iptv.Handler)
        server.emby = '127.0.0.1'
        self.hub.radio.exclusive.return_value = contextlib.nullcontext()
        cat = server.catalogue()
        key = str(next(k for k,c in cat.items.items() if c['mode']=='NFM'))
        def samples(item,data,stop,publish,report):
            while not stop.wait(.008):
                publish(bytes(1600))
        exe = iptv.freeview.ffmpeg()
        with patch('iptv.source',side_effect=samples),patch('iptv.PORT',server.server_port):
            playlist = cat.playlist(server,emby=True).decode().splitlines()
            url = next(line for line in playlist if line.endswith('/'+key+'.ts'))
            result = subprocess.run([exe,'-hide_banner','-analyzeduration','3000000',
                    '-i',url,'-t','1',
                    '-map','0:0','-map','0:1','-c','copy','-f','mpegts','pipe:1'],
                    capture_output=True,timeout=10,check=True)
        self.assertRegex(result.stderr,rb'Stream #0:0\[0x100\]: Video: h264[^\n]*progressive')
        self.assertRegex(result.stderr,rb'Stream #0:1\[0x101\]: Audio: aac[^\n]*48000 Hz')
        self.assertIn(b'#0:0 -> #0:0 (copy)',result.stderr)
        self.assertIn(b'#0:1 -> #0:1 (copy)',result.stderr)
        self.assertGreater(len(result.stdout),188*10)
        self.hub.close()

    def test_emby_tv_http_segments_start_cleanly(self):
        # Exercise the signed HTTP route with a two-track DVB-like input.
        # A scene change between segment boundaries must not move the IDRs.
        exe = iptv.freeview.ffmpeg()
        server = self.listener(iptv.Server,iptv.Handler)
        server.emby = '127.0.0.1'
        self.hub.radio.exclusive.return_value = contextlib.nullcontext()
        mux = subprocess.run([exe,'-loglevel','error','-f','lavfi','-i',
            'testsrc2=size=720x576:rate=25,setsar=64/45,negate=enable=gte(t\\,1.4)',
            '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','9',
            '-c:v','mpeg2video','-g','12','-c:a','mp2','-mpegts_service_id','11',
            '-f','mpegts','pipe:1'],check=True,timeout=15,capture_output=True).stdout
        def samples(item,data,stop,publish,report):
            self.assertTrue(item['emby_tv'])
            publish(mux)
            stop.wait(15)
        with tempfile.TemporaryDirectory() as folder, patch('iptv.source',side_effect=samples), \
                patch('iptv.PORT',server.server_port):
            url = next(line for line in server.catalogue().playlist(server,emby=True)
                       .decode().splitlines() if line.endswith('/11.ts'))
            subprocess.run([exe,'-loglevel','error','-analyzeduration','3000000',
                '-i',url,'-t','6','-map','0:0','-map','0:1','-c','copy',
                '-f','segment','-segment_time','3','-segment_format','mpegts',
                str(Path(folder)/'part%d.ts')],capture_output=True,check=True,timeout=12)
            for n in range(2):
                decoded = subprocess.run([exe,'-hide_banner','-loglevel','info','-xerror',
                    '-i',str(Path(folder)/f'part{n}.ts'),'-map','0:v','-map','0:a',
                    '-f','framecrc','pipe:1'],capture_output=True,check=True,timeout=8)
                self.assertIn(b'1024x576 [SAR 1:1 DAR 16:9]',decoded.stderr)
                self.assertEqual(decoded.stdout.count(b'\n0,'),75)
                self.assertGreater(decoded.stdout.count(b'\n1,'),125)
        self.hub.close()

    def test_xtream_login_formats_and_no_network_player(self):
        server = self.listener(iptv.Server,iptv.Handler)
        def request(path,body=None,content='application/x-www-form-urlencoded'):
            conn = http.client.HTTPConnection(*server.server_address,timeout=2)
            conn.request('GET' if body is None else 'POST',path,body,
                         headers={'Host':server.host,'Content-Type':content})
            with conn.getresponse() as response:
                return response.status,response.read()
        login = 'username=viewer&password=test-example%21'
        self.assertEqual(request('/'),(200,b'Easy SDR'))
        self.assertEqual(request('/watch/login',login)[0],404)
        self.assertEqual(request('/watch.js')[0],401)
        for path,body,mime in [
                ('/player_api.php/?'+login,None,'text/plain'),
                ('/panel_api.php?action=get_user_info',login,'application/x-www-form-urlencoded'),
                ('/player_api.php',json.dumps(dict(username='viewer',password='test-example!')),'application/json')]:
            status,payload = request(path,body,mime)
            self.assertEqual(status,200)
            info = json.loads(payload)['user_info']
            self.assertEqual((info['auth'],info['status']),(1,'Active'))
        self.assertEqual(request('/player_api.php','{"username":"viewer"}','application/json')[0],401)
        self.assertFalse(self.hub.viewers)

    def test_rtsp_explicit_auth_or_matching_key(self):
        server = self.listener(rtsp.Server,rtsp.Handler)
        for suffix,code in [('',401),('/'+server.token('22'),401),('/'+server.token('11'),200)]:
            with socket.create_connection(server.server_address,timeout=2) as client:
                client.sendall(('DESCRIBE rtsp://127.0.0.1/live/11'+suffix+' RTSP/1.0\r\nCSeq: 1\r\n\r\n').encode())
                self.assertTrue(client.recv(512).startswith(f'RTSP/1.0 {code}'.encode()))
        self.assertFalse(self.hub.viewers)

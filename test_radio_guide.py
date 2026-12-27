import base64
import datetime as dt
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import iptv
import radio_guide as radio


class RadioGuide(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.fm = dict(name='BBC R2',hz=89700000,mode='WFM')
        self.dab = dict(name='BBC Radio2',hz=225648000,mode='DAB',sid=49698)
        self.pmr = dict(name='Test',hz=446006250,mode='NFM')
        self.hour = radio.stamp('2026-06-01T00:00:00Z')
        self.image = 'https://ichef.bbci.co.uk/images/ic/480x480/test.jpg'
        self.show = dict(start=self.hour+900,end=self.hour+5400,title='Live & Local',
                         subtitle='Part 2',desc='Radio <two>',image=self.image)
        self.key = radio.station_key(self.dab)

    def test_names_are_exact_and_not_inferred_from_frequency(self):
        self.assertEqual(self.key,'bbc:bbc_radio_two')
        self.assertEqual(radio.station_key(self.fm),self.key)
        self.assertEqual(radio.station_key(dict(self.dab,name='BBC Radio 1Xtra')),'bbc:bbc_1xtra')
        for c in (dict(self.pmr,name='BBC R2'),dict(self.fm,name='89.7 FM'),
                  dict(self.fm,name='BBC Radio 22'),dict(self.fm,hz=174000000)):
            self.assertFalse(radio.station_key(c))
        self.assertFalse(radio.allowed('https://ichef.bbci.co.uk.example.com/file.jpg'))
        self.assertFalse(radio.allowed('http://127.0.0.1/'))

    def test_radio_picker_uses_current_cached_programme_only(self):
        stations = [self.fm,self.dab,dict(self.pmr,name='BBC R 2'),dict(self.fm,name='88.8 FM')]
        self.assertEqual(radio.now_playing(self.data,stations),{})
        following = dict(self.show,start=self.show['end'],end=self.hour+7200,title='Next')
        (self.data/'radio-guide.json').write_text(json.dumps({
            self.key:dict(events=[self.show,following],expires=0)}))
        with patch('radio_guide.fetch',side_effect=AssertionError()):
            for when,title in [(899,None),(900,'Live & Local'),(5400,'Next'),(7200,None)]:
                with patch('time.time',return_value=self.hour+when):
                    expected = {'BBC R2':title,'BBC Radio2':title} if title else {}
                    self.assertEqual(radio.now_playing(self.data,stations),expected)

    def test_gaps_at_partial_hours_and_overnight(self):
        shows = [self.show,dict(self.show,start=self.hour+7200,end=self.hour+8200)]
        slots = list(radio.slots({self.key:dict(events=shows)},self.fm,self.hour+999,3))
        self.assertEqual([(a-self.hour,b-self.hour) for a,b,_,_ in slots],
                         [(0,900),(900,5400),(5400,7200),(7200,8200),(8200,10800)])
        self.assertEqual(slots[2][2],'BBC R2')
        overnight = dict(self.show,start=self.hour-3600)
        self.assertEqual(next(radio.slots({self.key:dict(events=[overnight])},self.fm,self.hour))[0],
                         self.hour-3600)

    def test_offline_xmltv_and_now_next_share_real_programmes(self):
        (self.data/'presets.json').write_text(json.dumps(dict(groups=[dict(
            name='Radio',channels=[self.fm,self.dab,self.pmr])])))
        (self.data/'radio-guide.json').write_text(json.dumps({self.key:dict(events=[self.show],expires=0)}))
        folder = self.data/'radio-art'
        folder.mkdir()
        poster = radio.picture_name(self.image)+'.jpg'
        (folder/poster).write_bytes(b'jpeg')
        cat = iptv.Catalogue(self.data)
        self.assertEqual(len(cat.items),3)
        with patch('time.time',return_value=self.hour+1200),patch('radio_guide.fetch',side_effect=AssertionError()):
            root = ET.fromstring(cat.xml('localhost'))
            for key,item in cat.items.items():
                slots = root.findall(f"programme[@channel='{key}']")
                if item['mode']=='NFM':
                    self.assertEqual(len(slots),25)
                    self.assertTrue(all(x.findtext('title')=='Test' for x in slots))
                    continue
                self.assertEqual(slots[1].findtext('title'),'Live & Local')
                self.assertEqual(slots[1].findtext('sub-title'),'Part 2')
                self.assertEqual(slots[1].findtext('desc'),'Radio <two>')
                self.assertTrue(slots[1].find('icon').get('src').endswith('/radio-art/'+poster))
                current,following = cat.epg(key)['epg_listings']
                self.assertEqual(current['now_playing'],1)
                self.assertEqual(base64.b64decode(current['description']),b'Radio <two>')
                self.assertEqual(base64.b64decode(following['title']).decode(),item['name'])
            (folder/poster).unlink()
            node = ET.fromstring(cat.xml('localhost')).findall('programme')[1]
            self.assertIn('/icons/',node.find('icon').get('src'))

    def test_provider_contracts(self):
        data = dict(data=[dict(service_id='bbc_radio_two',start='2026-06-01T01:00:00+01:00',
                    end='2026-06-01T02:00:00+01:00',titles=dict(primary='Test',secondary='Guest'),
                    synopses=dict(medium='Episode'),image_url=self.image.replace('480x480','{recipe}'))])
        with patch('radio_guide.fetch',return_value=json.dumps(data)):
            self.assertEqual(next(radio.rows('bbc','bbc_radio_two',None)),
                             (self.hour,self.hour+3600,'Test','Episode',self.image,'Guest'))
            self.assertFalse(list(radio.rows('bbc','bbc_radio_one',None)))
        page = '<div class="day"><h2 data-tabname="Mon">Monday 01 June</h2><li class="show no-url"><div class="time">10pm - 2am</div><p class="name no_url">A &amp; B</p></li>'
        with patch('radio_guide.fetch',return_value=page):
            e = next(radio.rows('global','classicfm.com',dt.date(2026,6,1)))
            self.assertEqual(e[:3],(self.hour-10800,self.hour+3600,'A & B'))
        page = '{"schedule":{"data":{"today":[{"title":"Test","start":"2026-06-01T00:00:00Z","duration":3600}]},"stationCode":"abr"}}'
        with patch('radio_guide.fetch',return_value=page):
            self.assertEqual(next(radio.rows('rayo','absolute-radio:abr',None))[:3],
                             (self.hour,self.hour+3600,'Test'))
            self.assertFalse(list(radio.rows('rayo','wrong:xyz',None)))

    def test_refresh_deduplicates_pauses_and_preserves_cached_shows(self):
        stop = threading.Event()
        previous = dict(events=[self.show],expires=0)
        with patch('radio_guide.fetch',side_effect=TimeoutError()),patch.object(stop,'wait',return_value=False):
            result = radio.update(self.key,previous,self.hour,stop,lambda:False)
            self.assertEqual(result['events'],previous['events'])
        with patch('time.time',return_value=self.hour),patch('radio_guide.update',
                   return_value=dict(events=[self.show],expires=self.hour+3600)) as update, \
                patch('radio_guide.save_picture') as save,patch.object(stop,'wait',return_value=False):
            radio.refresh(self.data,[self.fm,self.dab],stop,lambda:True)
            update.assert_not_called()
            radio.refresh(self.data,[self.fm,self.dab],stop)
            update.assert_called_once()
            save.assert_called_once()
            self.assertEqual(radio.load(self.data)[self.key]['events'],[self.show])

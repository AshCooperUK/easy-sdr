"""Offline EIT, local poster cache and XMLTV integration checks."""
import base64
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import freeview
import iptv
import programme
from test_freeview import table


def descriptor(tag,raw):
    return bytes([tag,len(raw)])+raw


def event(title,desc):
    return descriptor(77,b'eng'+bytes([len(title)])+title+bytes([len(desc)])+desc)


class GuideMetadata(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        self.channels = [dict(name='Station',sid=5,hz=554000000,number=1)]
        (self.data/'freeview.json').write_text(json.dumps(self.channels))
        self.path = self.data/'freeview-guide.json'
        self.now = int(time.time())

    def test_broadcast_metadata_survives_restart_and_panel_format_is_unchanged(self):
        raw = event(b'My Series',b'Title & description (S2 Ep3/10)')+descriptor(84,b'\x30\x00')
        raw += descriptor(85,b'GBR\x09')+descriptor(78,b'\x00eng\x00\x05Extra')
        detail = bytes([0,5,0xc9,0x58,0,0,0,0,0x30,0,0x80,len(raw)])
        guide = freeview.Guide(self.channels,self.path)
        guide.section(18,table(0x4e,5,bytes([0,1,0,2,1,0x4e])+detail+raw))
        guide.save(946684801)
        restored = freeview.Guide(self.channels,self.path)
        self.assertEqual(restored.snapshot(946684801)[5][0],[946684800,946686600,'My Series'])
        self.assertEqual(restored.details[5,946684800,'My Series'],
            dict(desc='Title & description (S2 Ep3/10) Extra',age=12,season=2,episode=3,genre='Entertainment'))

    def test_legacy_schedule_and_offline_xml(self):
        start = self.now-10
        info = dict(desc='Episode & story',season=3,episode=4,age=12,genre='Comedy')
        self.path.write_text(json.dumps({'5':[[start,start+1200,'My Series',info],
                                             [start+1200,start+2400,'Old listing']]}))
        folder = self.data/'programme-art'
        folder.mkdir()
        name = 'a'*64+'.jpg'
        (folder/name).write_bytes(b'\xff\xd8\xff')
        (folder/'index.json').write_text(json.dumps({'tv:My Series':dict(poster=name,
            summary='Series summary',source='https://www.tvmaze.com/shows/1',genres=['Comedy'])}))
        cat = iptv.Catalogue(self.data)
        with patch('programme.fetch',side_effect=AssertionError('live HTTP during export')):
            first,second = ET.fromstring(cat.xml('localhost')).findall('programme')
            self.assertEqual(first.findtext('desc'),info['desc'])
            self.assertEqual(first.findtext('episode-num'),"2.3.")
            self.assertEqual(first.findtext('rating/value'),'12+')
            self.assertEqual(first.find('icon').get('src'),'http://localhost:8790/art/'+name)
            self.assertEqual([c.text for c in first.findall('category')],['Series','Comedy'])
            self.assertEqual(second.findtext('title'),'Old listing')
            self.assertIsNone(second.find('icon'))
            self.assertEqual(base64.b64decode(cat.epg(5)['epg_listings'][0]['description']).decode(),info['desc'])

    def test_shared_series_and_movie_title(self):
        title = 'The Inbetweeners'
        episode = dict(season=3,episode=3,desc="Will's Dilemma: A double date.")
        self.assertEqual(programme.query(title,episode),'tv:The Inbetweeners')
        self.assertEqual(programme.query(title,dict(year='2011')),'film:2011:The Inbetweeners Movie')
        self.assertEqual(programme.query(title+' 2',{}),'film:2014:The Inbetweeners 2')
        node = ET.Element('programme')
        programme.describe(node,episode,{},'')
        self.assertEqual(node.findtext('sub-title'),"Will's Dilemma")
        self.assertEqual(node.findtext('category'),'Series')
        self.assertEqual(node.findtext('episode-num'),'2.2.')

    def test_specific_film_match_and_no_misleading_poster(self):
        title,info = freeview.event_info(event(b'The Film',b'(2021) One film.'))
        self.assertEqual(programme.query(title,info),'film:2021:The Film')
        with patch('programme.fetch',return_value=b'{"title":"The Film","description":"1988 film"}'):
            self.assertFalse(programme.film(title,'2021'))
        with patch('programme.fetch',return_value=b'[{"show":{"name":"My Series Extra","language":"English"}}]'):
            self.assertFalse(programme.show('My Series'))
        self.assertEqual(programme.query('New: Test...',{}),'')
        self.assertEqual(programme.query('News',{}),'tv:News')
        self.assertEqual(programme.query('Test',{'episode':1,'year':'2020'}),'tv:Test')
        self.assertFalse(programme.allowed('https://static.tvmaze.com.example.com/bad.jpg'))
        self.assertFalse(programme.ART.fullmatch('../index.json'))

    def test_bbc_film_year_and_adaptations(self):
        info = dict(genre='Movie / Drama',desc='A film. Also in HD. [2013] [S,AD]')
        freeview.film_year('The Invisible Woman',info)
        self.assertEqual(info['year'],'2013')
        info = dict(desc='David Tennant and Patrick Stewart star in a film.')
        freeview.film_year('Hamlet',info)
        self.assertEqual(info['year'],'2009')
        other = dict(desc='A different production.')
        freeview.film_year('Hamlet',other)
        self.assertNotIn('year',other)

    def test_cache_reused_offline_and_failed_lookup_preserves_existing_art(self):
        stop = threading.Event()
        self.path.write_text(json.dumps({'5':[[self.now,self.now+3600,'One']]}))
        row = dict(url='https://www.tvmaze.com/shows/1',name='One',language='English',
                   image=dict(medium='https://static.tvmaze.com/image.jpg'),summary='<i>Plot</i>')
        with patch('programme.fetch',side_effect=[json.dumps([dict(show=row)]).encode(),b'\xff\xd8\xffx']) as fetch:
            programme.refresh(self.data,stop,1)
            programme.refresh(self.data,stop,1)
            self.assertEqual(fetch.call_count,2)
        saved = programme.index(self.data)
        self.assertEqual(saved['tv:One']['summary'],'Plot')
        saved['tv:One']['expires'] = 0
        (self.data/'programme-art'/'index.json').write_text(json.dumps(saved))
        with patch.dict(programme._retry,{}), patch('programme.fetch',side_effect=TimeoutError()):
            programme.refresh(self.data,stop,1)
        self.assertEqual(programme.index(self.data)['tv:One']['poster'],saved['tv:One']['poster'])

    def test_film_without_release_year_and_series_special_have_separate_keys(self):
        self.assertEqual(programme.query("Mrs Brown's Boys D'Movie",{'genre':'Movie / Drama'}),
                         "film:2014:Mrs. Brown's Boys D'Movie")
        self.assertEqual(programme.query("Mrs Brown's Boys: New Year Special",{}),
                         "tv:Mrs Brown's Boys")
        self.assertEqual(programme.query('A Film',{'genre':'Movie / Drama'}),'film::A Film')
        self.assertEqual(programme.query('A Drama',{'genre':'Movie / Drama','episode':4}),'tv:A Drama')

    def test_future_art_ready_before_programme_change(self):
        now = self.now
        rows = [[now-100,now+600,'Current'],[now+600,now+1800,'Next'],
                [now+1800,now+2700,'Later']]
        rows.extend([now+3600*i,now+3600*i+900,'Repeats'] for i in range(1,50))
        self.path.write_text(json.dumps({'5':rows}))
        self.assertEqual(programme.wanted(self.data),['tv:Current','tv:Next','tv:Later','tv:Repeats'])
        poster = 'a'*64+'.jpg'
        def lookup(key,folder):
            (folder/poster).write_bytes(b'poster')
            return dict(poster=poster)
        stop = threading.Event()
        with patch('programme.lookup',side_effect=lookup), patch.object(stop,'wait',return_value=False):
            self.assertTrue(programme.refresh(self.data,stop,2))
        cat = iptv.Catalogue(self.data)
        before = ET.fromstring(cat.xml('localhost')).findall('programme')
        with patch('time.time',return_value=now+601), patch('programme.fetch',side_effect=AssertionError()):
            current = ET.fromstring(cat.xml('localhost')).find('programme')
            self.assertEqual(current.findtext('title'),'Next')
            self.assertEqual(current.find('icon').get('src'),before[1].find('icon').get('src'))

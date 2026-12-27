"""Offline EIT, local poster cache and XMLTV integration checks."""
import base64
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import freeview
import freeview_art
import iptv
import programme
from test_freeview import table
from PIL import Image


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

    def test_film_year_in_page_title_or_introduction(self):
        page = dict(title='Twister (1996 film)',description='American film by Jan de Bont',
                    thumbnail={'source':'https://upload.wikimedia.org/twister.jpg'})
        with patch('programme.fetch',return_value=json.dumps(page)) as get:
            self.assertEqual(programme.film('Twister','1996')['image'],page['thumbnail']['source'])
            self.assertTrue(get.call_args.args[0].endswith('Twister_(1996_film)'))
        self.assertFalse(programme.film_page_matches(page,'Twister','1989'))
        self.assertFalse(programme.film_page_matches(page,'Twisters','1996'))
        page = dict(title='Peter Pan',description='Film directed by P. J. Hogan',
                    extract='Peter Pan is a 2003 fantasy adventure film.')
        self.assertTrue(programme.film_page_matches(page,'Peter Pan','2003'))
        self.assertFalse(programme.film_page_matches(page,'Peter Pan','1953'))
        page.update(type='disambiguation')
        self.assertFalse(programme.film_page_matches(page,'Peter Pan','2003'))
        self.assertFalse(programme.film_page_matches(dict(title='Twister',description='A tornado',
            extract='A tornado was the subject of a 1996 film.'),'Twister','1996'))
        self.assertEqual(programme.query('Great Expectations (1946)',dict(year='1946')),
                         'film:1946:Great Expectations')

    def test_series_variants_share_posters_without_renaming_listings(self):
        for title in ('ITV Racing: Live from Kempton','ITV Racing Live: Chepstow'):
            self.assertEqual(programme.query(title,{}),'tv:ITV Racing')
        self.assertEqual(programme.query('ITV Racing: The Opening Show',{}),'tv:ITV Racing: The Opening Show')
        self.assertEqual(programme.query("New: World's Strongest Man 2026",{}),"tv:World's Strongest Man")
        self.assertEqual(programme.query('Live: NFL on 5: San Francisco...',{}),'tv:NFL on 5')
        self.assertEqual(programme.query('EastEnders Omnibus',{}),'tv:EastEnders')
        title = 'ITV Racing: Live from Kempton'
        self.path.write_text(json.dumps({'5':[[self.now,self.now+3600,title]]}))
        folder = self.data/'programme-art'
        folder.mkdir()
        name = 'c'*64+'.jpg'
        (folder/name).write_bytes(b'poster')
        (folder/'index.json').write_text(json.dumps({'tv:ITV Racing':{'poster':name}}))
        listing = ET.fromstring(iptv.Catalogue(self.data).xml('localhost')).find('programme')
        self.assertEqual(listing.findtext('title'),title)
        self.assertTrue(listing.find('icon').get('src').endswith(name))

    def test_retry_old_film_misses_once_and_preserve_art_on_partial_result(self):
        self.path.write_text(json.dumps({'5':[[self.now,self.now+3600,'Twister',{'year':'1996'}]]}))
        folder = self.data/'programme-art'
        folder.mkdir()
        key = 'film:1996:Twister'
        path = folder/'index.json'
        path.write_text(json.dumps({key:dict(expires=self.now+3600)}))
        stop = threading.Event()
        with patch('programme.lookup',return_value={}) as lookup, patch.object(stop,'wait',return_value=False):
            programme.refresh(self.data,stop)
            programme.refresh(self.data,stop)
            lookup.assert_called_once_with(key,folder)
        name = 'a'*64+'.jpg'
        (folder/name).write_bytes(b'poster')
        path.write_text(json.dumps({key:dict(expires=0,poster=name)}))
        with patch('programme.lookup',return_value={'genres':['Movie']}), patch.object(stop,'wait',return_value=False):
            programme.refresh(self.data,stop)
        self.assertEqual(programme.index(self.data)[key]['poster'],name)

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

    def test_freeview_covers_match_channel_title_and_time(self):
        url = 'https://images.metadata.sky.com/pd-image/8e21ea5f-f912-4cfa-8696-a11ec39cd451/cover'
        feed = f'''<tv><channel id="5.uk"><display-name>5 HD</display-name></channel>
            <programme channel="5.uk" start="20260704210000 +0100">
            <title>Live: NFL on 5: San Francisco 49ers</title><icon src="{url}"/></programme></tv>'''.encode()
        rows = freeview_art.listings(feed,{'5'},lambda:False)
        stamp = 1783195200  # 4 July 2026 at 20:00 UTC
        text = 'Live: NFL on 5: San Francisco...'
        self.assertEqual(freeview_art.match(rows,'Channel 5',stamp,text),url+'?w=480')
        self.assertFalse(freeview_art.match(rows,'5+1',stamp,text))
        self.assertFalse(freeview_art.match(rows,'5',stamp+3600,text))
        self.assertFalse(freeview_art.match(rows,'5',stamp,'NFL on 5: Philadelphia...'))
        self.assertFalse(freeview_art.match(rows,'5',stamp,'NFL...'))
        rows['5'][str(stamp)].append(['nflon5sanfrancisco49ers',False,'different'])
        self.assertFalse(freeview_art.match(rows,'5',stamp,text))
        self.assertNotEqual(freeview_art.channel('ITV Quiz'),freeview_art.channel('ITV1'))
        self.assertFalse(freeview_art.image_url(url.replace('.com/','.com.example.org/')))
        with self.assertRaises(ValueError):
            freeview_art.listings(b'<!DOCTYPE tv><tv/>',set(),lambda:False)
        with self.assertRaises(ValueError):
            freeview_art.download('https://127.0.0.1/test',lambda:False)

    def test_cover_download_once_and_export_offline_per_broadcast(self):
        title = 'Live: NFL on 5: San Francisco...'
        times = [self.now+i*3600 for i in range(3)]
        self.path.write_text(json.dumps({'5':[[s,s+3600,title] for s in times]}))
        folder = self.data/'programme-art'
        folder.mkdir()
        key = programme.query(title,{})
        path = folder/'index.json'
        path.write_text(json.dumps({key:dict(summary='Original',expires=self.now+3600)}))
        url = 'https://images.metadata.sky.com/pd-image/8e21ea5f-f912-4cfa-8696-a11ec39cd451/cover'
        entries = ''.join(f'<programme channel="x.uk" start="{time.strftime("%Y%m%d%H%M%S +0000",time.gmtime(t))}">'
                          f'<title>{title}</title><icon src="{url}"/></programme>' for t in times[:2])
        feed = f'<tv><channel id="x.uk"><display-name>Station</display-name></channel>{entries}</tv>'.encode()
        payload = io.BytesIO()
        Image.new('RGB',(90,120)).save(payload,format='JPEG')
        stop = threading.Event()
        with patch.object(stop,'wait',return_value=False), patch('freeview_art.download',
                side_effect=[feed,payload.getvalue()]) as fetch:
            programme.fill_gaps(self.data,stop,lambda:True)
            fetch.assert_not_called()
            programme.fill_gaps(self.data,stop,lambda:False)
            programme.fill_gaps(self.data,stop,lambda:False)
            cat = iptv.Catalogue(self.data)
            a,b,c = ET.fromstring(cat.xml('localhost')).findall('programme')
            self.assertEqual(fetch.call_count,2)
        self.assertEqual(a.findtext('desc'),'Original')
        self.assertEqual(a.find('icon').get('src'),b.find('icon').get('src'))
        self.assertIsNone(c.find('icon'))
        self.assertTrue((folder/a.find('icon').get('src').rsplit('/',1)[1]).is_file())
        cache = programme.index(self.data)
        cache[key]['poster'] = 'f'*64+'.png'
        path.write_text(json.dumps(cache))
        with patch('freeview_art.schedule',side_effect=AssertionError('primary already cached')):
            programme.fill_gaps(self.data,stop,lambda:False)
            for item in ET.fromstring(cat.xml('localhost')).findall('programme'):
                self.assertTrue(item.find('icon').get('src').endswith(cache[key]['poster']))

    def test_failed_cover_is_never_advertised(self):
        self.path.write_text(json.dumps({'5':[[self.now,self.now+3600,'Sport']]}))
        rows = {'station':{str(self.now):[['sport',False,'unused']]}}
        stop = threading.Event()
        with patch.object(stop,'wait',return_value=False), patch('freeview_art.schedule',return_value=rows), \
                patch('freeview_art.download',return_value=b'\xff\xd8\xffbad image') as fetch:
            programme.fill_gaps(self.data,stop,lambda:False)
            programme.fill_gaps(self.data,stop,lambda:False)
            self.assertEqual(fetch.call_count,1)
        node = ET.fromstring(iptv.Catalogue(self.data).xml('localhost')).find('programme')
        self.assertIsNone(node.find('icon'))

    def test_cover_download_yields_to_live_tv_and_defers_rate_limited_event(self):
        self.path.write_text(json.dumps({'5':[[self.now,self.now+3600,'Sport']]}))
        rows = {'station':{str(self.now):[['sport',False,'unused']]}}
        busy = threading.Event()
        stop = threading.Event()
        def schedule(*args):
            busy.set()
            return rows
        with patch('freeview_art.schedule',side_effect=schedule), patch('freeview_art.image') as fetch:
            self.assertTrue(programme.fill_gaps(self.data,stop,busy.is_set))
            fetch.assert_not_called()
        error = programme.HTTPError('unused',429,'Limited',{'Retry-After':'3600'},None)
        with patch('freeview_art.schedule',return_value=rows), patch('freeview_art.image',side_effect=error) as fetch:
            with self.assertRaises(programme.HTTPError):
                programme.fill_gaps(self.data,stop,lambda:False)
            programme.fill_gaps(self.data,stop,lambda:False)
            self.assertEqual(fetch.call_count,1)

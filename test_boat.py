import json,io,shutil,subprocess,threading,time,unittest
from datetime import datetime,timezone
from types import SimpleNamespace
from unittest.mock import patch,Mock
import boat,test_plane

class AIS(unittest.TestCase):
    def test_static_and_dynamic(self):
        r=boat.Reports()
        a=dict(mmsi=232000001,type=1,lat=53,lon=1,course=0,heading=511,speed=0,status=0,channel="B")
        r.ingest(a,100)
        r.ingest(dict(mmsi=232000001,type=5,shipname="TEST SHIP@@ ",shiptype=70,to_bow=25,to_stern=5,
                      destination="NORWICH",month=1,day=2,hour=0,minute=1),140)
        r.ingest(dict(a,lat=91,lon=181),150)
        v,=r.result(200)["vessels"]
        self.assertEqual((v['pos'],v['stamp'],v['length'],v['type'],v['name'],v['eta']),([53,1],100,30,70,'TEST SHIP','01-02 00:01'))
        self.assertIsNone(v["heading"])
        self.assertEqual(v["speed"],0)
        self.assertEqual(r.result(1001)["vessels"],[])
        r.ingest(dict(a,type=18,channel="A",speed=102.3,course=360),1005)
        v,=r.result(1006)['vessels']
        self.assertEqual((v['name'],v['channel'],v['speed'],v['course']),('TEST SHIP','A',None,None))

    def test_not_vessels(self):
        r=boat.Reports()
        for t in (4,9,21,8,12,14):
            r.ingest(dict(type=t,mmsi=232000001,lat=53,lon=1),100)
        self.assertFalse(r.result(110)['vessels'])

    @unittest.skipUnless(shutil.which(boat.decoder()),'AIS-catcher decoder')
    def test_decoder(self):
        s="AIVDM,1,1,,A,15Muq?P0000G?t@E>4p@0?vN0<0u,0"
        check=0
        for b in s.encode():check^=b
        out=subprocess.run([boat.decoder(),'-r','TXT','.','-M','DT','-o','5'],
              input=('!'+s+'*%02X\r\n'%check).encode(),capture_output=True,timeout=8,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        r=boat.Reports()
        r.reader(io.BytesIO(b'bad line\n'+out.stdout))
        ship,=r.result(time.time())['vessels']
        self.assertEqual(ship['id'],'366967102')
        self.assertEqual(ship['channel'],'A')
        self.assertAlmostEqual(ship['pos'][0],37.0845,3)

    def test_online(self):
        def ship(t):return dict(geometry=dict(coordinates=[1,52]),properties=dict(
            mmsi=232000001,position_at=datetime.fromtimestamp(t,timezone.utc).isoformat(),
            type=60,sog=0,cog=12,name='TEST'))
        result=boat.vessels(dict(features=[None,ship(950),ship(990),ship(700)]),1000)
        row,=result['vessels']
        self.assertEqual((row['pos'],row['stamp'],row['type'],row['speed']),([52,1],990,60,0))
        self.assertFalse(boat.vessels(dict(features=[ship(1)]),1000)['vessels'])

    def test_bounds_cache_and_rate(self):
        feed=boat.Online()
        for box in ([0,0,91,10],[1,1,2,float('nan')],[0,0,30,50],[2,1,1,2],[True,1,2,2]):
            with self.assertRaises(ValueError):feed.lookup(box)
        with patch('boat.urlopen') as url:
            url.return_value.__enter__.return_value.read.return_value=b'{"features":[]}'
            b=[52,0,54,3]
            self.assertIs(feed.lookup(b),feed.lookup(b))
            self.assertEqual(feed.lookup([52,0,54,4])['status'],'delay')
            url.assert_called_once()
            self.assertTrue(url.call_args.args[0].full_url.startswith('https://ais.openwaters.io/v1/vessels?'))

    def test_receiver_ownership(self):
        setup=test_plane.PlaneMode()
        setup.setUp()
        self.addCleanup(setup.doCleanups)
        ais=boat.Tracker(SimpleNamespace(hub=setup.hub))
        self.addCleanup(ais.release)
        with patch('boat.subprocess.Popen') as start,patch('boat.threading.Thread') as worker:
            start.return_value.poll.return_value=None
            setup.radio.tabs={'another':1}
            self.assertEqual(ais.snapshot()['status'],'busy')
            setup.radio.tabs={}
            self.assertEqual(ais.snapshot()['status'],'starting')
            self.assertEqual(ais.snapshot()['status'],'live')
            self.assertEqual(setup.tracker.snapshot()['status'],'busy')
            dev=setup.hub.settings()['receivers'][0]
            self.assertEqual((dev['activity'],dev['frequencies']),('Boat mode',[161975000,162025000]))
            self.assertIn('-d:0',start.call_args.args[0])
            start.assert_called_once()
            ais.release()
            start.return_value.terminate.assert_called_once()
            self.assertFalse(setup.radio.tv_active)


class VesselPhotos(unittest.TestCase):
    def setUp(self):
        self.key='235080274'
        self.url='https://openvesselphotos.org/v1/mmsi/'+self.key
        self.photo=dict(n=1,urls=dict(mmsi=self.url+'/photos/1.jpg'),attribution='Photo: A / Open Vessel Photos, CC BY 2.0',
                        source='https://commons.wikimedia.org/wiki/File:Test.jpg')
        self.record=dict(mmsi=self.key,wikidata=dict(imo='9419175'),photos=[self.photo])

    def test_exact_and_late_imo(self):
        with patch('flights.fetch',return_value=self.record) as get:
            initial=boat.vessel_photo(self.key)
            get.assert_called_once_with(self.url)
            self.assertEqual(initial['credit'],self.photo['attribution'])
            self.assertEqual(initial['image'],self.url+'/photos/1.jpg?size=800')
            self.assertEqual(initial['link'],self.photo['source'])
            self.assertEqual(initial,boat.vessel_photo(self.key,9419175))
            self.assertEqual({},boat.vessel_photo(self.key,9241061))
            self.record['mmsi']='310627000'
            self.assertEqual({},boat.vessel_photo(self.key))

    def test_no_arbitrary_input(self):
        with patch('flights.fetch') as lookup:
            for invalid in ('235080274/',None,1234,{},'000000000','235080274?'):
                self.assertEqual({},boat.vessel_photo(invalid))
            self.assertEqual({},boat.vessel_photo(self.key,'../../'))
            lookup.assert_not_called()

    def test_no_photo_or_bad_link(self):
        for result in (None,{},dict(mmsi=self.key,photos=[],related=[self.record]),
                       dict(self.record,photos=[dict(self.photo,urls={'mmsi':'https://example.com/e.jpg'})]),
                       dict(self.record,photos=[dict(self.photo,attribution=None)])):
            with patch('flights.fetch',return_value=result):
                self.assertEqual({},boat.vessel_photo(self.key))
        self.photo['source']='javascript:alert()'
        with patch('flights.fetch',return_value=self.record):
            self.assertEqual(self.url+'/photos/1.jpg',boat.vessel_photo(self.key)['link'])

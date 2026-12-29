import unittest,tempfile,json,time
from pathlib import Path
from unittest.mock import patch
import flights

class Flights(unittest.TestCase):
    def test_traffic_classification(self):
        def flag(addr,**raw):
            return flights.identify(dict(id=addr),raw).get('mil')
        self.assertIs(flag('716FFD'),False)
        self.assertIs(flag('43C04E',dbFlags=0),True)
        self.assertIs(flag('716FFD',dbFlags=1),True)
        self.assertIs(flag('000000',dbFlags=0),False)
        self.assertIsNone(flag('000000',t='A320'))
        self.assertIsNone(flag('000000',dbFlags=-1))

    def test_known_airframes(self):
        self.assertEqual(flights.airframe('716FFD'),('A21N',False))
        self.assertEqual(flights.airframe('43C04E'),('C17',True))
        self.assertNotIn('mil',flights.identify({'id':'~AAAFFF'}))
        self.assertTrue(flights.identify({'id':'000000'},{'dbFlags':1})['mil'])

    def test_world(self):
        s=['716ffd',' SVA128 ',None,96,100,1,52,3048,False,100,300,-1]
        d={'time':100,'states':[s,s[:5]+[None]+s[6:],s[:3]+[-300]+s[4:]]}
        rows=list(flights.world_rows(d))
        self.assertEqual(len(rows),1)
        a=rows[0]
        self.assertEqual((a['pos'],a['alt'],a['speed'],a['climb'],a['age']),([52,1],10000,194,-197,4))
        self.assertEqual(a['type'],'A21N')
        with patch('flights.next_world',0),patch('flights.world_result',{}),patch('flights.get',return_value=dict(d,time=int(time.time()))) as req:
            self.assertTrue(flights.world()['world'])
            flights.world()
            req.assert_called_once()

    def test_world_extended(self):
        s=['4d2223','RYR2236','Malta',96,100,1,52,None,False,100,300,-1,None,3048,'0421',False,0]
        a,=flights.world_rows(dict(time=100,states=[s]))
        self.assertEqual((a['alt_geom'],a['alt'],a['geometric'],a['source'],a['squawk']),(10000,10000,True,'ADS-B','0421'))
        s[7]=0
        a,=flights.world_rows(dict(time=100,states=[s]))
        self.assertEqual(a['alt'],0)
        self.assertNotIn('geometric',a)

    def test_offline_register(self):
        with patch('flights.get',side_effect=AssertionError):
            a=flights.register('4D2223')
            self.assertEqual((a['reg'],a['serial'],a['year']),('9H-QEK','44830',None))
            self.assertEqual(flights.register('000000'),{})
            with self.assertRaises(ValueError):flights.register('../abc')

    def test_location(self):
        with tempfile.TemporaryDirectory() as t,patch('flights.get',return_value={'result':dict(latitude=52,longitude=1)}) as req:
            root=Path(t)
            flights.station(root,dict(action='set',postcode='sw1a 1aa'))
            self.assertEqual(flights.station(root,dict(action='get')),dict(pos=[52,1]))
            with self.assertRaises(ValueError):flights.station(root,dict(action='set',postcode='../'))
            req.assert_called_once()
            self.assertIsNone(flights.station(root,dict(action='remove'))['pos'])

    def test_route(self):
        with patch('flights.fetch',side_effect=[{'Type':'A321'},{'route':'EGCC-OEJN'},{},{}]):
            route=flights.details('716FFD','SVA128')['route']
            self.assertEqual([r[0] for r in route],['MAN','JED'])
            self.assertTrue(all(len(r)>=4 for r in route))
        with patch('flights.fetch',return_value={}):
            self.assertEqual([r[0] for r in flights.details('123456','QTR8140')['route']],['MIA','DOH'])
        with self.assertRaises(ValueError):flights.details('AA1234','ABC/12')

    def test_selected_photo(self):
        photo=dict(image="https://airport-data.com/images/aircraft/thumbnails/001/901/001901207.jpg",
                   link="https://airport-data.com/aircraft/photo/001901207",photographer="Photo author")
        with patch("flights.fetch",return_value=dict(status=200,data=[photo])) as req:
            for addr in ["~40809A","000000",None,"../abc","G-PJCN"]:
                self.assertEqual(flights.aircraft_photo(addr),{})
            req.assert_not_called()
            r=flights.aircraft_photo("40809A")
            self.assertEqual(r,dict(image=photo["image"],link=photo["link"],author="Photo author"))
            req.assert_called_once_with("https://airport-data.com/api/ac_thumb.json?m=40809A")

    def test_no_or_unsafe_photo(self):
        for response in [None,{},dict(status=404),dict(status=200,data=[]),
                         dict(status=200,data=[dict(image="https://other.example/test.jpg",
                         link="javascript:alert(1)",photographer="Someone")])]:
            with patch("flights.fetch",return_value=response):
                self.assertEqual(flights.aircraft_photo("40809A"),{})

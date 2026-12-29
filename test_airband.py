from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import flights


class NearbyAirband(TestCase):
    def test_codes(self):
        import plane
        for value,want in [('0042','0042'),(0,'0000'),(701,'0701'),('7890',None),(None,None)]:
            row=plane.traffic(dict(aircraft=[dict(hex='40621D',seen=0,squawk=value)]))[0]
            self.assertEqual(row.get('squawk'),want)
            s=['40621d','BAW314',None,96,100,1,52,3000,False,90,300,1,None,None,value]
            world=next(flights.world_rows(dict(states=[s],time=100)))
            self.assertEqual(world.get('squawk'),want)

    def test_designators(self):
        self.assertEqual([flights.carrier_hz(c) for c in (118000,118005,118010,118015,118025,119355)],
                         [118000000,118000000,118008333,118016667,118025000,119350000])

    def test_distance_order_and_services(self):
        places = flights.nearby([52.675,1.283])
        self.assertEqual(places[0]['code'],'EGSH')
        self.assertEqual(sorted(r['nm'] for r in places),[r['nm'] for r in places])
        self.assertTrue(all(r['nm']<=50 for r in places))
        self.assertNotIn('EGLL',[r['code'] for r in places])
        tower,approach,*_ = places[0]['channels']
        self.assertEqual(tower,[124255,'Tower',124250000])
        self.assertEqual(approach,[119355,'Approach / Radar / LARS',119350000])
        self.assertFalse(flights.nearby([0,0]))
        for code,name,y,x,channels in flights.airband_catalog():
            self.assertEqual(len(channels),len({r[0] for r in channels}))
            for key,_ in channels:
                self.assertTrue(118000000<=flights.carrier_hz(key)<137000000)

    def test_move_and_clear(self):
        with TemporaryDirectory() as root, patch('flights.get') as get:
            def request(action='get'):
                return flights.station(Path(root),{'action':action,'airband':True,'postcode':'SW1A 1AA'})['nearby']
            self.assertEqual(request(),[])
            get.return_value={'result':{'latitude':51.50,'longitude':-0.14}}
            self.assertIn('EGLL',[r['code'] for r in request('set')])
            get.return_value={'result':{'latitude':52.675,'longitude':1.283}}
            self.assertEqual(request('set')[0]['code'],'EGSH')
            self.assertEqual(request()[0]['code'],'EGSH')
            self.assertEqual(get.call_count,2)
            self.assertEqual(request('remove'),[])
            self.assertEqual(request(),[])

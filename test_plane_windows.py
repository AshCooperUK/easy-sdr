import time, unittest
from unittest.mock import patch
from plane_windows import Receiver
import plane

class WindowsFields(unittest.TestCase):
    def test_values(self):
        rx=Receiver.__new__(Receiver)
        rx.traffic={};rx.messages=0
        def add(tc,**fields):rx.update(dict(icao='4D2223',typecode=tc,**fields),100)
        def read(at=101):
            with patch('plane_windows.time.monotonic',return_value=at):
                return plane.traffic(rx.snapshot())[0]
        add(4,category=3,callsign='TEST123')
        add(11,altitude=30000)
        add(19,geo_minus_baro=550,vertical_rate=0,vr_source='GNSS',airspeed=295,airspeed_type='IAS')
        add(28,squawk='0421')
        add(29,selected_heading=0,baro_pressure_setting=1013.2,selected_altitude=34000,selected_altitude_source='FMS')
        a=read()
        self.assertEqual([a[k] for k in ('alt','alt_geom','climb','squawk','nav_heading','nav_qnh','nav_altitude_fms','category','source','ias')],
                         [30000,30550,0,'0421',0,1013.2,34000,'A3','ADS-B',295])
        self.assertNotIn('alt_geom',read(115))
        add(21,altitude=30500)
        self.assertEqual(read()['alt'],30000)
        self.assertEqual(read()['alt_geom'],30500)
        self.assertNotIn('squawk',read(148))
        add(6,groundspeed=0)
        self.assertEqual(read()['alt'],'ground')

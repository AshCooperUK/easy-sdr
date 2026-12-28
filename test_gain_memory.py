"""Radio gain learning uses artificial power levels, never live recordings."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from gain_memory import GainHistory, STABLE_BLOCKS, profile_key
from receiver import DEFAULT_PLAN, RFHeadroom
from national import groups

GAINS = [0, 7.7, 15.7, 22.9, 29.7, 36.4]
CB,US,CEPT = [tuple((c['hz'],c['mode']) for c in g['channels']) for g in groups()[1:4]]


class TestGainMemory(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder=Path(folder.name)
        self.history=self.load()
        self.writes=0

    def load(self,device='test'):
        return GainHistory(self.folder,device)

    def tune(self,plan=CB,manual=None):
        control=RFHeadroom(plan,GAINS,manual)
        self.history.restore(control,plan)
        return control

    def write(self,fn,data):
        self.writes+=1
        fn(data)

    def feed(self,control,level,n):
        raw=np.full(2048,128,dtype='u1')
        raw[::2]=128+level
        samples=(raw.astype('f')-127.5).view('complex64')
        for _ in range(n):
            changed=control.adjust(raw,samples)
            self.history.observe(control,self.write,changed=changed)

    def test_quiet_steps_then_reload_and_overload(self):
        control=self.tune()
        self.feed(control,127,2)
        self.assertEqual(control.setting,7.7)
        self.feed(control,2,192)
        self.assertEqual(control.setting,22.9)
        self.assertFalse(self.history.path.exists())
        self.feed(control,18,STABLE_BLOCKS-1)
        self.assertEqual(self.writes,0)
        self.feed(control,18,240)
        self.assertEqual(self.writes,1)
        self.history=self.load()
        control=self.tune()
        self.assertEqual(control.setting,22.9)
        self.assertIsNone(control.manual)
        self.feed(control,127,2)
        self.assertEqual(control.setting,15.7)
        self.feed(control,30,STABLE_BLOCKS)
        self.assertEqual(self.load().saved[profile_key(CB)],15.7)

    def test_repeated_short_windows_and_device_isolation(self):
        self.feed(self.tune(US),127,2)
        for _ in range(12):
            self.feed(self.tune(US),2,8)
            self.assertEqual(self.tune(CEPT).setting,'auto')
        for _ in range(6):
            self.feed(self.tune(US),20,8)
        self.history=self.load()
        self.assertEqual(self.tune(US).setting,15.7)
        self.assertEqual(self.tune(CEPT).setting,'auto')
        self.assertEqual(self.tune(CB).setting,'auto')
        self.assertEqual(self.tune(DEFAULT_PLAN).setting,'auto')
        changed=tuple((hz,mode,True) for hz,mode in reversed(US))
        self.assertEqual(self.tune(changed).setting,15.7)
        self.assertEqual(self.tune(US[:-1]).setting,'auto')
        self.history=self.load('other')
        self.assertEqual(self.tune(US).setting,'auto')

    def test_manual_and_auto_do_not_poison_history(self):
        self.feed(self.tune(),25,100)
        self.assertFalse(self.history.path.exists())
        c=self.tune()
        self.feed(c,127,2)
        self.feed(c,25,100)
        manual=self.tune(manual=30)
        self.feed(manual,127,150)
        self.assertEqual(manual.setting,29.7)
        self.assertEqual(self.tune().setting,7.7)
        self.assertEqual(self.writes,1)

    def test_broadcast_gain_still_reacts_to_a_single_burst(self):
        plan=((89000000,'WFM'),)
        c=self.tune(plan)
        self.feed(c,127,1)
        self.feed(c,12,80)
        self.history=self.load()
        c=self.tune(plan)
        self.assertEqual(c.setting,29.7)
        self.feed(c,127,1)
        self.assertLess(c.setting,29.7)

    def test_dab_requires_stations_and_rechecks_level(self):
        plan=((225648000,'DAB',1234),)
        c=self.tune(plan)
        self.assertTrue(c.calibrate_dab(np.array([40,215])))
        self.history.observe(c,self.write,decoded=False)
        self.assertEqual(self.writes,0)
        self.history.observe(c,self.write,decoded=True)
        self.history=self.load()
        other=self.tune(((225648000,'DAB',4321),))
        self.assertEqual(c.setting,other.setting)
        self.assertTrue(other.calibrating)
        self.assertTrue(other.calibrate_dab(np.array([127,128])))
        self.assertFalse(self.tune(((380000000,'RF'),)).profile_key)

    def test_damaged_history_or_disk_failure_does_not_stop_reception(self):
        self.history.path.write_text('not valid JSON')
        with self.assertLogs(level='WARNING'):
            self.history=self.load()
        control=self.tune()
        self.assertEqual(control.setting,'auto')
        self.feed(control,127,2)
        with patch('gain_memory.os.replace',side_effect=OSError('full')),self.assertLogs(level='WARNING'):
            self.feed(control,12,100)
        self.assertEqual(control.setting,7.7)
        self.assertEqual(self.history.path.read_text(),'not valid JSON')
        self.assertEqual(len(list(self.folder.iterdir())),1)

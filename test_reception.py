"""Adaptive Freeview tests using synthetic transport errors, never live USB."""
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock

import freeview
import programme
from reception import Reception, AUTO, LOW


class MonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.mon = Reception(self.data,554000000)
        self.mon.switched(LOW)
        self.mon.begin(0)
        self.now = 1

    def sample(self, errors=0, gap=False):
        self.now += 2.1
        return self.mon.observe(self.now,100000,errors,gap)

    def test_by_frequency_persistence_and_recovery(self):
        for _ in range(3):
            self.assertIsNone(self.sample())
        self.assertEqual(Reception(self.data,554000000).preferred,LOW)
        self.assertIsNone(Reception(self.data,602000000).preferred)
        for _ in range(2):
            self.assertIsNone(self.sample(100))
        self.assertEqual(self.sample(100),AUTO)
        self.mon.switched(AUTO)
        self.mon.begin(self.now)
        self.now += 1
        for _ in range(3):
            self.assertIsNone(self.sample())
        self.assertEqual(Reception(self.data,554000000).preferred,AUTO)
        self.assertIsNone(Reception(self.data,602000000).preferred)

    def test_concurrent_multiplexes_keep_both_gain_profiles(self):
        other = Reception(self.data,602000000)
        other.switched(AUTO)
        self.mon.remember(0)
        other.remember(0)
        self.assertEqual(Reception(self.data,554000000).preferred,LOW)
        self.assertEqual(Reception(self.data,602000000).preferred,AUTO)

    def test_rollback_and_cooldown(self):
        for _ in range(3):
            target = self.sample(100)
        self.assertEqual(target,AUTO)
        self.mon.switched(AUTO)
        self.mon.begin(self.now)
        self.now += 1
        for _ in range(3):
            target = self.sample(120)
        self.assertEqual(target,LOW)
        self.mon.switched(LOW)
        self.mon.begin(self.now)
        self.now += 1
        for _ in range(10):
            self.assertIsNone(self.sample(100))
        self.assertFalse(self.mon.path.exists())

    def test_spikes_and_usb_drops_do_not_change_gain(self):
        for errors,gap in [(100,False),(0,False),(1,False),(50,True),(5,False),(0,False)]:
            self.assertIsNone(self.sample(errors,gap))
        self.assertFalse(self.mon.path.exists())

    def test_no_tuner_writes_during_active_usb(self):
        device = MagicMock()
        active = []
        stop = threading.Event()
        usb = device.async_stream.return_value
        usb.__enter__.side_effect = lambda: active.append(1) or usb
        usb.__exit__.side_effect = lambda *args: active.clear()
        packet = SimpleNamespace(data=(bytes([71,0,0,16])+bytes(184))*3,sequence=1)
        usb.read.return_value = packet
        device.i2c_gate.side_effect = lambda _: self.assertFalse(active)
        with patch.dict(sys.modules,{'sdrnative':MagicMock()}), patch.object(
                self.mon,'observe',side_effect=[AUTO,None]):
            blocks = freeview.monitored_blocks(device,stop,self.mon)
            self.assertTrue(next(blocks))
            self.assertTrue(next(blocks))
            stop.set()
            blocks.close()
        self.assertEqual(device.async_stream.call_count,2)
        self.assertEqual(device.i2c_write_reg.call_count,2)
        self.assertEqual(self.mon.profile,AUTO)

    def test_live_guide_drops_backlog_and_artwork_defers(self):
        entered,release = threading.Event(),threading.Event()
        def slow(*args):
            entered.set()
            release.wait(2)
        guide = MagicMock()
        guide.update.side_effect = slow
        with freeview.live_guide(guide,None) as offer:
            offer(b'x')
            self.assertTrue(entered.wait(1))
            for _ in range(200):
                offer(b'x')
            release.set()
        self.assertLessEqual(guide.update.call_count,5)
        with patch('programme.wanted',side_effect=AssertionError('TV active')):
            self.assertTrue(programme.refresh(self.data,threading.Event(),busy=lambda:True))

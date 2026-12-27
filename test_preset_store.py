import tempfile
import unittest
from pathlib import Path

from preset_store import PresetStore


def group(hz=27_780_000, slot=19, star=False):
    channel = dict(name="Road", hz=hz, mode="NFM", star=star)
    return dict(name="CB", channels=[None]*(slot-1)+[channel])


class TestPresetStore(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"presets.json"
        self.store = PresetStore(self.path)
        self.first, _ = self.store.transaction(dict(action="join", groups=[group()]))

    def test_dab_stations_share_frequency_and_keep_shortcuts(self):
        one = dict(name="Radio 1",hz=225648000,mode="DAB",sid=49697,star=True,quick=[2])
        two = dict(name="Radio 4",hz=225648000,mode="DAB",sid=49700,star=False)
        g = dict(name="UK DAB Radio",channels=[one,two])
        saved,_ = self.store.transaction(dict(action='save',revision=1,groups=[g]))
        loaded,_ = PresetStore(self.path).transaction(dict(action='join'))
        self.assertEqual(loaded['groups'],[g])
        for bad in [dict(two,sid=49697),dict(two,mode="AM"),dict(two,sid=False),
                    dict(two,sid=65536),dict(two,sid=0)]:
            with self.assertRaises(ValueError):
                self.store.transaction(dict(action='save',revision=saved['revision'],
                                            groups=[dict(g,channels=[one,bad])]))

    def test_restart_and_new_browser(self):
        state, changed = PresetStore(self.path).transaction(dict(action="join", groups=[group(slot=1)]))
        self.assertFalse(changed)
        self.assertEqual(state, self.first)
        self.assertEqual(state["groups"][0], group())

    def test_merge_legacy_and_repeat(self):
        join = dict(action="join", groups=[group(star=True)], migrate=True)
        state, _ = self.store.transaction(join)
        self.assertEqual(state["groups"], [group(star=True)])
        other = dict(action="join", groups=[group(slot=40)], migrate=True)
        state, _ = self.store.transaction(other)
        self.assertEqual(state["groups"], [group(star=True), dict(group(slot=40), name="CB (2)")])
        self.assertEqual(self.store.transaction(other), (state, False))

    def test_stale_edits_do_not_overwrite(self):
        save = dict(action="save", revision=self.first["revision"], groups=[group(slot=40)])
        state, _ = self.store.transaction(save)
        with self.assertRaises(ValueError):
            self.store.transaction(dict(save, groups=[group()]))
        self.assertEqual(self.store.transaction(dict(action="join")), (state, False))

    def test_shared_quick_buttons_above_40(self):
        bank = group(slot=205)
        bank["channels"][-1]["quick"] = [1, 3]
        state, _ = self.store.transaction(dict(action="save", revision=self.first["revision"], groups=[bank]))
        self.assertEqual(PresetStore(self.path).transaction(dict(action="join"))[0]["groups"], [bank])
        for invalid in ([3], [5], [True], [2, 2], "1"):
            other = group()
            other["channels"][-1]["quick"] = invalid
            with self.assertRaises(ValueError):
                self.store.transaction(dict(action="save", revision=state["revision"],
                                            groups=[bank, dict(other, name="Other")]))
        self.assertEqual(self.store.transaction(dict(action="join")), (state, False))

    def test_invalid_edits_do_not_overwrite(self):
        for channels in ([None]*40, [None, {}], group(slot=1)["channels"]*2):
            with self.assertRaises(ValueError):
                self.store.transaction(dict(action="save", revision=self.first["revision"],
                                            groups=[dict(name="CB", channels=channels)]))
        self.assertEqual(self.store.transaction(dict(action="join")), (self.first, False))

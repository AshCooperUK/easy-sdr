import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from national import groups, consolidate, channel, open_store
from receiver import decoder, BLOCK, RATE, AUDIO
from scanner import parse_plan
from preset_store import PresetStore
from rds import ProgrammeService


def rds_group(pi,segment,pair,version_b=False):
    def block(data,offset):
        rem=data<<10
        while rem.bit_length()>10:
            rem ^= 0x5b9<<(rem.bit_length()-11)
        return format((data<<10)|(rem^offset),'026b')
    return (block(pi,252)+block(segment+(2048 if version_b else 0),408)+
            block(pi if version_b else 0,848 if version_b else 360)+
            block(int.from_bytes(pair,'big'),436))


class TestNational(unittest.TestCase):
    def test_rds_name_from_fm_subcarrier(self):
        text=b'Test FM '
        bits=''.join(rds_group(12345,i,text[2*i:2*i+2],i%2) for i in range(4))*4
        signs=np.cumprod([1 if bit=='0' else -1 for bit in bits])
        receiver=ProgrammeService()
        for step in range(33):
            t=(np.arange(8000)+step*8000)/250000
            phase=1187.5*t+.17
            signal=signs[phase.astype(int)]*np.sin(2*np.pi*phase)*np.cos(2*np.pi*57000*t+.6)
            receiver.feed(signal)
        self.assertEqual(receiver.name,'Test FM')

    def test_rds_rejects_bad_checks_and_mixed_stations(self):
        receiver=ProgrammeService()
        for i in range(4):
            group=rds_group(44 if i<3 else 55,i,b'AA')
            receiver.read_bits([int(c) for c in group])
        invalid=rds_group(44,3,b'BB')
        receiver.read_bits([int(c) for c in invalid[:-1]]+[1-int(invalid[-1])])
        self.assertFalse(receiver.name)
        receiver.read_bits([int(c) for c in invalid])
        self.assertEqual(receiver.name,'AAAAAABB')

    def test_dab_station_list(self):
        dab = [g for g in groups() if any(c and c['mode']=='DAB' for c in g['channels'])]
        self.assertEqual([g['name'] for g in dab],['UK DAB Radio'])
        stations = dab[0]['channels']
        self.assertGreater(len(stations),40)
        self.assertEqual(len({s['sid'] for s in stations}),len(stations))
        self.assertTrue(all(s['name'] and s['mode']=='DAB' for s in stations))

    def test_groups(self):
        banks={g['name']:g['channels'] for g in groups()}
        self.assertEqual(len(banks),18)
        presets=[c for bank in banks.values() for c in bank if c]
        self.assertEqual(len(presets),500)
        self.assertFalse(any(c.get('quick') or c['star'] for c in presets))
        self.assertEqual(len(banks['UK FM Radio']),34)
        self.assertEqual(len(banks['UK DAB Radio']),106)
        self.assertEqual(len(banks['ATC']),5)
        self.assertTrue(all(c['mode']=='AM' for c in banks['ATC']))
        self.assertTrue(all(any(ch) for ch in banks.values()))
        self.assertEqual(sum(map(bool,banks['UK Marine'])),91)
        self.assertEqual(sum(map(bool,banks['UK Amateur radio'])),65)
        self.assertEqual(banks['UK Marine'][59]['name'],'Marine 60')
        self.assertIsNone(banks['UK Marine'][69])
        self.assertEqual(banks['UK Marine'][87]['name'],'Marine 88')
        self.assertEqual(banks['UK Marine'][88]['name'],'Coast 01')
        self.assertEqual(banks['UK Amateur radio'][30]['name'],'RV46')
        self.assertEqual(banks['UK Amateur radio'][48]['name'],'U272')
        self.assertEqual([c['hz'] for c in banks['UK CB · 27/81']],
                         list(range(27601250,27991251,10000)))
        self.assertEqual([c['hz'] for c in banks['US CB · AM'][22:25]],[27255000,27235000,27245000])
        self.assertEqual(banks['UK Marine'][15]['hz'],156800000)
        self.assertEqual(banks['UK Land Search & Rescue'][0]['hz'],86312500)
        self.assertTrue(all(not c['name'] and c['mode']=='RF' for c in banks['UK Emergency services']))
        self.assertEqual([name for name in banks if name.startswith('UK FM Radio')],['UK FM Radio'])
        self.assertEqual(banks['UK FM Radio'][0]['mode'],'WFM')

    def test_merge_preserves_custom_entries(self):
        fav = dict(channel(156025000, 'My channel'),star=True,quick=[2])
        banks = [dict(name='UK Marine · 01-28',channels=[channel(156050000)]+[None]*27+[channel(150000000)]),
                 dict(name='UK Marine · 60-88',channels=[fav]),
                 dict(name='UK Marine · Coast & marinas',channels=[channel(160650000)])]
        result = consolidate(banks)
        self.assertEqual(result[0]['channels'][59],fav)
        self.assertEqual(result[0]['channels'][-1]['hz'],150000000)
        self.assertEqual(consolidate(result),result)

    def test_first_start_and_preservation_after_update(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'presets.json'
            store=open_store(path)
            self.assertTrue(path.exists())
            initial,changed=store.transaction(dict(action='join'))
            self.assertFalse(changed)
            self.assertEqual(initial['groups'],groups())
            custom=[dict(name='My bank',channels=[dict(channel(446006250),quick=[3])])]
            saved,_=store.transaction(dict(action='save',revision=initial['revision'],groups=custom))
            self.assertEqual(open_store(path).transaction(dict(action='join')),(saved,False))

    def test_ignore_old_web_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            store=PresetStore(Path(directory)/'presets.json',groups)
            join=dict(action='join',migrate=True,groups=[dict(groups()[0],name='Old')])
            first,_=store.transaction(join)
            self.assertEqual(first['groups'],groups())
            self.assertEqual(store.transaction(join),(first,False))

    def test_wide_audio(self):
        plan=[[98500000,'WFM'],[98600000,'WFM']]+[None]*14
        rx=decoder(parse_plan(json.dumps(plan)))
        rng=np.random.default_rng(0)
        audio=[]
        for k in range(7):
            t=(np.arange(BLOCK)+k*BLOCK)/RATE
            x=np.exp(2j*np.pi*(98500000-rx.center)*t+40j*np.sin(2000*np.pi*t))
            frame=rx.frame(x+.01*rng.standard_normal(BLOCK))
            self.assertTrue(frame[16])
            audio.append(np.frombuffer(frame[672:2272],'<i2'))
        samples=np.concatenate(audio[1:])
        tone=np.argmax(abs(np.fft.rfft(samples)))*AUDIO/len(samples)
        self.assertAlmostEqual(tone,1000)
        self.assertGreater(np.std(samples),3000)

    def test_silent_modes(self):
        rng=np.random.default_rng(42)
        noise=rng.standard_normal(BLOCK)+1j*rng.standard_normal(BLOCK)
        for mode in ['DAB','RF']:
            rx=decoder(parse_plan(json.dumps([[225648000,mode]]+[None]*15)))
            frame=rx.frame(noise,monitor=True)
            self.assertEqual(sum(frame[16:32]),0)
            self.assertEqual(len(frame),688)
            self.assertLess(frame[-16],12)
            if mode=='DAB':
                blocks=rng.standard_normal((26,1000))+1j*rng.standard_normal((26,1000))
                x=np.hstack((blocks[:,-246:],blocks)).flatten()[:BLOCK]
            else:
                x=noise+np.exp(2j*np.pi*0.075*np.arange(BLOCK))
            frame=rx.frame(x,monitor=True)
            self.assertEqual(sum(frame[16:32]),0)
            self.assertGreater(frame[-16],16)
            self.assertEqual(len(frame),688)

    def test_separate_silent_streams(self):
        for mode in ['DAB','RF','WFM']:
            with self.assertRaises(ValueError):
                parse_plan(json.dumps([[98000000,mode],[98100000,'NFM']]+[None]*14))

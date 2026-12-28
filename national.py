"""National receive presets in integer Hz. See Frequencies.md for scope and sources."""
from datetime import datetime
import json
from pathlib import Path

from preset_store import PresetStore, validate_groups


def channel(hz, name='', mode='NFM'):
    return dict(hz=hz, name=name, mode=mode, star=False)


def grid(first, step, count, mode='NFM'):
    return [channel(first+i*step, mode=mode) for i in range(count)]


# Positions are one-based. Marine ship channels keep their published numbers
# (including the gap at 70). Coast and marina frequencies have separate roles.
SPLIT_BANKS = {
    'UK Marine': [('UK Marine · 01-28', 1), ('UK Marine · 60-88', 60),
                  ('UK Marine · Coast & marinas', 89)],
    'UK Amateur radio': [('UK Amateur radio · 2 m', 1), ('UK Amateur · 2 m repeaters', 31),
                         ('UK Amateur · 70 cm', 49)],
}


def consolidate(banks):
    """Join the former national banks, keeping custom entries and all metadata."""
    result = validate_groups(banks)
    for title, parts in SPLIT_BANKS.items():
        names = [name for name, _ in parts]
        by_name = {g['name']: g for g in result}
        if title in by_name or not all(name in by_name for name in names):
            continue
        slots, extras = [], []
        end = {1:28,60:88,89:123} if title=='UK Marine' else {1:30,31:48,49:65}
        for name, start in parts:
            for i, item in enumerate(by_name[name]['channels']):
                if not item:
                    continue
                number = start+i
                if start == 60 and number >= 70:
                    number += 1
                if number > end[start]:
                    extras.append(item)
                    continue
                slots.extend([None]*max(0,number-len(slots)))
                slots[number-1] = item
        slots.extend(extras)
        first = next(i for i,g in enumerate(result) if g['name'] in names)
        result = [g for g in result if g['name'] not in names]
        result.insert(first,dict(name=title,channels=slots))
    return validate_groups(result)


def groups():
    result = []

    def add(name, channels):
        result.append(dict(name=name, channels=channels))

    add('UK PMR446', grid(446_006_250, 12_500, 16))
    add('UK CB · 27/81', grid(27_601_250, 10_000, 40))
    # FCC channel order is intentionally non-monotonic around channels 23-25.
    cb = [26965,26975,26985,27005,27015,27025,27035,27055,27065,27075,
          27085,27105,27115,27125,27135,27155,27165,27175,27185,27205,
          27215,27225,27255,27235,27245,27265,27275,27285,27295,27305,
          27315,27325,27335,27345,27355,27365,27375,27385,27395,27405]
    add('US CB · AM', [channel(k*1000, mode='AM') for k in cb])
    add('CEPT CB · FM', [channel(k*1000) for k in cb])

    # Build the original ranges, then use the same numbering as existing libraries.
    add('UK Marine · 01-28', [channel(i*50000+156000000,
        {16:'16 · Distress / calling',13:'13 · Navigation'}.get(i, f'Marine {i:02}'))
        for i in range(1,29)])
    add('UK Marine · 60-88', [channel(156025000+(i-60)*50000, f'Marine {i}')
        for i in range(60,89) if i != 70])
    coast = [(i,160600000+50000*i) for i in [1,2,3,4,5,7,18,19,20,21,22,23,24,25,26,27,28]]
    coast += [(i,160625000+50000*(i-60)) for i in [60,61,62,63,64,65,66,78,79,80,81,82,83,84,85,86]]
    add('UK Marine · Coast & marinas',
        [channel(hz,f'Coast {i:02}'+(' · MSI' if i in (62,63,64) else '')) for i,hz in coast]
        + [channel(157850000,'Marina M'),channel(161425000,'Marina M2')])
    add('UK Aviation', [channel(135475000,'SafetyCom','AM'),
        channel(121500000,'Civil guard','AM'),channel(123100000,'SAR coordination','AM'),
        channel(132650000,'SAR helicopters','AM')])
    for title,first,count,prefix,offset,calling in [
        ('UK Amateur radio · 2 m',145200000,30,'V',16,145500000),
        ('UK Amateur · 2 m repeaters',145575000,18,'RV',46,None),
        ('UK Amateur · 70 cm',433400000,17,'U',272,433500000)]:
        add(title,[channel(first+i*12500,prefix+str(offset+i)+(' · Calling' if first+i*12500==calling else ''))
                   for i in range(count)])
    add('ISS · Amateur downlinks',[channel(145800000,'ISS voice'),channel(437800000,'ISS repeater')])

    # Starter stations include regional services. Find local updates reception for each installation.
    add('UK FM Radio',[channel(hz,name,'WFM') for name,hz in [
        ('88.8 FM', 88800000),
        ('BBC R2', 89700000),
        ('BBC R3', 91900000),
        ('BBC R4', 94100000),
        ('BBC Nrfk', 95100000),
        ('95.6 FM', 95600000),
        ('96.2 FM', 96200000),
        ('98.3 FM', 98300000),
        ('BBC R1', 99300000),
        ('99.9 FM', 99900000),
        ('Classic', 101500000),
        ('Heart', 102400000),
        ('Grt Hits', 103200000),
        ('104.4 FM', 104400000),
        ('106.1 FM', 106100000),
        ('106.4 FM', 106400000),
        ('87.9 FM', 87900000),
        ('90.1 FM', 90100000),
        ('90.9 FM', 90900000),
        ('91.1 FM', 91100000),
        ('92.1 FM', 92100000),
        ('92.7 FM', 92700000),
        ('92.9 FM', 92900000),
        ('93.1 FM', 93100000),
        ('94.9 FM', 94900000),
        ('96.7 FM', 96700000),
        ('97.1 FM', 97100000),
        ('97.5 FM', 97500000),
        ('98.1 FM', 98100000),
        ('100.5 FM', 100500000),
        ('104.5 FM', 104500000),
        ('105.1 FM', 105100000),
        ('105.5 FM', 105500000),
        ('107.5 FM', 107500000),
    ]])
    add('UK DAB Radio',[dict(channel(hz,name,'DAB'),sid=sid) for name,hz,sid in [
        ('Absolute 00s', 211648000, 52673),
        ('Absolute 80s', 216928000, 51416),
        ('Absolute 90s', 216928000, 51906),
        ('Absolute Country', 216928000, 52455),
        ('Absolute Radio', 222064000, 49600),
        ('Absolute Rock', 216928000, 51145),
        ('BBC AsianNetwork', 225648000, 49718),
        ('BBC Radio1', 225648000, 49697),
        ('BBC Radio1Anthms', 225648000, 49709),
        ('BBC Radio1Dance', 225648000, 49705),
        ('BBC Radio1Xtra', 225648000, 49706),
        ('BBC Radio2', 225648000, 49698),
        ('BBC Radio3', 225648000, 49699),
        ('BBC Radio3Unwind', 225648000, 49710),
        ('BBC Radio4', 225648000, 49700),
        ('BBC Radio4Extra', 225648000, 49708),
        ('BBC Radio5Live', 225648000, 49701),
        ('BBC Radio5SX', 225648000, 49704),
        ('BBC Radio6Music', 225648000, 49707),
        ('BBCRadioNorfolk', 211648000, 51505),
        ('BBC Suffolk', 213360000, 51761),
        ('BBC WorldService', 225648000, 49720),
        ('BFBS UK', 216928000, 50656),
        ('Boom Radio UK', 216928000, 50671),
        ('Broadland', 211648000, 50261),
        ('Capital Anthems', 216928000, 51964),
        ('Capital Chill', 211648000, 50422),
        ('Capital DANCE', 222064000, 51693),
        ('Capital UK', 222064000, 50650),
        ('Capital XTRA', 222064000, 50043),
        ('CapXTRA Reloaded', 216928000, 52457),
        ('Classic FM', 222064000, 49825),
        ('ClassicFM Calm', 211648000, 51967),
        ('Fix Radio', 216928000, 52698),
        ('Fun Kids', 213360000, 53208),
        ('GB News Radio', 222064000, 50416),
        ('GenX Suffolk', 213360000, 50932),
        ('Gold Radio UK', 222064000, 52968),
        ('Grt Hits Norfolk', 211648000, 52197),
        ('Grt Hits Rad 60s', 216928000, 53242),
        ('Grt Hits Rad 70s', 222064000, 49731),
        ('Grt Hits Rad 80s', 222064000, 49732),
        ('Grt Hits Suffolk', 213360000, 52973),
        ('Heart 00s', 222064000, 51699),
        ('Heart 10s', 211648000, 51966),
        ('Heart 70s', 222064000, 51945),
        ('Heart 80s', 222064000, 49628),
        ('Heart 90s', 222064000, 52201),
        ('Heart Dance', 222064000, 53224),
        ('Heart Love', 211648000, 52474),
        ('Heart Musicals', 211648000, 52473),
        ('Heart Norfolk', 211648000, 50028),
        ('Heart Suffolk', 213360000, 50540),
        ('Heart UK', 222064000, 53201),
        ('Heart Xmas', 222064000, 50413),
        ('Hits Radio 00s', 222064000, 49734),
        ('Hits Radio 90s', 222064000, 49733),
        ('Hits Radio Chil', 216928000, 52966),
        ('Hits Radio Nflk', 211648000, 51682),
        ('Hits Radio Pride', 211648000, 51948),
        ('Hits Radio Suflk', 213360000, 52223),
        ('Jazz FM', 216928000, 51927),
        ('Kerrang!', 216928000, 50895),
        ('KISS', 222064000, 50624),
        ('KISS DANCE', 211648000, 52723),
        ('KISSTORY', 222064000, 53222),
        ('KISSTORY R&B', 216928000, 53241),
        ('KISS XTRA', 211648000, 52689),
        ('LBC', 222064000, 49346),
        ('LBC News', 222064000, 51434),
        ('Magic Classical', 216928000, 52710),
        ('Magic Musicals', 216928000, 51946),
        ('Magic Radio', 222064000, 49350),
        ('Magic Soul', 216928000, 50137),
        ('Magic Xmas', 222064000, 49375),
        ('Mellow Magic', 216928000, 50648),
        ('Nation 70s', 213360000, 49901),
        ('Nation 80s', 211648000, 49903),
        ('Nation 90s', 213360000, 49914),
        ('Nation Suffolk', 213360000, 51683),
        ('Planet Rock', 216928000, 51160),
        ('PremierChristian', 216928000, 52440),
        ('Premier Praise', 216928000, 52696),
        ('Radio X', 222064000, 50381),
        ('Radio X 90s', 211648000, 52477),
        ('Radio X Chilled', 211648000, 52478),
        ('Radio X Class Rk', 216928000, 50678),
        ('Smooth 70s', 211648000, 52476),
        ('Smooth 80s', 216928000, 51963),
        ('Smooth Chill', 222064000, 51691),
        ('Smooth Country', 211648000, 52713),
        ('Smooth Norfolk', 211648000, 51666),
        ('Smooth Relax', 222064000, 50427),
        ('Smooth Soul', 211648000, 52475),
        ('Smooth Suffolk', 213360000, 50906),
        ('Smooth UK', 222064000, 50880),
        ('Sunrise Radio UK', 216928000, 51672),
        ('Talk', 216928000, 51947),
        ('talkSPORT', 222064000, 49344),
        ('talkSPORT 2', 216928000, 49624),
        ('Times Radio', 216928000, 49368),
        ('UCB 1', 222064000, 50378),
        ('UCB 2', 222064000, 52184),
        ('Virgin Chilled', 216928000, 51430),
        ('Virgin Legends', 216928000, 51174),
        ('Virgin Radio', 216928000, 50136),
    ]])
    add('UK Business radio · Simple UK',[channel(hz,f'Simple UK {i:02}') for i,hz in enumerate([
        77687500,86337500,86350000,86362500,86375000,164050000,164062500,169087500,169312500,
        173050000,173062500,173087500,449312500,449400000,449475000,458787500,458800000,
        458812500,458825000],1)])
    add('UK PMSE · Event talkback',[channel(hz,f'Talkback {i:02}') for i,hz in enumerate([
        86675000,139550000,139575000,148575000,148725000],1)])
    add('UK PMSE · Wireless microphones',[channel(173800000+i*200000,f'Mic {i+1}','WFM') for i in range(7)])
    add('UK Emergency services · Distress',[
        channel(121500000,'Air distress','AM'),channel(156800000,'Marine 16 · Distress'),
        channel(156000000,'Coastguard SAR'),channel(160600000,'Coastguard SAR · Coast')])
    # Power-only views of the two published allocations, not talkgroups.
    add('UK Emergency services',[
        channel(base*1000000+i*500000+250000,mode='RF')
        for base in (380,390) for i in range(10)])
    add('UK Military · Air guard',[channel(243000000,'Military air guard','AM')])
    add('UK Land Search & Rescue',[channel(86312500,'Land SAR · 86.31250')])
    add('ATC',[channel(hz,name,'AM') for name,hz in [
        ('Anglia Radar', 125275000),
        ('Norfolk Radar / LARS & Approach', 119355000),
        ('Norfolk Director', 128330000),
        ('Norfolk Tower', 124255000),
        ('Norfolk ATIS', 128630000),
    ]])
    return consolidate(result)


def open_store(path):
    """Make the initial library available to streaming before any browser connects."""
    store = PresetStore(path,groups)
    if not store.path.exists():
        store.transaction(dict(action='join'))
    return store


if __name__=='__main__':
    import sys
    if sys.argv[1:] != ['--replace-local']:
        raise SystemExit('Stop the local scanner, then use --replace-local to back up and replace all groups.')
    root=Path(__file__).resolve().parent/'.scanner-data'
    store=PresetStore(root/'presets.json')
    revision=0
    defaults=groups()
    if store.path.exists():
        old=json.loads(store.path.read_text(encoding='utf-8'))
        revision=old['revision']
        backup=root/('groups-before-national-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.json')
        with backup.open('x',encoding='utf-8') as out:
            json.dump(dict(version=2,groups=validate_groups(old['groups'])),out,indent=2,ensure_ascii=False)
        print('Backup:',backup)
    state,_=store.transaction(dict(action='save',groups=defaults,revision=revision))
    print(len(state['groups']),'groups,',sum(bool(c) for g in defaults for c in g['channels']),'presets')

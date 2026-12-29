"""Build the offline Plane mode index from the two public domain OurAirports CSV files.
Run python build_airband.py airports.csv airport-frequencies.csv in the source folder.
Source https://ourairports.com/data/ — community data, not for navigation.
"""
import csv
import gzip
import json
from pathlib import Path
import re
import sys
from decimal import Decimal, InvalidOperation

SERVICES = {
    "TWR":"Tower", "TOWER":"Tower", "TWR 1":"Tower 1", "TWR 2":"Tower 2",
    "APP":"Approach", "APP VHF":"Approach", "APP/DEP":"Approach / Departure",
    "RAD/APP":"Approach / Radar", "APP/RAD":"Approach / Radar",
    "TWR/APP/DEP":"Tower / Approach / Departure", "DEP":"Departure",
    "DIR":"Director", "RADAR":"Radar", "RDR":"Radar", "RAD":"Radar",
    "LARS":"Radar / LARS", "GND":"Ground", "GRN":"Ground",
    "CLD":"Delivery", "DEL":"Delivery", "ATIS":"ATIS",
    "AFIS":"Flight information", "AFIS 2":"Flight information 2",
    "INFO":"Information", "INFORMATION":"Information", "FIS":"Flight information",
    "A/G":"Air to ground", "A/G / AFIS":"Air to ground / Information",
    "INFO / A/G":"Information / Air to ground", "RDO":"Radio", "RADIO":"Radio",
}
ORDER = list(dict.fromkeys(SERVICES.values()))

def build(airports, frequencies):
    places = {}
    for row in airports:
        lat,lon = float(row['latitude_deg']),float(row['longitude_deg'])
        if row['type']=='closed' or not (48 <= lat <= 62 and -11.5 <= lon <= 5):
            continue
        places[row['ident']] = (row['name'],round(lat,5),round(lon,5))
    entries = {}
    for row in frequencies:
        code = row['airport_ident']
        kind = row['type'].strip().upper()
        if code not in places or kind not in SERVICES:
            continue
        description = row['description'].upper()
        if re.search(r'HISTORIC|OBSOLETE|CLOSED|INACTIVE|FORMER|DISUSED',description):
            continue
        try:
            khz = Decimal(row['frequency_mhz']) * 1000
            if not khz.is_finite() or khz != int(khz):
                continue
        except InvalidOperation:
            continue
        khz = int(khz)
        if not 118000 <= khz < 137000 or khz % 25 not in (0,5,10,15):
            continue
        service = SERVICES[kind]
        if kind=='RDR' and 'LARS' in description:
            service='Radar / LARS'
        elif kind=='RDR' and 'DIRECTOR' in description:
            service='Director'
        detail=re.search(r'\b(EAST|WEST|NORTH|SOUTH|ARRIVAL|DEPARTURE|OFFSHORE)\b',description)
        if detail and kind in ('LARS','ATIS','RDR'):
            service+=' '+detail[1].title()
        entries.setdefault(code,{}).setdefault(khz,set()).add(service)
    def rank(s):
        return next((i for i,v in enumerate(ORDER) if s.startswith(v)),len(ORDER))
    result=[]
    for code,channels in sorted(entries.items()):
        rows=[]
        for channel,labels in channels.items():
            labels=sorted(labels,key=lambda s:(rank(s),s))
            service=' / '.join(dict.fromkeys(part for label in labels for part in label.split(' / ')))
            rows.append([channel,service])
        result.append([code,*places[code],sorted(rows,key=lambda r:(rank(r[1]),r[0]))])
    return result

if __name__=='__main__':
    with open(sys.argv[1],encoding='utf-8-sig',newline='') as a,open(sys.argv[2],encoding='utf-8-sig',newline='') as f:
        result=build(csv.DictReader(a),csv.DictReader(f))
    if not any(r[0]=='EGSH' for r in result):
        raise ValueError('Missing UK airport data')
    Path('airband.json.gz').write_bytes(gzip.compress(json.dumps(result,separators=(',',':')).encode(),mtime=0))
    print(len(result),'airports,',sum(len(r[4]) for r in result),'channels')

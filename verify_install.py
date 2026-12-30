"""Opt-in integration test. Run inside a new throwaway Compose project on port 18086."""
import json
import os
import urllib.request as http
from socket import create_connection
from websockets.sync.client import connect
from pathlib import Path
from websockets.exceptions import InvalidStatus

if os.getenv('SCANNER_PORT') != '18086' or os.getenv('SCANNER_CONTAINER') != '1':
    raise SystemExit('Use a fresh test project on 18086, never your live data directory.')
host = '127.0.0.1:18086'
origin = 'http://' + host
def page(path):
    with http.urlopen(http.Request('http://127.0.0.1:8080'+path,headers={'Host':host}),timeout=3) as r:
        return r.read().decode()
def socket(path, source=origin):
    return connect('ws://'+host+path, sock=create_connection(('127.0.0.1',8080),3),origin=source,proxy=None,open_timeout=3)
def exchange(ws, req):
    ws.send(json.dumps(req))
    return ws.recv(timeout=4)

assert page('/ready')=='Easy SDR 4 docker'
assert '/live.js' in page('/') and 'DEMO MODE' not in page('/')
assert '/activity.js' in page('/') and 'openActivity' in page('/activity.js')
for script in ('drive','plane','boat','freeview','spectrum'):
    assert '/'+script+'.js' in page('/') and len(page('/'+script+'.js'))>1000
assert 'pPortrait' in page('/') and 'bPortrait' in page('/')
if os.getenv('SCANNER_RECEIVER')=='direct':
    with socket('/activity') as ws:
        ws.send('list')
        assert json.loads(ws.recv(timeout=4))['clips']==[]
else:
    assert 'data-receiver="127.0.0.1:8787"' in page('/')
assert 'DEMO MODE' in page('/demo') and 'easy-sdr-demo-v1' in page('/demo.js')
assert 'Connection test' in page('/check')
try:
    with socket('/library','http://example.invalid'):
        raise AssertionError('Unexpected cross-origin connection')
except InvalidStatus:
    pass
group = dict(name='Persistence test',channels=[None]*18+[dict(name='Road',hz=27780000,mode='NFM',star=True)])
with socket('/library') as ws:
    assert exchange(ws,{'action':'check'})=='ok'
    initial = json.loads(exchange(ws,dict(action='join',groups=[group])))
    if initial['revision']==1:
        assert len(initial['groups'])==18
        assert sum(bool(c) for g in initial['groups'] for c in g['channels'])==500
        with socket('/library') as other:
            assert json.loads(exchange(other,dict(action='join'))) == initial
            assert initial['groups'][0]['name']=='UK PMR446'
            initial['groups'] = [dict(group,channels=group['channels']+[None]*20+[dict(name='Last',hz=27990000,mode='NFM',star=False)])]
            result = json.loads(exchange(ws,dict(action='save',revision=initial['revision'],groups=initial['groups'])))
            assert json.loads(other.recv(timeout=3))['groups']==result['groups']
            print('Initial save and second browser update passed')
    state=json.loads(exchange(ws,dict(action='join')))
    assert state['revision']==2 and len(state['groups'])==1
    channels=state['groups'][0]['channels']
    assert len(channels)==40 and channels[:19]==group['channels'] and channels[39]['name']=='Last'
    print('Presets 19 and 40, favourite, demo, origin policy and storage passed')
if os.getenv('SCANNER_RECEIVER')=='direct':
    with socket('/receivers') as ws:
        ws.send('status')
        devices=json.loads(ws.recv(timeout=4))['receivers']
    with socket('/probe') as ws:
        status=ws.recv(timeout=9)
        print('USB check:', status)
        if not devices:
            assert 'No free radio receiver' in status or 'No RTL-SDR' in status
        else:
            assert status=='live'

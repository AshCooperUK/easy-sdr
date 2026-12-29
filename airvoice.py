"""Opt-in receiver audio recognition. Audio and text only live in memory."""
import ctypes as c
import json,os,platform,sys,threading
from pathlib import Path
from websockets.exceptions import ConnectionClosed

lock=threading.Lock()
capacity=threading.BoundedSemaphore(2)
engines={}

def load(language="en"):
    folder={"en":"model","fr":"fr","es":"es","de":"de"}[language]
    with lock:
        if language in engines:return engines[language]
        root=Path(__file__).resolve().parent/'speech'
        windows=sys.platform=='win32'
        lib=root/('windows' if windows else 'arm64' if platform.machine() in ('aarch64','arm64') else 'x64')
        binary=root/'mac'/'libvosk.dylib' if sys.platform=='darwin' else lib/('libvosk.dll' if windows else 'libvosk.so')
        v=c.CDLL(str(binary))
        ptr,b=c.c_void_p,c.c_char_p
        for name,result,args in [('set_log_level',None,[c.c_int]),('model_new',ptr,[b]),
            ('recognizer_new',ptr,[ptr,c.c_float]),('recognizer_accept_waveform',c.c_int,[ptr,b,c.c_int]),
            ('recognizer_result',b,[ptr]),('recognizer_set_words',None,[ptr,c.c_int]),('recognizer_free',None,[ptr])]:
            fn=getattr(v,'vosk_'+name)
            fn.argtypes=args
            fn.restype=result
        v.vosk_set_log_level(-1)
        model=v.vosk_model_new(os.fsencode(root/folder))
        if not model:raise OSError
        engines[language]=v,model
        return engines[language]

def session(sock):
    if not capacity.acquire(False):return
    rec=None
    try:
        language=sock.recv(timeout=6)
        if language not in ('en','fr','de','es'):return
        v,model=load(language)
        rec=v.vosk_recognizer_new(model,25000.)
        if not rec:return
        sock.send('{"ready":true}')
        v.vosk_recognizer_set_words(rec,1)
        while True:
            block=sock.recv(timeout=45)
            if not isinstance(block,bytes) or len(block)!=1600:return
            final=v.vosk_recognizer_accept_waveform(rec,block,len(block))
            if final<0:return
            if not final:continue
            data=json.loads(v.vosk_recognizer_result(rec))
            words=data.get('result',[])
            if not words:continue
            # Preserve breaks. Dropping a weak token can turn a longer flight into a shorter one.
            for i,w in enumerate(words):
                if w.get("conf",0)<.35:words[i]["word"]="uncertain"
            phrase=" ".join(w['word'] for w in words[-48:])
            if phrase:sock.send(json.dumps(dict(phrase=phrase,final=True)))
    except (ConnectionClosed,OSError,ValueError):pass
    finally:
        if rec:v.vosk_recognizer_free(rec)
        capacity.release()

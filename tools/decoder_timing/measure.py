#!/usr/bin/env python3
"""How far apart the three timelines are: the decks (AVFoundation), the analysis (ffmpeg) and djay. Reads only.

    swiftc -O tools/decoder_timing/avdecode.swift -o tools/decoder_timing/avdecode
    phrasing/.venv/bin/python tools/decoder_timing/measure.py

For a sample of MP3, M4A and FLAC songs: decodes 90 s with both decoders and finds the shift between them by
cross-correlation (exact to the sample). djay can't be asked to decode, so its timing is estimated by lining up djay's
transients with onsets in the ffmpeg decode. That has a small bias of its own, so FLAC, where every decoder agrees, is the
baseline. Results: NOTES/djson-plan.md.
"""
import json,os,random,subprocess,sys,tempfile,collections
import numpy as np
from scipy.signal import fftconvolve
here=os.path.dirname(os.path.abspath(__file__)); M=os.path.dirname(os.path.dirname(here)); sys.path.insert(0,M)
import djay_export as dx
from urllib.parse import unquote,urlparse
db,tmp=dx.open_db()
rows=[r[0] for r in db.execute("select key from database2 where collection='mediaItems'")]
random.Random(7).shuffle(rows)
want={'.mp3':45,'.m4a':25,'.flac':25}; got=collections.Counter(); res=[]
SEC=90; SR=44100
def ff(p):
    o=subprocess.run(["ffmpeg","-nostdin","-v","error","-t",str(SEC),"-i",p,"-vn","-ac","2","-ar",str(SR),"-f","f32le","-"],capture_output=True).stdout
    return np.frombuffer(o,dtype='<f4').reshape(-1,2).mean(1)
def av(p):
    with tempfile.NamedTemporaryFile(suffix=".raw",dir=here) as t:
        r=subprocess.run([here+"/avdecode",p,t.name,str(SEC)],capture_output=True,timeout=120)
        if r.returncode: return None
        x=np.fromfile(t.name,dtype='<f4')
    return x[:len(x)//2*2].reshape(-1,2).mean(1)
def lag(a,b,maxlag=4410):
    # samples b is later than a, within +-maxlag: a 20 s stretch from the middle
    s=len(a)//3; n=SR*20; x=a[s:s+n]; 
    if len(x)<n or len(b)<s+n+maxlag: return None,0
    y=b[s-maxlag:s+n+maxlag]
    x=x-x.mean(); y=y-y.mean()
    c=fftconvolve(y,x[::-1],mode='valid'); 
    # normalised peak
    i=int(np.argmax(np.abs(c))); pk=abs(c[i])/(np.linalg.norm(x)*np.linalg.norm(y[i:i+n])+1e-9)
    return i-maxlag,float(pk)
def onset_lag(pcm,trans,span=0.1):
    # ms by which djay's transients sit later than onsets in this decode
    hop=44; e=np.sqrt(np.convolve(pcm**2,np.ones(hop*4)/(hop*4),mode='same'))[::hop]   # about 1 ms steps
    fl=np.maximum(0,np.diff(e,prepend=e[0])); fl=np.convolve(fl,np.ones(5)/5,mode='same')
    tr=np.zeros(len(fl)); hz=SR/hop
    ts=[t for t,en in trans if 0<=t<len(pcm)/SR]
    if len(ts)<30: return None
    for t in ts:
        tr[min(len(tr)-1,int(round(t*hz)))]=1
    L=int(span*hz); best=None
    c=np.array([np.dot(fl[max(0,-l):len(fl)-max(0,l)],tr[max(0,l):len(tr)-max(0,-l)]) for l in range(-L,L+1)])
    i=int(np.argmax(c)); 
    if c.std()==0: return None
    return (i-L)/hz*1000, float((c[i]-c.mean())/c.std())

def summary(r):
    import statistics as st
    g=collections.defaultdict(list)
    for x in r:
        if x['djayOnsetLagMs'] is None: continue
        g[(x['ext'],x['avMinusFfmpegSamples'] if abs(x['avMinusFfmpegSamples'])>2 else 0)].append(x)
    for k,v in sorted(g.items(),key=str):
        d=[x['djayOnsetLagMs'] for x in v]; z=[x['onsetZ'] for x in v]
        print(k,'n',len(d),'median lag ms',round(st.median(d),1),'quartiles',[round(q,1) for q in st.quantiles(d,n=4)] if len(d)>3 else d,'median z',round(st.median(z),1))


for u in rows:
    if got==collections.Counter(want) or all(got[k]>=want[k] for k in want): break
    loc=dx.get(db,'localMediaItemLocations',u) or {}
    us=[x for x in loc.get('sourceURIs') or [] if x.startswith('file://') and '/.file/' not in x]
    if not us: continue
    p=unquote(urlparse(us[0]).path); ext=os.path.splitext(p)[1].lower()
    if ext not in want or got[ext]>=want[ext] or not os.path.isfile(p): continue
    a=dx.analysis(u,False) or {}
    try:
        F=ff(p); V=av(p)
    except Exception as e:
        print('skip',e); continue
    if V is None or len(F)<SR*60: continue
    l,pk=lag(F,V)
    d=onset_lag(F,a.get('transients') or [])
    got[ext]+=1
    res.append(dict(ext=ext,avMinusFfmpegSamples=l,corr=pk,djayOnsetLagMs=d[0] if d else None,onsetZ=d[1] if d else None,startDiffFrames=int(len(V)-len(F))))
    print(ext,l,round(pk,3),d and (round(d[0],1),round(d[1],1)),flush=True)
summary(res)

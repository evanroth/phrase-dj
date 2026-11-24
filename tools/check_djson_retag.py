#!/usr/bin/env python3
"""Does packets-sha256-v1 survive retagging? Real library files are copied to a temporary folder and retagged with
mutagen (a different tagger from ffmpeg): tags changed, an ID3v1 tag added, all tags removed. The hash must stay the same
each time. The originals are only read. Needs mutagen (pip install mutagen). Takes several minutes.

    python3 tools/check_djson_retag.py
"""
import os,random,shutil,sys,tempfile,collections
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0]=[ROOT,ROOT+"/djson"]
import djay_export as dx, djson_phrase as dp, djson, mutagen
from mutagen.id3 import ID3
db,_=dx.open_db(); us=[u for u,_i in dx.find_tracks(db,"")]; random.Random(11).shuffle(us)
want={'.mp3':30,'.m4a':10,'.flac':8}; got=collections.Counter(); res=collections.Counter(); fails=[]
with tempfile.TemporaryDirectory() as d:
    for u in us:
        p=dp.audio_path(db,u)
        if not p: continue
        e=os.path.splitext(p)[1].lower()
        if got[e]>=want.get(e,0): continue
        got[e]+=1
        c=os.path.join(d,"t"+e); shutil.copy(p,c); os.chmod(c,0o644)
        h0=djson.audio_hashes(c)
        m=mutagen.File(c,easy=True)
        if m.tags is None: m.add_tags()
        m["title"]=["A much longer title "+"x"*3000]; m["artist"]=["Somebody Else"]
        steps=[]
        if e==".mp3":
            m.save(v1=2); steps.append(("retag + ID3v1",djson.audio_hashes(c)))
            ID3(c).delete(c, delete_v1=True, delete_v2=True); steps.append(("all tags removed",djson.audio_hashes(c)))
        else:
            m.save(); steps.append(("retag",djson.audio_hashes(c)))
        for name,h in steps:
            ok=h==h0; res[(e,name,'same' if ok else 'DIFFERENT')]+=1
            if not ok: fails.append((e,name))
for k,v in sorted(res.items()): print(k,v)
print("fails",fails[:5])
print("all passed" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)

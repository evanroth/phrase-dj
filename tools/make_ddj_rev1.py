"""python3 tools/make_ddj_rev1.py controllers/ddj_rev1.json: writes the profile: the Pioneer DDJ-REV1's messages (cross-checked: djay Pro's own mapping and the
Mixxx community mapping, mixxx PR 16722, made on the hardware) bound to Phrase DJ's actions."""
import json, sys
C = []
def ctl(id, label, section, msg, ch, num, deck, bind=None, shift=None, **kw):
    d = {"id": id, "label": label, "section": section, "msg": msg, "ch": ch, "num": num, "deck": deck}
    if msg == "note": d["kind"] = "button"
    d.update(kw)
    if bind is not None: d["bind"] = bind
    if shift is not None: d["shiftBind"] = shift
    C.append(d)
for k in (1, 2):
    sec, ch = f"Deck {k} ({'left' if k == 1 else 'right'})", k          # transport and the deck's mixer channel: ch 1 / 2
    pads, padsS = (8, 9) if k == 1 else (10, 11)                          # its pads: ch 8 / 10, with Shift ch 9 / 11
    p = f"deck{k}."
    ctl(p+"play", "PLAY/PAUSE", sec, "note", ch, 0x0B, k, {"action": "play", "mode": "press", "v": -1})
    ctl(p+"shiftPlay", "SHIFT + PLAY/PAUSE", sec, "note", ch, 0x47, k, {"action": "prePlay"})   # (on the next phrase change)
    ctl(p+"cue", "CUE", sec, "note", ch, 0x0C, k, {"action": "cue", "mode": "hold", "v": 1, "off": 0})
    ctl(p+"shiftCue", "SHIFT + CUE", sec, "note", ch, 0x48, k, {"action": "start"})
    ctl(p+"sync", "BEAT SYNC", sec, "note", ch, 0x58, k, {"action": "sync"})
    ctl(p+"shiftSync", "SHIFT + BEAT SYNC", sec, "note", ch, 0x5C, k, {"action": "syncOff"})
    ctl(p+"range", "TEMPO RANGE", sec, "note", ch, 0x60, k, {"action": "range"})
    ctl(p+"tempo", "TEMPO slider", sec, "cc14", ch, 0x00, k, {"action": "pitch"}, lsb=0x20, kind="fader14", value="unit")
    ctl(p+"loopIn", "LOOP IN", sec, "note", ch, 0x10, k, {"action": "loopIn"})
    ctl(p+"loopOut", "LOOP OUT", sec, "note", ch, 0x11, k, {"action": "loopOut"})
    ctl(p+"loopHalf", "LOOP 1/2X", sec, "note", ch, 0x12, k, {"action": "loopHalf"})
    ctl(p+"loopDouble", "LOOP 2X", sec, "note", ch, 0x13, k, {"action": "loopDouble"})
    ctl(p+"autoLoop", "AUTO BEAT LOOP", sec, "note", ch, 0x14, k, {"action": "loop"})
    ctl(p+"reloop", "SHIFT + AUTO BEAT LOOP (reloop)", sec, "note", ch, 0x50, k, {"action": "reloop"})
    ctl(p+"vinyl", "VINYL (scratch on the jog's top)", sec, "note", ch, 0x17, k, {"action": ""})
    ctl(p+"quantize", "QUANTIZE / TAP", sec, "note", ch, 0x68, k, {"action": ""})
    # the jog wheel: its top touched (0x36; 0x67 with Shift), turned with the top touched (0x22, 0x23 with VINYL off),
    # turned by its edge (0x21), with Shift (0x1F) and in loop adjust (0x26); 720 counts a turn, 64 still
    ctl(p+"jogTouch", "JOG top touched", sec, "note", ch, 0x36, k, {"action": "jogTouch", "mode": "hold"}, light=False)
    ctl(p+"jogTouchShift", "SHIFT + JOG top touched", sec, "note", ch, 0x67, k, {"action": "jogTouch", "mode": "hold"}, light=False)
    ctl(p+"jogTop", "JOG top turned", sec, "cc", ch, 0x22, k, {"action": "jogScratch", "v": 720}, kind="encoder", value="offset")
    ctl(p+"jogTopCdj", "JOG top turned (VINYL off)", sec, "cc", ch, 0x23, k, {"action": "jogNudge", "v": 720}, kind="encoder", value="offset")
    ctl(p+"jogEdge", "JOG edge turned", sec, "cc", ch, 0x21, k, {"action": "jogNudge", "v": 720}, kind="encoder", value="offset")
    ctl(p+"jogShift", "SHIFT + JOG turned", sec, "cc", ch, 0x1F, k, {"action": "jogSearch", "v": 720}, kind="encoder", value="offset")
    ctl(p+"jogLoopAdjust", "JOG turned (loop adjust)", sec, "cc", ch, 0x26, k, {"action": "jogSearch", "v": 720}, kind="encoder", value="offset")
    # pad modes: the REV1 keeps the mode and sends each mode's pads as their own notes; the page shows the mode too
    for num, lab, mode in ((0x1B, "hot cues", 0), (0x1E, "auto loops", 4), (0x69, "beat jumps", 2),
                           (0x6B, "rolls", 1), (0x6F, "stems", 3)):
        ctl(p+f"mode{num:02X}", f"Pad mode: {lab}", sec, "note", ch, num, k, {"action": "padMode", "v": mode})
    ctl(p+"mode22", "Pad mode: sampler", sec, "note", ch, 0x22, k, {"action": ""})
    # the mixer channel
    ms = "Mixer"
    ctl(p+"trim", f"TRIM {k}", ms, "cc14", ch, 0x04, k, {"action": "trim"}, lsb=0x24, kind="knob", value="unit")
    ctl(p+"eqHi", f"EQ HI {k}", ms, "cc14", ch, 0x07, k, {"action": "eqHi"}, lsb=0x27, kind="knob", value="unit")
    ctl(p+"eqMid", f"EQ MID {k}", ms, "cc14", ch, 0x0B, k, {"action": "eqMid"}, lsb=0x2B, kind="knob", value="unit")
    ctl(p+"eqLow", f"EQ LOW {k}", ms, "cc14", ch, 0x0F, k, {"action": "eqLo"}, lsb=0x2F, kind="knob", value="unit")
    ctl(p+"fader", f"Channel fader {k}", ms, "cc14", ch, 0x13, k, {"action": "fader"}, lsb=0x33, kind="fader14", value="unit")
    ctl(p+"cueHp", f"Headphones CUE {k}", ms, "note", ch, 0x54, k, {"action": "pfl"})
    ctl(p+"filter", f"FILTER {k}", ms, "cc14", 7, 0x17 + k - 1, k, {"action": "filter"}, lsb=0x37 + k - 1, kind="knob", value="unit")
    # pads (ch 8 / 10; with Shift 9 / 11): hot cues 0x00-07, auto loops 0x10-17, sampler 0x30-37, beat jumps 0x40-47,
    # rolls 0x50-57, stems 0x70-77
    ps, beats = f"Pads, deck {k}", [0.125, 0.25, 0.5, 1, 2, 4, 8, 16]
    jump = [-1, 1, -2, 2, -4, 4, -8, 8]
    for i in range(8):
        n = i + 1
        ctl(p+f"hotCue{n}", f"HOT CUE pad {n}", ps, "note", pads, 0x00 + i, k, {"action": "hotCue", "mode": "hold", "v": n, "off": -n})
        # (on the next phrase change; held, clears it)
        ctl(p+f"hotCueClear{n}", f"SHIFT + HOT CUE pad {n} (pre-trigger; held: clear)", ps, "note", padsS, 0x00 + i, k, {"action": "preHotCue", "mode": "hold", "v": n, "off": -n})
        ctl(p+f"autoLoop{n}", f"AUTO LOOP pad {n} ({beats[i]:g} beats)", ps, "note", pads, 0x10 + i, k, {"action": "loopSet", "v": beats[i]})
        ctl(p+f"jump{n}", f"BEAT JUMP pad {n} ({jump[i]:+g} beats)", ps, "note", pads, 0x40 + i, k, {"action": "beatJump", "mode": "press", "v": jump[i]})
        ctl(p+f"jumpShift{n}", f"SHIFT + BEAT JUMP pad {n} ({jump[i] / 8:+g} beats)", ps, "note", padsS, 0x40 + i, k, {"action": "beatJump", "mode": "press", "v": jump[i] / 8})
        ctl(p+f"roll{n}", f"ROLL pad {n}", ps, "note", pads, 0x50 + i, k, {"action": "pad", "mode": "hold", "v": n, "off": -n})
        ctl(p+f"stem{n}", f"STEMS pad {n} ({['vocals', 'other', 'bass', 'drums'][i % 4]}{' alone' if i >= 4 else ''})", ps, "note", pads, 0x70 + i, k, {"action": "stemButton", "v": n})
        ctl(p+f"sampler{n}", f"SAMPLER pad {n}", ps, "note", pads, 0x30 + i, k, {"action": ""})
    # the effects (Beat FX): ch 5 / 6
    fs, fch = f"Effects, deck {k}", 4 + k
    for i in range(3):
        ctl(p+f"fx{i + 1}", f"FX {i + 1}", fs, "note", fch, 0x47 + i, k, {"action": "fxArm", "v": i})
        ctl(p+f"fx{i + 1}b", f"FX {i + 1} (as Mixxx has it)", fs, "note", fch, 0x70 + i, k, {"action": "fxArm", "v": i}, light=False)
    ctl(p+"fxBeatLeft", "BEAT ◄", fs, "note", fch, 0x06, k, {"action": "fxParam", "v": -1})
    ctl(p+"fxBeatRight", "BEAT ►", fs, "note", fch, 0x07, k, {"action": "fxParam", "v": 1})
    ctl(p+"fxSelect", "FX select (next effect)", fs, "note", fch, 0x63, k, {"action": "fxSlot"})
    ctl(p+"fxLevel", "FX LEVEL/DEPTH", fs, "cc", fch, 0x02, k, {"action": "fxDepth"}, kind="knob", value="unit")
# the browser and the master section: ch 7
bs = "Browse"
ctl("browse", "BROWSE turned", bs, "cc", 7, 0x40, 1, {"action": "browse"}, kind="encoder", value="signed")
ctl("browseShift", "SHIFT + BROWSE turned", bs, "cc", 7, 0x64, 1, {"action": ""}, kind="encoder", value="signed")
ctl("browsePush", "BROWSE pressed", bs, "note", 7, 0x41, 1, {"action": "libToggle"}, light=False)
ctl("browseShiftPush", "SHIFT + BROWSE pressed", bs, "note", 7, 0x42, 1, {"action": "back"}, light=False)
ctl("load1", "LOAD 1", bs, "note", 7, 0x46, 1, {"action": "load"})
ctl("load2", "LOAD 2", bs, "note", 7, 0x47, 2, {"action": "load"})
ctl("shiftLoad1", "SHIFT + LOAD 1", bs, "note", 7, 0x58, 1, {"action": ""})
ctl("shiftLoad2", "SHIFT + LOAD 2", bs, "note", 7, 0x59, 2, {"action": ""})
ms = "Mixer"
ctl("crossfader", "Crossfader", ms, "cc14", 7, 0x1F, 1, {"action": "xf"}, lsb=0x3F, kind="fader14", value="unit")
ctl("hpLevel", "HEADPHONES LEVEL", ms, "cc14", 7, 0x0D, 1, {"action": "hpLevel"}, lsb=0x2D, kind="knob", value="unit")
ctl("master", "MASTER LEVEL (the Mac's volume does it)", ms, "cc14", 7, 0x08, 1, {"action": ""}, lsb=0x28, kind="knob", value="unit")
ctl("masterCue", "MASTER CUE", ms, "note", 7, 0x63, 1, {"action": ""})
ctl("shift", "SHIFT (the REV1 sends its own Shift messages)", "Other", "note", 7, 0x3F, 1, {"action": ""}, light=False)
prof = {
    "name": "DDJ-REV1", "maker": "Pioneer DJ", "match": ["DDJ-REV1"], "generic": True, "audioDevice": "DDJ-REV1",
    "about": "The Pioneer DJ DDJ-REV1 (two decks, its own sound card). Its messages are as djay Pro's mapping and the Mixxx "
             "community's (made on the hardware) have them; the REV1 sends its Shift layer and each pad mode's pads as "
             "messages of their own. Chosen as the output in Settings ▸ Audio, the mix plays on its outputs 1-2 (MASTER) "
             "and the headphones on 3-4. Your changes are kept apart, in ~/Library/Application Support/PhraseDJ/MIDI "
             "Mappings/DDJ-REV1.json.",
    "controls": C,
}
keys = {}
for c in C:
    k = (c["msg"] == "note", c["ch"], c["num"])
    assert k not in keys, (c["id"], keys[k]); keys[k] = c["id"]
    if "lsb" in c:
        k2 = (False, c["ch"], c["lsb"]); assert k2 not in keys, (c["id"], keys[k2]); keys[k2] = c["id"]
json.dump(prof, open(sys.argv[1], "w"), indent=1, ensure_ascii=False)
print(len(C), "controls")

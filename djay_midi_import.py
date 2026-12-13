"""djay Pro's controller mappings (.djayMidiMapping: a plist) turned into a Phrase DJ mapping for any MIDI device
(Controllers.swift / MappingEngine, generic): its controls ("added", as if learnt) and what each does ("controls", with
"@shift" for djay's modifier layer). The file is only read: yours in ~/Music/djay/MIDI Mappings, or djay's own in the
app (/Applications/djay Pro.app/Contents/Resources/MIDI Mappings), or one you choose.

A djay mapping lists bindings: keyPath (what it does: "turntable2.playPause", "mixer.lineVolume1"), midiChannel (0-15),
midiData (note / CC number), midiMessageType (1 note, 0 note too, 3 CC, 6 pitch bend), optional controlType (button,
rotary: an endless knob 1 / 127, rotary-64: one around 64, rotary-absolute), modifier (true: with Shift held, the
control bound to application.modifier being Shift), condition ("padMode1 == 3": only in a pad mode, "modifier2 == 1": a
layer of djay's own), buttonMode (hold, toggle), flipped, output (its light: midiMinValue off, midiMaxValue on; its own
midiData / midiMessageType when it lights elsewhere) and headingTitle rows (the sections).

Translated: transport, hot cues, tempo, key, library, loops, beat jumps, pad modes, effects on / depth, the mixer
(line faders, EQ, gain, filter, crossfader, headphones). A pad djay binds per pad mode becomes Phrase DJ's "pad n" (its
pad modes do the rest). Left out, and listed: djay's own layers (modifier conditions), deck switching (leftDeck),
"turntableSelected", the sampler, looper, slicer, custom processors, jog wheels (milestone 7). Standard library only."""
import glob
import os
import plistlib
import re

YOURS = os.path.expanduser("~/Music/djay/MIDI Mappings")
DJAYS = "/Applications/djay Pro.app/Contents/Resources/MIDI Mappings"


def _num(s):
    """djay's numbers in names: "05" 0.5, "025" 0.25, "00625" 0.0625, "4" 4."""
    return float("0." + s[1:]) if len(s) > 1 and s.startswith("0") else float(s)


# turntable<deck>.<what> → (action, v, kind): kind as actions.json's (press, hold, value, relative)
DECK = [
    (r"playPause", "play", -1, "press"),
    (r"cuePositionOrJumpConsideringPlayState1|cue", "cue", None, "hold"),
    (r"cueOrJumpIfAlreadySet(\d)|cueOrJumpIfAlreadySetCuePoint(\d)|cueOrJumpIfAlreadySetAnd(?:Autoloop|Reloop)(\d)", "hotCue", "n", "hold"),
    (r"clearCuePoint(\d)|clearCuePointCuePoint(\d)", "hotCueClear", "n", "press"),
    (r"gotoZero|gotoBeginningAndPause", "start", None, "press"),
    (r"deckSlipToggle", "slip", None, "press"),
    (r"bpmSync", "sync", None, "press"),
    (r"speed", "pitch", None, "value"),
    (r"pitchBendPlus", "bend", 1, "hold"),
    (r"pitchBendMinus", "bend", -1, "hold"),
    (r"speedPlus", "tempoStep", 0.1, "press"),
    (r"speedMinus", "tempoStep", -0.1, "press"),
    (r"resetSpeed", "pitchReset", None, "press"),
    (r"matchKey", "key", None, "press"),
    (r"pitchPlus", "keyUp", None, "press"),
    (r"pitchMinus", "keyDown", None, "press"),
    (r"resetPitch", "keyReset", None, "press"),
    (r"lowEQ", "eqLo", None, "value"),
    (r"midEQ", "eqMid", None, "value"),
    (r"highEQ", "eqHi", None, "value"),
    (r"gain", "trim", None, "value"),
    (r"filter", "filter", None, "value"),
    (r"libraryRotary", "browse", None, "relative"),
    (r"loadTrack", "load", None, "press"),
    (r"autoLoopOnOff|loopingActive|loopingActiveAndReloopWhenOff", "loop", None, "press"),
    (r"autoLoopDurationHalf", "loopHalf", None, "press"),
    (r"autoLoopDurationDouble|loopOutOrDouble", "loopDouble", None, "press"),
    (r"autoLoopDurationRotary", "loopTurn", None, "relative"),
    (r"autoLoop([\d]+)BeatInterval", "loopSet", "num", "press"),
    (r"loopIn|loopInOrMoveInPoint", "loopIn", None, "press"),
    (r"loopOut|loopOutOrMoveOutPoint|loopOutAndReloopOrUnloop", "loopOut", None, "press"),
    (r"reloop|saveLoopIfLoopingOrReloop\d", "reloop", None, "press"),
    (r"skipForward([\d]+)Beats?", "beatJump", "num", "press"),
    (r"skipBackward([\d]+)Beats?", "beatJump", "-num", "press"),
    (r"skipRotary", "beatJump", 1, "relative"),
    (r"padModeHotCue", "padMode", 0, "press"),
    (r"padModeBounceLoop", "padMode", 1, "press"),
    (r"padModeSkipping", "padMode", 2, "press"),
    (r"padModeUnmixer", "padMode", 3, "press"),
    (r"padModeSavedLoop|padModeAutoLoop", "padMode", 4, "press"),
    (r"fx([123])Enabled", "fxArm", "n-1", "press"),
    (r"fx([123])WetDryValue", "fxDepth", None, "value"),
    (r"fx([123])SelectNext", "fxSlot", None, "press"),
    (r"scratchingMode", "jogTouch", None, "hold"),
    (r"scratchingMove", "jog", "steps", "relative"),
    (r"scratchingNoTouchMove", "jogScratch", "steps", "relative"),
    (r"pitchBendMove", "jogNudge", "steps", "relative"),
    (r"jogSeekMove", "jogSearch", "steps", "relative"),
]
JOG = {"jog", "jogScratch", "jogNudge", "jogSearch"}
STEPS = (128, 256, 360, 512, 720, 1024, 2048, 4096, 8192)   # (the editor's choices)


def _steps(c):
    """A jog wheel's steps a turn, from djay's rotarySensitivity (higher: fewer steps): about 14400 / it, which fits the
    wheels known (Pioneer DDJ-400: 20, 720 a turn; Numark Mixtrack Pro 3: 15, about 1000). The nearest of the editor's
    choices; 720 when it doesn't say. A guess: changed in the editor if a turn doesn't feel like one."""
    try:
        sens = float(c.get("rotarySensitivity") or 0)
    except (TypeError, ValueError):
        sens = 0
    if sens <= 0:
        return 720
    want = 14400 / sens
    return min(STEPS, key=lambda n: abs(n - want) / n)
GLOBAL = [
    (r"mixer\.lineVolume([1-4])", "fader", None, "value"),
    (r"mixer\.monitorActive([1-4])", "pfl", None, "press"),
    (r"mixer\.crossfade", "xf", None, "value"),
    (r"mixer\.monitorMix", "hpMix", None, "value"),
    (r"mixer\.monitorLevel", "hpLevel", None, "value"),
    (r"musicLibrary\.load([1-4])", "load", None, "press"),
    (r"musicLibrary\.libraryRotary", "browse", None, "relative"),
    (r"musicLibrary\.libraryBack|musicLibrary\.toggleLibrarySource", "back", None, "press"),
    (r"musicLibrary\.toggleLibraryVisible", "libToggle", None, "press"),
    (r"application\.modifier", "shift", None, "hold"),
]
HOLD_NEG = {"hotCue", "pad"}   # (their release is sent as −v: actions.json's offNeg)
LEFT_OUT = [   # (what isn't translated, said in words)
    (r"sampler|looper", "the sampler and looper"), (r"slicer|Slice", "the slicer"), (r"customProcessor", "djay's custom processors"),
    (r"scrubbing|jogPitchBendMode|jogSeekMode|scratchingMode", "djay's jog wheel modes and needle search"), (r"turntableSelected", "\"the selected deck\" controls"),
    (r"unmixer", "djay's stem controls"), (r"instantFx|fxBounce|bounceLoop", "djay's instant effects and bounce loops"),
]


def translate_keypath(kp):
    """(action, deck 1-4 or None, v, kind) for a keyPath, or None."""
    m = re.fullmatch(r"turntable([1-4])\.(.+)", kp)
    table, rest, deck = (DECK, m.group(2), int(m.group(1))) if m else (GLOBAL, kp, None)
    for pat, action, v, kind in table:
        g = re.fullmatch(pat, rest)
        if not g:
            continue
        n = next((x for x in g.groups() if x), None)
        if table is GLOBAL and n and action in ("fader", "pfl", "load"):
            deck = int(n)
        if v in ("n", "n-1"):
            assert n is not None  # these patterns capture a number
            v = int(n) - (v == "n-1")
        elif v == "num":
            v = _num(n)
        elif v == "-num":
            v = -_num(n)
        elif v == "steps":
            v = None   # (from the binding's sensitivity: translate)
        return action, deck, v, kind
    return None


def _why(kp):
    return next((w for p, w in LEFT_OUT if re.search(p, kp)), None)


def _bind(tr, c, ckind):
    """A control's binding: what it does (tr: translate_keypath's), as a `ckind` control bound by djay's binding c."""
    action, deck, v, kind = tr
    b = {"action": action}
    if deck:
        b["deck"] = deck
    if v is not None:
        b["v"] = v
    if action in JOG:
        b["v"] = _steps(c)
    if ckind == "button":
        bm = c.get("buttonMode")
        b["mode"] = "toggle" if bm == "toggle" else "hold" if kind == "hold" or bm == "hold" else "press"
        if action in HOLD_NEG and b["mode"] == "hold":
            b["off"] = -(v or 1)
    elif c.get("flipped") and (kind != "relative" or action in JOG):   # (djay "flips" nearly every browse knob: they turn as
        # Phrase DJ's unflipped ones do, the Rane's)
        b["invert"] = True
    return b


def translate(path, device=None):
    """{device, from, overrides: {device, added, controls}, mapped, controls, left: [[what, count]], conditional}."""
    with open(path, "rb") as f:
        d = plistlib.load(f)
    ep = d.get("endpointName")
    device = device or (ep[0] if isinstance(ep, list) and ep else ep if isinstance(ep, str) else None) or os.path.splitext(os.path.basename(path))[0]
    msgs, section, order = {}, "", []
    left, cond_skipped = {}, 0
    for c in d.get("controls") or []:
        if "headingTitle" in c and "keyPath" not in c:
            section = c["headingTitle"]
            continue
        t, kp = c.get("midiMessageType"), c.get("keyPath") or ""
        if t not in (0, 1, 3, 6) or not kp:
            continue
        msg = "note" if t in (0, 1) else "cc" if t == 3 else "pb"
        ch, num = int(c.get("midiChannel", 0)) + 1, 0 if msg == "pb" else int(c.get("midiData", 0))
        key = (msg, ch, num)
        if key not in msgs:
            msgs[key] = {"section": section, "binds": []}
            order.append(key)
        msgs[key]["binds"].append(c)
    added, controls, mapped = [], {}, 0
    for key in order:
        msg, ch, num = key
        e = msgs[key]
        plain, shifted, pads = None, None, []
        for c in e["binds"]:
            kp, cond = c.get("keyPath", ""), str(c.get("condition") or "")
            tr = translate_keypath(kp)
            if re.fullmatch(r"modifier\d+\s*==\s*0", cond):   # (djay's layer 0, the one it starts in: as the default)
                cond = ""
            if cond and not cond.startswith("padMode"):
                cond_skipped += 1
                continue
            if cond.startswith("padMode"):   # (a pad: what it does in each pad mode; Phrase DJ's pad modes do that)
                if tr and tr[0] == "hotCue":
                    pads.append((tr[1], tr[2], c))
                continue
            if not tr:
                w = _why(kp) or ("worked by djay's own code for this controller" if re.fullmatch(r"turntable[1-4]|mixer|application|musicLibrary", kp)
                                 else re.sub(r"turntable[1-4]", "deck", kp))
                left[w] = left.get(w, 0) + 1
                continue
            if c.get("modifier"):
                shifted = shifted or (tr, c)
            else:
                plain = plain or (tr, c)
        if pads and not plain:   # (hot cue n in hot cue mode: the pad n)
            dk, n, c = pads[0]
            plain = (("pad", dk, n, "hold"), c)
        first = plain or shifted
        if not first:
            continue
        (action, deck, v, kind), c0 = first
        ctype = c0.get("controlType") or ""
        if msg == "note":
            ckind, value = "button", "unit"
        elif msg == "pb":
            ckind, value = "knob", "unit"
        elif ctype == "rotary-64":
            ckind, value = "encoder", "offset"
        elif ctype == "rotary" or kind == "relative":
            ckind, value = "encoder", "signed"
        elif ctype == "button" or kind in ("press", "hold"):
            ckind, value = "button", "unit"
        else:
            ckind, value = "knob", "unit"
        lsb = None
        if msg == "cc" and ckind == "knob" and num < 32 and ("cc", ch, num + 32) in msgs:
            other = msgs[("cc", ch, num + 32)]["binds"]
            if any(o.get("keyPath") == c0.get("keyPath") for o in other):
                lsb = num + 32
        if msg == "cc" and num >= 32 and any(a.get("lsb") == num and a["ch"] == ch for a in added):
            continue   # (the second half of a 14-bit fader)
        m = "cc14" if lsb else msg
        cid = f"added.{m}{ch}.{num}"
        label = re.sub(r"([a-z])([A-Z])", r"\1 \2", c0.get("keyPath", "")).replace("turntable", "Deck ").replace(".", " · ")
        ctl = {"id": cid, "label": label[:60], "section": e["section"] or "From djay", "msg": m, "ch": ch, "num": num, "kind": ckind,
               "value": value, "deck": deck or 1, "bind": {"action": ""}}
        if lsb:
            ctl["lsb"] = lsb
        out = c0.get("output")
        if ckind == "button":
            ctl["light"] = isinstance(out, dict) and out.get("midiData", num) == num and out.get("midiMessageType", 1 if msg == "note" else 3) in ((0, 1) if msg == "note" else (3,))
            if ctl["light"]:
                ctl["lightOn"] = int(out.get("midiMaxValue", 127))
                ctl["lightOff"] = int(out.get("midiMinValue", 0))
        added.append(ctl)
        if plain:
            controls[cid] = _bind(*plain, ckind)
            mapped += 1
        if shifted:
            controls[cid + "@shift"] = _bind(*shifted, ckind)
            mapped += 1
    return {"device": device, "from": os.path.basename(path), "overrides": {"device": device, "added": added, "controls": controls},
            "controls": len(added), "mapped": mapped, "left": sorted(([w, n] for w, n in left.items()), key=lambda x: -x[1]),
            "conditional": cond_skipped}


def _endpoint(path):
    try:
        with open(path, "rb") as f:
            d = plistlib.load(f)
        return d.get("endpointName") or "", d.get("endpointNameRegex") or ""
    except Exception:  # noqa: BLE001 - not a mapping
        return None


def candidates(device):
    """djay's mappings for this device: [{path, name, source (yours / djay's), match}], the ones made for it first
    (its MIDI name, as djay names it); then all of yours."""
    out, dev = [], (device or "").strip().lower()
    for src, folder in (("yours", YOURS), ("djay's", DJAYS)):
        for p in sorted(glob.glob(os.path.join(folder, "*.djayMidiMapping"))):
            ep = _endpoint(p)
            if ep is None:
                continue
            name, rx = ep
            names = [n for n in (name if isinstance(name, list) else [name]) if isinstance(n, str)]
            match = bool(dev) and (any(n.strip().lower() == dev for n in names) or bool(rx and isinstance(rx, str) and re.fullmatch(rx, device or "", re.I)))
            name = names[0] if names else ""
            if match or src == "yours":
                out.append({"path": p, "name": os.path.splitext(os.path.basename(p))[0], "endpoint": name, "source": src, "match": match})
    out.sort(key=lambda c: (not c["match"], c["source"] != "yours", c["name"].lower()))
    return out

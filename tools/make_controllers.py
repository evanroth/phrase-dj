"""python3 tools/make_controllers.py MIXXX_DIR [--only NAME] [--report]: writes controllers/<name>.json, the MIDI
controllers Phrase DJ knows out of the box (Controllers.swift's built-in profiles: "generic" with a "match").

Each controller's messages come from two sources made apart, checked against each other:
  • djay Pro's own mapping for it (read only, from the app: /Applications/djay Pro.app/…/MIDI Mappings), translated as
    djay_midi_import does: what each message does, Shift, the lights' values;
  • the Mixxx community's mapping (res/controllers/*.midi.xml, mostly made on the hardware; MIXXX_DIR holds them, from
    mixxxdj/mixxx at the commit in MIXXX_COMMIT): the messages, the 14-bit pairs, the jog wheels djay works in code.
A message both know is "confirmed"; one only one knows is kept, and counted. Where the two disagree on what a message
does, djay's wins (unless SPECS says), and --report lists it. SPECS adds what neither says: the port's names, the sound
card, the start-up and keep-alive messages (from the Mixxx scripts), the pad modes and per-controller fixes.
Messages for decks 3 and 4 are kept but do nothing (Phrase DJ has two decks)."""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import plistlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import djay_midi_import as dj  # noqa: E402

MIXXX_COMMIT = "f8d7c4e818dd15cf1724c92d12c130ad147f2658"
JOG = {"jog", "jogScratch", "jogNudge", "jogSearch"}
MIXER = {"fader", "xf", "eqHi", "eqMid", "eqLo", "trim", "pfl", "hpMix", "hpLevel", "filter"}
PADS = {"hotCue", "hotCueClear", "preHotCue", "pad", "loopSet", "stemButton"}
LIBRARY = {"browse", "load", "back", "libToggle"}
FX = {"fxArm", "fxOn", "fxSlot", "fxParam", "fxDepth", "fxBeats"}
HOLD_NEG = {"hotCue", "pad", "preHotCue"}


def pre_triggers(controls):
    """Shift + PLAY and Shift + a hot cue pad (each a message of its own: a Pioneer's Shift layer, a Hercules'): their
    pre-triggers, on the next phrase change (twodeck.html: prePlay; preHotCue, which clears the hot cue held, as the
    pad's clear did at once). Decks 1 and 2's; djay's reverse play and Hercules' stutter play gone (Phrase DJ has neither)."""
    for c in controls:
        b = c["bind"]
        if c["msg"] != "note" or c["deck"] > 2:
            continue
        if b.get("action") == "hotCueClear":
            c["bind"] = {"action": "preHotCue", "mode": "hold", "v": b["v"], "off": -b["v"]}
        elif b.get("action") in ("", "play") and re.search(r"shift", c["label"], re.I) and re.search(r"\bplay\b", c["label"], re.I):
            c["bind"] = {"action": "prePlay", "mode": "press"}

# Mixxx's controls (group key, without the deck) → (action, v, mode); the ones run by a script are guessed by name below
MIXXX_KEYS = {
    "play": ("play", -1, None), "cue_default": ("cue", 1, "hold"), "cue_gotoandplay": ("cue", 1, "hold"),
    "start_stop": ("start", None, None), "start": ("start", None, None), "sync_enabled": ("sync", None, None),
    "beatsync": ("sync", None, None), "rate": ("pitch", None, None), "pregain": ("trim", None, None),
    "volume": ("fader", None, None), "pfl": ("pfl", None, None), "crossfader": ("xf", None, None),
    "headMix": ("hpMix", None, None), "headGain": ("hpLevel", None, None), "LoadSelectedTrack": ("load", None, None),
    "MoveVertical": ("browse", None, None), "SelectTrackKnob": ("browse", None, None), "ScrollVertical": ("browse", None, None),
    "MoveFocusForward": ("libToggle", None, None), "MoveFocus": ("libToggle", None, None), "MoveFocusBackward": ("back", None, None),
    "loop_in": ("loopIn", None, None), "loop_out": ("loopOut", None, None), "reloop_toggle": ("reloop", None, None),
    "loop_halve": ("loopHalf", None, None), "loop_double": ("loopDouble", None, None), "beatloop_activate": ("loop", None, None),
    "slip_enabled": ("slip", None, None), "sync_key": ("key", None, None), "reset_key": ("keyReset", None, None),
    "pitch_up": ("keyUp", None, None), "pitch_down": ("keyDown", None, None),
    "rate_temp_up": ("bend", 1, "hold"), "rate_temp_down": ("bend", -1, "hold"),
}


def mixxx_action(group, key, desc, msg):
    """What a Mixxx control does, as Phrase DJ's (action, v, mode), or None."""
    k = key.split(".")[-1]
    if re.match(r"\[(Sampler|EffectRack|PreviewDeck|Microphone|Auxiliary)", group):
        return None   # (the sampler's, the effect units': none of Phrase DJ's)
    if group.startswith("[EqualizerRack1_") and k in ("parameter1", "parameter2", "parameter3"):
        return ({"parameter3": "eqHi", "parameter2": "eqMid", "parameter1": "eqLo"}[k], None, None)
    if group.startswith("[QuickEffectRack1_") and k == "super1":
        return ("filter", None, None)
    if k in MIXXX_KEYS:
        return MIXXX_KEYS[k]
    m = re.fullmatch(r"hotcue_(\d)_activate", k)
    if m:
        return ("hotCue", int(m.group(1)), "hold")
    m = re.fullmatch(r"hotcue_(\d)_clear", k)
    if m:
        return ("hotCueClear", int(m.group(1)), None)
    m = re.fullmatch(r"beatloop_([\d.]+)_(?:toggle|activate)", k)
    if m:
        return ("loopSet", float(m.group(1)), None)
    m = re.fullmatch(r"beatjump_([\d.]+)_(forward|backward)", k)
    if m:
        return ("beatJump", float(m.group(1)) * (1 if m.group(2) == "forward" else -1), None)
    if "." not in key:
        return None
    # a script's: by its name (and what Mixxx's description says)
    s = (k + " " + desc).lower()
    if re.search(r"(^|\.)shift(button|toggle|pressed|ed)?(\.input)?$", key.lower()):
        return ("shift", None, "hold")
    if msg == "note" and re.search(r"touch", s) and re.search(r"jog|wheel|platter", s):
        return ("jogTouch", None, "hold")
    if msg == "cc" and re.search(r"jog|wheel|platter|scratch", k.lower()):
        return ("jog", None, None)
    if msg in ("cc", "pb") and re.search(r"tempo|pitchfader|rate", k.lower()):
        return ("pitch", None, None)
    return None


# djay's keyPaths djay_midi_import leaves out that a built-in profile can still use: its stems pads (channel n: stem n;
# solo: that one alone), its roll pads (a roll: Phrase DJ's pad n in the deck's pad mode, the mode button its Roll)
EXTRA = [
    (r"turntable(\d)\.unmixerGenericChannel(\d)Active", lambda m, num: ("stemButton", int(m[1]), int(m[2]), "press")),
    (r"turntable(\d)\.unmixerGenericChannel(\d)SoloExclusive", lambda m, num: ("stemButton", int(m[1]), int(m[2]) + 4, "press")),
    (r"turntable(\d)\.bounceLoop\d+BeatInterval", lambda m, num: ("pad", int(m[1]), num % 8 + 1, "hold")),
]


def translate(kp, num):
    """djay_midi_import's translation, and EXTRA's."""
    m = re.fullmatch(r"turntable(\d)\.loopOutOrDouble", kp)
    if m:   # (LOOP OUT on the panel: Phrase DJ's loop out; djay's doubles a loop already set)
        return ("loopOut", int(m[1]), None, "press")
    tr = dj.translate_keypath(kp)
    if tr:
        return tr
    for pat, fn in EXTRA:
        m = re.fullmatch(pat, kp)
        if m:
            return fn(m, num)
    return None


def djay_file(name):
    return os.path.join(dj.DJAYS, name + ".djayMidiMapping")


def read_djay(name):
    """{key: {sec, plain, shift, pads, light, ctype, sens, kps}} from djay's mapping; key (msg, ch 1-16, num)."""
    with open(djay_file(name), "rb") as f:
        d = plistlib.load(f)
    out, sec = {}, ""
    for c in d.get("controls") or []:
        if "headingTitle" in c and "keyPath" not in c:
            sec = c["headingTitle"]
            continue
        t, kp = c.get("midiMessageType"), c.get("keyPath") or ""
        if t not in (0, 1, 3, 6) or not kp:
            continue
        msg = "note" if t in (0, 1) else "cc" if t == 3 else "pb"
        key = (msg, int(c.get("midiChannel", 0)) + 1, 0 if msg == "pb" else int(c.get("midiData", 0)))
        e = out.setdefault(key, {"sec": sec, "plain": None, "shift": None, "pads": [], "light": None, "ctype": None,
                                 "sens": None, "kps": [], "bm": None, "flip": False})
        e["kps"].append(kp)
        e["anyType"] = e.get("anyType") or c.get("controlType")
        cond = str(c.get("condition") or "")
        if re.fullmatch(r"modifier\d+\s*==\s*[1-9]\d*", cond):
            e["layered"] = True   # (djay's own layers on this message: its pad modes, kept in djay's code)
        if re.fullmatch(r"modifier\d+\s*==\s*0", cond):
            cond = ""
        tr = translate(kp, key[2])
        out_ = c.get("output")
        if isinstance(out_, dict) and e["light"] is None and int(out_.get("midiData", key[2])) == key[2] \
                and out_.get("midiMessageType", t) == t:
            e["light"] = (int(float(out_.get("midiMaxValue", 127))), int(float(out_.get("midiMinValue", 0))))
        if cond.startswith("padMode"):
            if tr and tr[0] == "hotCue":
                e["pads"].append(tr)
            continue
        if cond or not tr:
            continue
        slot = "shift" if c.get("modifier") else "plain"
        if e[slot] is None:
            e[slot] = (tr, c)
            if slot == "plain" or e["ctype"] is None:
                e["ctype"] = c.get("controlType")
                e["sens"] = c
                e["bm"] = c.get("buttonMode")
                e["flip"] = bool(c.get("flipped"))
    return out, d


def read_mixxx(path):
    """{key: [{group, key, desc, opts}]}, {key: (on, off)} (its lights) from a Mixxx mapping."""
    ctl, lights = {}, {}
    if not path:
        return ctl, lights
    root = ET.parse(path).getroot()

    def key_of(st, no):
        ty = st & 0xF0
        msg = "note" if ty in (0x80, 0x90) else "cc" if ty == 0xB0 else "pb" if ty == 0xE0 else None
        return msg and (msg, (st & 15) + 1, 0 if msg == "pb" else no)
    for c in root.iter("control"):
        st, no = int(c.findtext("status", ""), 16), int(c.findtext("midino", ""), 16)
        k = key_of(st, no)
        if not k or st & 0xF0 == 0x80:
            continue
        opts = c.find("options")
        ctl.setdefault(k, []).append({"group": c.findtext("group") or "", "key": c.findtext("key") or "",
                                      "desc": (c.findtext("description") or "").strip(),
                                      "opts": [o.tag.lower() for o in opts] if opts is not None else []})
    for o in root.iter("output"):
        try:
            st, no = int(o.findtext("status", ""), 16), int(o.findtext("midino", ""), 16)
        except ValueError:
            continue
        k = key_of(st, no)
        if k and k not in lights:
            lights[k] = (int(o.findtext("on") or "0x7F", 16), int(o.findtext("off") or "0x00", 16))
    return ctl, lights


def _deck_of(group):
    m = re.search(r"\[Channel(\d)\]", group)
    return int(m.group(1)) if m else None


def _label(mx, de, action, deck, shifted):
    if mx:
        d = mx[0]["desc"]
        d = re.split(r"\s+-\s+", d)[0].strip() if d else ""
        if d:
            return d[:70]
    if de:
        kp = de["kps"][0]
        kp = re.sub(r"^turntable(\d)\.", r"Deck \1: ", kp).replace("mixer.", "Mixer: ").replace("musicLibrary.", "Library: ")
        return (("SHIFT + " if shifted else "") + re.sub(r"([a-z])([A-Z])", r"\1 \2", kp))[:70]
    return action or "?"


def build(spec, mixxx_dir, report):
    dmap, draw = read_djay(spec["djay"])
    mxpath = os.path.join(mixxx_dir, spec["mixxx"]) if spec.get("mixxx") else None
    mmap, mlights = read_mixxx(mxpath)
    fam = spec.get("family", "")
    # 14-bit pairs: Mixxx's msb / lsb of one control (by key and group), else spec's
    lsb_of, is_lsb = {}, set()
    for k, es in mmap.items():
        for e in es:
            base = re.sub(r"(MSB|LSB)$", "", e["key"])
            if k[0] != "cc" or not ("fourteen-bit-msb" in e["opts"] or e["key"].endswith("MSB")):
                continue
            for k2, es2 in mmap.items():   # (its LSB: 32 on, as MIDI has it)
                if k2[0] == "cc" and k2[1] == k[1] and k2[2] == k[2] + 32 and any(
                        ("fourteen-bit-lsb" in x["opts"] or x["key"].endswith("LSB")) and re.sub(r"(MSB|LSB)$", "", x["key"]) == base
                        and x["group"] == e["group"] for x in es2):
                    lsb_of[k] = k2[2]
                    is_lsb.add(k2)
    for (ch, num, lsb) in spec.get("cc14", []):
        lsb_of[("cc", ch, num)] = lsb
        is_lsb.add(("cc", ch, lsb))
    controls = []
    rep = {"both": 0, "djay": 0, "mixxx": 0}
    conflicts = []
    over = spec.get("over", {})
    for key in sorted(set(dmap) | set(mmap), key=lambda k: (k[1], k[0], k[2])):
        if key in is_lsb:
            continue
        msg, ch, num = key
        kid = f"{msg[0]}{ch}.{num:02X}"
        if kid in spec.get("drop", ()):
            continue
        de, mx = dmap.get(key), mmap.get(key)
        rep["both" if de and mx else "djay" if de else "mixxx"] += 1
        d_tr = de and (de["plain"][0] if de["plain"] else None)
        d_sh = de and (de["shift"][0] if de["shift"] else None)
        if de and not d_tr and de["pads"]:
            a, dk, n, _ = de["pads"][0]
            d_tr = ("pad", dk, n, "hold")
        if de and de.get("layered") and d_tr and d_tr[0] in ("hotCue", "hotCueClear"):
            # a pad whose mode djay keeps (hot cues in its first layer, rolls, loops … in the others): Phrase DJ's pad,
            # in the deck's pad mode (with Shift, a hot cue cleared)
            d_tr = ("pad", d_tr[1], d_tr[2], "hold")
        m_tr = None
        for e in mx or []:
            m_tr = mixxx_action(e["group"], e["key"], e["desc"], msg)
            if m_tr:
                m_deck = _deck_of(e["group"])
                break
        # what it does: djay's, else Mixxx's
        if d_tr:
            action, deck, v, kind = d_tr
            mode = None
        elif m_tr:
            action, v, mode = m_tr
            deck, kind = m_deck, None
        else:
            action, deck, v, kind, mode = "", None, None, None, None
        if d_tr and m_tr and m_tr[0] != d_tr[0] and not ({d_tr[0], m_tr[0]} <= JOG | {"jogTouch"} and (d_tr[0] in JOG) == (m_tr[0] in JOG)):
            conflicts.append(f"{kid}: djay {d_tr[0]}({d_tr[2]}) / Mixxx {m_tr[0]}({m_tr[1]}) «{mx[0]['desc'][:40]}»")
        if deck is None:
            deck = (de and next((int(x) for kp in de["kps"] for x in re.findall(r"turntable(\d)", kp)), None)) \
                or next((_deck_of(e["group"]) for e in mx or [] if _deck_of(e["group"])), None) \
                or spec.get("chDeck", {}).get(ch) or 1
        if action == "shift" and fam == "pioneer":
            action = ""   # (a Pioneer sends its Shift layer as messages of its own)
        if deck > 2:   # (decks 3 and 4: Phrase DJ has two)
            action, d_sh, v, mode, kind = "", None, None, None, None
        # its kind
        ctype = de and (de["ctype"] or de.get("anyType"))
        opts = [o for e in mx or [] for o in e["opts"]]
        if msg == "note":
            ckind, value = "button", "unit"
        elif msg == "pb":
            ckind, value = "fader14", "unit"
        elif action in JOG or ctype in ("rotary", "rotary-64") or "selectknob" in opts or action in ("browse", "loopTurn", "keyTurn", "tempoTurn", "fxParam") and kind == "relative":
            ckind = "encoder"
            value = "offset" if ctype == "rotary-64" else "signed" if ctype == "rotary" or "selectknob" in opts \
                else spec.get("jogValue", "offset") if action in JOG else "signed"
        elif kind in ("press", "hold") or (de and de["bm"]):
            ckind, value = "button", "unit"
        else:
            ckind, value = ("fader14" if action in ("fader", "xf", "pitch") else "knob"), "unit"
        c = {"id": kid, "label": _label(mx, de, action, deck, bool(de and de["plain"] and de["plain"][1].get("modifier"))),
             "section": "", "msg": msg, "ch": ch, "num": num, "kind": ckind, "value": value, "deck": min(deck, 4)}
        if key in lsb_of:
            c["msg"], c["lsb"] = "cc14", lsb_of[key]
            if ckind == "knob":
                c["kind"] = "knob"
        b = {"action": action}
        if v is not None:
            b["v"] = v
        if action in JOG:
            b["v"] = spec.get("jogSteps") or (dj._steps(de["sens"]) if de and de["sens"] is not None and de["sens"].get("rotarySensitivity") else 720)
        if ckind == "button":
            bm = de and de["bm"]
            hold = mode == "hold" or kind == "hold" or bm == "hold" or action in ("cue", "jogTouch", "bend", "shift")
            if action:
                b["mode"] = "toggle" if bm == "toggle" else "hold" if hold else "press"
            if action in HOLD_NEG and b.get("mode") == "hold":
                b["off"] = -(v or 1)
            if action == "cue":
                b["v"], b["off"] = 1, 0
            if action == "play" and "v" not in b:
                b["v"] = -1
        elif de and de["flip"] and (ckind != "encoder" or action in JOG):   # (djay "flips" nearly every browse knob: they
            # turn as Phrase DJ's unflipped ones do, the Rane's)
            b["invert"] = True
        c["bind"] = b
        if d_sh and msg == "note" or d_sh and ckind != "button":
            sa, sdk, sv, sk = d_sh
            sb = {"action": sa}
            if sv is not None:
                sb["v"] = sv
            if sa in JOG:
                sb["v"] = b.get("v", 720)
            if ckind == "button" and sa:
                sb["mode"] = "hold" if sk == "hold" or sa in ("cue", "jogTouch") else "press"
                if sa in HOLD_NEG and sb["mode"] == "hold":
                    sb["off"] = -(sv or 1)
            if sa != action or sb.get("v") != b.get("v"):
                c["shiftBind"] = sb
        # its light
        if ckind == "button":
            lt = (de and de["light"]) or mlights.get(key)
            c["light"] = bool(lt) and spec.get("lights", True)
            if lt and fam != "pioneer":
                c["lightOn"], c["lightOff"] = lt
            elif lt:
                c["lightOn"], c["lightOff"] = lt[0] or 127, lt[1]
        controls.append(c)
    pre_triggers(controls)
    # fixes, then what neither says
    byid = {c["id"]: c for c in controls}
    for kid, fix in over.items():
        fix = dict(fix)
        if kid not in byid:
            if fix.get("opt"):   # (a pad of a mode this one may not have)
                continue
            raise SystemExit(f"{spec['name']}: {kid} isn't a message here")
        fix.pop("opt", None)
        if "bind" in fix:
            byid[kid]["bind"] = fix.pop("bind")
        if "shiftBind" in fix:
            sb = fix.pop("shiftBind")
            if sb is None:
                byid[kid].pop("shiftBind", None)
            else:
                byid[kid]["shiftBind"] = sb
        byid[kid].update(fix)
    for c in spec.get("add", []):
        assert c["id"] not in byid, c["id"]
        controls.append(c)
        byid[c["id"]] = c
    bound = 0
    for c in controls:   # (its section: what it does)
        binding = c["bind"]
        assert isinstance(binding, dict)
        a = binding.get("action", "")
        if a:
            bound += 1
        if c.get("section"):
            continue
        c["section"] = "Mixer" if a in MIXER else "Browse" if a in LIBRARY else f"Effects, deck {c['deck']}" if a in FX \
            else f"Pads, deck {c['deck']}" if a in PADS or (a == "beatJump" and c["msg"] == "note" and c["ch"] in spec.get("padChannels", ())) \
            else f"Deck {c['deck']}" if a else "Not mapped (yours to bind)"
    # no two controls with one message
    seen = {}
    for c in controls:
        ks = [(c["msg"] == "note", c["ch"], c["num"], c.get("val"))] + ([(False, c["ch"], c["lsb"], None)] if "lsb" in c else [])
        for k in ks:
            assert k not in seen, (spec["name"], c["id"], seen[k])
            seen[k] = c["id"]
    prof = {"name": spec["name"], "maker": spec["maker"], "match": spec["match"], "generic": True}
    if spec.get("models"):
        prof["models"] = spec["models"]   # (the models it's for, said in Settings, if more than its name)
    if spec.get("audio"):
        prof["audioDevice"] = spec["audio"]
    if spec.get("init"):
        prof["init"] = spec["init"]
    if spec.get("keepAlive"):
        prof["keepAlive"] = spec["keepAlive"]
    srcs = f"djay Pro's mapping ({spec['djay']})" + (f" and the Mixxx community's ({spec['mixxx']}, mixxxdj/mixxx {MIXXX_COMMIT[:8]})" if mxpath else "")
    prof["about"] = (spec["about"] + f" Its messages: from {srcs}; {rep['both']} of {rep['both'] + rep['djay'] + rep['mixxx']} in both. "
                     "Your changes are kept apart, in ~/Library/Application Support/PhraseDJ/MIDI Mappings.")
    prof["sources"] = {"both": rep["both"], "djayOnly": rep["djay"], "mixxxOnly": rep["mixxx"]}
    prof["controls"] = controls
    out = os.path.join(ROOT, "controllers", spec["file"])
    with open(out, "w") as f:
        json.dump(prof, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"{spec['name']:28s} {len(controls):3d} controls, {bound:3d} bound; messages in both {rep['both']}, djay only {rep['djay']}, "
          f"Mixxx only {rep['mixxx']}; {len(conflicts)} disagree")
    if report:
        for x in conflicts:
            print("   ", x)


from controller_specs import SPECS  # noqa: E402  (tools/controller_specs.py)

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    mixxx = args[0]
    only = args[args.index("--only") + 1] if "--only" in args else None
    for s in SPECS:
        name = s["name"]
        assert isinstance(name, str)
        if only and only.lower() not in name.lower():
            continue
        build(s, mixxx, "--report" in args)

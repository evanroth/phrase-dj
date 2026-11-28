"""The controllers tools/make_controllers.py writes: what djay's and Mixxx's mappings don't say. Each: name (the
profile's), file, djay (its mapping's name in djay Pro), mixxx (its file in Mixxx's res/controllers), family ("pioneer":
it sends its Shift layer as messages of its own), match (its MIDI port's names, as djay lists them), audio (its sound
card's name: the mix on outputs 1-2, the headphones on 3-4), init / keepAlive (messages sent when it connects / every
`every` seconds, from the Mixxx scripts), maker and models (Settings' list of them), jogValue / jogSteps (its jog wheels: offset 64 still, or signed; steps a turn),
cc14 [(ch, msb, lsb)], padChannels (its pads' MIDI channels: a beat jump there is a pad), over {id: fields} (fixes:
id as the generator names a message, n<ch>.<num hex> or c<ch>.<num hex>), add [controls], drop [ids]."""


def b(action, **kw):
    return {"action": action, **kw}


def pads(ch, first, deck, fn, label, section=None, light=True):
    """Eight pads (notes first..first+7 on ch) bound by fn(i) → binding."""
    return {f"n{ch}.{first + i:02X}": {"bind": fn(i), "label": f"{label} pad {i + 1}", "deck": deck,
                                         "section": section or f"Pads, deck {deck}", "light": light, "opt": True} for i in range(8)}


def pioneer_pads(k, ch, sch, modes):
    """A Pioneer's pads in each mode, on ch (with Shift: sch): modes {first note: (label, fn or None, shift fn or None)}."""
    o = {}
    for first, (label, fn, sfn) in modes.items():
        o.update(pads(ch, first, k, fn or (lambda i: b("")), label))
        if sfn:
            o.update(pads(sch, first, k, sfn, "SHIFT + " + label))
    return o


HOT = lambda i: b("hotCue", mode="hold", v=i + 1, off=-(i + 1))       # noqa: E731
CLEAR = lambda i: b("hotCueClear", v=i + 1)                             # noqa: E731
ROLL = lambda i: b("pad", mode="hold", v=i + 1, off=-(i + 1))         # noqa: E731
STEM = lambda i: b("stemButton", v=i + 1)                               # noqa: E731
JUMP = lambda i: b("beatJump", mode="press", v=[-1, 1, -2, 2, -4, 4, -8, 8][i])                 # noqa: E731
JUMP_FINE = lambda i: b("beatJump", mode="press", v=[-1, 1, -2, 2, -4, 4, -8, 8][i] / 8)        # noqa: E731
LOOPS = lambda sizes: (lambda i: b("loopSet", v=sizes[i]))              # noqa: E731
PIONEER_KEEPALIVE = "F0 00 40 05 00 00 04 05 00 50 02 F7"


def flx4_like(name, keepalive):
    """The DDJ-FLX4 and the DDJ-400 (the FLX4 is the 400's successor; Mixxx's FLX4 mapping is made from its 400 one)."""
    o = {}
    for k, ch, pch in ((1, 1, 8), (2, 2, 10)):
        o.update({
            f"n{ch}.1B": {"bind": b("padMode", v=0), "label": "HOT CUE (pad mode)"},
            f"n{ch}.20": {"bind": b("padMode", v=2), "label": "BEAT JUMP (pad mode)"},
            f"n{ch}.22": {"bind": b(""), "label": "SAMPLER (pad mode)"},
            f"n{ch}.60": {"bind": b("range")},
            f"n{ch}.11": {"bind": b("loopOut", mode="press")},
            f"n{ch}.4D": {"bind": b("reloop", mode="press"), "label": f"RELOOP/EXIT (DECK{k})"},
            f"n{ch}.51": {"label": f"CUE/LOOP CALL ◄ (DECK{k}): loop ½"},
            f"n{ch}.53": {"label": f"CUE/LOOP CALL ► (DECK{k}): loop ×2"},
        })
        flx4 = name == "DDJ-FLX4"
        # the mode buttons and their pads' notes: the FLX4's as its panel and both sources say; the 400's as djay pairs them
        # (a mode's pads send notes of their own: a button → its pads' range; Mixxx has no 400 pad mode buttons)
        o.update({
            f"n{ch}.1E": {"bind": b("") if flx4 else b("padMode", v=1), "label": "PAD FX1 (pad mode)" if flx4 else "Pad mode button 2 (rolls)"},
            f"n{ch}.69": {"bind": b("padMode", v=3), "label": "SHIFT + HOT CUE: KEYBOARD (pad mode: stems)" if flx4 else "SHIFT + pad mode button 1 (stems)"},
            f"n{ch}.6B": {"bind": b("padMode", v=1) if flx4 else b(""), "label": "SHIFT + PAD FX1: PAD FX2 (pad mode: rolls)" if flx4 else "SHIFT + pad mode button 2"},
            f"n{ch}.6D": {"bind": b("padMode", v=4), "label": "SHIFT + BEAT JUMP: BEAT LOOP (pad mode)" if flx4 else "SHIFT + pad mode button 3 (auto loops)"},
            f"n{ch}.6F": {"bind": b(""), "label": "SHIFT + SAMPLER: KEY SHIFT (pad mode)" if flx4 else "SHIFT + pad mode button 4"},
        })
        modes = {0x00: ("HOT CUE", HOT, CLEAR), 0x20: ("BEAT JUMP", JUMP, JUMP_FINE), 0x30: ("SAMPLER", None, None),
                 0x40: ("KEYBOARD (stems)", STEM, None), 0x60: ("BEAT LOOP", LOOPS([0.25, 0.5, 1, 2, 4, 8, 16, 32]), None),
                 0x70: ("KEY SHIFT", None, None)}
        modes.update({0x10: ("PAD FX1", None, None), 0x50: ("PAD FX2 (rolls)", ROLL, None)} if flx4 else
                     {0x10: ("ROLL", ROLL, None), 0x50: ("PAD FX", None, None)})
        o.update(pioneer_pads(k, pch, pch + 1, modes))
    o.update({
        "n7.41": {"bind": b("libToggle", mode="press"), "label": "BROWSE pressed"},
        "n7.42": {"label": "SHIFT + BROWSE pressed"},
        "n5.47": {"bind": b("fxOn", deck=1), "label": "BEAT FX ON/OFF (deck 1's effects)"},
        "n5.4A": {"bind": b("fxParam", v=-1), "label": "BEAT ◄"},
        "n5.4B": {"bind": b("fxParam", v=1), "label": "BEAT ►"},
        "n5.63": {"bind": b("fxSlot"), "label": "BEAT FX SELECT (next effect)"},
    })
    if name == "DDJ-FLX4":
        o.update({
            "c7.08": {"label": "MASTER LEVEL (the Mac's volume does it)"},
            "c7.0D": {"label": "HEADPHONES LEVEL (works in the controller)"},
    })
    return o


NUMARK_DEMO_OFF = "F0 7E 00 06 01 F7"                  # (the Mixtracks' demo light show off: Mixxx's scripts)
NUMARK_STATUS = "F0 00 20 7F 03 01 F7"                 # (asks for every knob's and fader's place)
PIONEER_SOUND = "the mix plays on its MASTER outputs and the headphones on its PHONES"

def mixtour_pro():
    """The Reloop Mixtour Pro: no jog wheels or tempo faders; per deck a pad mode row (ch 5 / 6, notes 0-7) and eight
    pads (0x14-0x1B; with SHIFT 0x1C-0x23), its SHIFT on ch 16. Only djay has a mapping: from its."""
    o = {"n16.00": {"bind": b("shift", mode="hold"), "label": "SHIFT", "light": False},
         "n16.06": {"bind": b("libToggle", mode="press"), "label": "BROWSE pressed"},
         "n16.07": {"label": "BACK"}}
    for k, ch, pch in ((1, 1, 5), (2, 2, 6)):
        for n, (label, mode) in enumerate((("HOT CUE", 0), ("ROLL", 1), ("PITCH PLAY", None), ("INSTANT FX", None),
                                           ("AUTO LOOP", 4), ("SAMPLER", None), ("SAVED LOOP", None), ("STEMS", 3))):
            o[f"n{pch}.{n:02X}"] = {"bind": b("padMode", v=mode) if mode is not None else b(""), "label": f"Pad mode: {label}",
                                    "section": f"Pads, deck {k}"}
        o.update(pads(pch, 0x14, k, ROLL, "PAD"))
        o.update(pads(pch, 0x1C, k, ROLL, "SHIFT + PAD"))
        o[f"c{ch}.06"] = {"bind": b("beatJump", v=1), "kind": "encoder", "value": "offset",
                          "label": f"Deck {k} encoder (a beat a click)"}
        o[f"n{ch}.03"] = {"bind": b("loop", mode="press"), "label": f"Deck {k} LOOP"}
    return o


SPECS = [
    {
        "name": "DDJ-FLX4", "maker": "Pioneer DJ", "file": "ddj_flx4.json", "djay": "Pioneer DDJ-FLX4", "mixxx": "Pioneer-DDJ-FLX4.midi.xml",
        "family": "pioneer", "match": ["DDJ-FLX4"], "audio": "DDJ-FLX4",
        "init": [PIONEER_KEEPALIVE], "keepAlive": {"msg": PIONEER_KEEPALIVE, "every": 0.2},
        "jogValue": "offset", "jogSteps": 720, "padChannels": (8, 9, 10, 11),
        "about": "The Pioneer DJ / AlphaTheta DDJ-FLX4 (two decks, its own sound card). Chosen as the output in Settings ▸ "
                 "Audio, the mix plays on its MASTER outputs and the headphones on its PHONES. It sends its Shift layer and "
                 "each pad mode's pads as messages of their own; it's sent a keep-alive message (as Mixxx does) or it "
                 "drops into its demo.",
        "over": flx4_like("DDJ-FLX4", True),
    },
    {
        "name": "DDJ-400", "maker": "Pioneer DJ", "file": "ddj_400.json", "djay": "Pioneer DDJ-400", "mixxx": "Pioneer-DDJ-400.midi.xml",
        "family": "pioneer", "match": ["DDJ-400"], "audio": "DDJ-400",
        "init": ["F0 00 40 05 00 00 02 06 00 03 01 F7"],
        "jogValue": "offset", "jogSteps": 720, "padChannels": (8, 9, 10, 11),
        "about": f"The Pioneer DJ DDJ-400 (two decks, its own sound card). Chosen as the output in Settings ▸ Audio, {PIONEER_SOUND}. "
                 "It sends its Shift layer and each pad mode's pads as messages of their own.",
        "over": flx4_like("DDJ-400", False),
    },
    {
        "name": "DDJ-SB3", "maker": "Pioneer DJ", "file": "ddj_sb3.json", "djay": "Pioneer DDJ-SB3", "mixxx": "Pioneer-DDJ-SB3.midi.xml",
        "family": "pioneer", "match": ["DDJ-SB3"], "audio": "DDJ-SB3", "init": ["F0 00 20 7F 03 01 F7"],
        "jogValue": "offset", "jogSteps": 720, "padChannels": (8, 9, 10, 11, 12, 13, 14, 15),
        "about": f"The Pioneer DJ DDJ-SB3 (two decks, four with DECK 3/4, its own sound card). Chosen as the output in Settings ▸ Audio, {PIONEER_SOUND}.",
        "over": {"n7.41": {"bind": b("libToggle", mode="press"), "label": "BROWSE pressed"}},
    },
    {   # (the FLX4's little one, 2025; Mixxx has no mapping for it yet: djay's alone)
        "name": "DDJ-FLX2", "maker": "AlphaTheta", "file": "ddj_flx2.json", "djay": "AlphaTheta DDJ-FLX2",
        "family": "pioneer", "match": ["DDJ-FLX2"], "jogValue": "offset", "jogSteps": 720, "padChannels": (8, 9, 10, 11),
        "about": "The AlphaTheta DDJ-FLX2 (two decks; no sound card of its own: the mix plays on the Mac's output).",
        "over": {},
    },
    {
        "name": "DDJ-200", "maker": "Pioneer DJ", "file": "ddj_200.json", "djay": "Pioneer DDJ-200", "mixxx": "Pioneer DDJ-200.midi.xml",
        "family": "pioneer", "match": ["DDJ-200"], "init": ["F0 00 40 05 00 00 02 0A 00 03 01 F7"],
        "jogValue": "offset", "jogSteps": 720, "padChannels": (8, 9, 10, 11),
        "about": "The Pioneer DJ DDJ-200 (two decks; no sound card of its own: the mix plays on the Mac's output).",
        "over": {},
    },
    {
        "name": "Mixtrack Platinum FX", "maker": "Numark", "file": "numark_mixtrack_platinum_fx.json", "djay": "Numark Mixtrack Platinum FX",
        "mixxx": "Numark Mixtrack Platinum FX.midi.xml", "match": ["MixTrack Platinum FX"], "audio": "Platinum FX",
        "init": [NUMARK_DEMO_OFF, NUMARK_STATUS], "jogValue": "signed", "padChannels": (5, 6, 7, 8),
        "about": "The Numark Mixtrack Platinum FX (two decks, four with DECK 3/4, its own sound card). Chosen as the output "
                 "in Settings ▸ Audio, the mix plays on its master outputs and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "Mixtrack Pro FX", "maker": "Numark", "file": "numark_mixtrack_pro_fx.json", "djay": "Numark Mixtrack Pro FX",
        "mixxx": "Numark Mixtrack Pro FX.midi.xml", "match": ["MixTrack Pro FX"], "audio": "Pro FX",
        "init": [NUMARK_DEMO_OFF, "F0 00 20 7F 03 F7", NUMARK_STATUS], "jogValue": "signed", "padChannels": (5, 6, 7, 8),
        "about": "The Numark Mixtrack Pro FX (two decks, its own sound card). Chosen as the output in Settings ▸ Audio, the "
                 "mix plays on its master outputs and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "DJ2GO2 Touch", "maker": "Numark", "file": "numark_dj2go2_touch.json", "djay": "Numark DJ2GO2 Touch",
        "mixxx": "Numark_DJ2GO2_Touch.midi.xml", "match": ["DJ2GO2 Touch"], "audio": "DJ2GO2",
        "init": ["F0 00 01 3F 3C 48 F7"], "jogValue": "signed", "padChannels": (5, 6, 7, 8),
        "about": "The Numark DJ2GO2 Touch (two decks, its own sound card). Chosen as the output in Settings ▸ Audio, the mix "
                 "plays on its master output and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "Party Mix Live", "maker": "Numark", "models": "Party Mix Live / Party Mix II", "file": "numark_party_mix_live.json", "djay": "Numark Party Mix 2",
        "mixxx": "Numark-Party-Mix.midi.xml", "match": ["Party Mix Live", "Party Mix 2", "Party Mix II"], "audio": "Party Mix",
        "init": ["F0 00 01 3F 38 48 F7"], "jogValue": "signed", "padChannels": (5, 6, 7, 8),
        "about": "The Numark Party Mix Live and Party Mix II (two decks, its own sound card). Chosen as the output in "
                 "Settings ▸ Audio, the mix plays on its master output and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "DJControl Inpulse 200", "maker": "Hercules", "file": "hercules_inpulse_200.json", "djay": "Hercules DJControl Inpulse 200",
        "mixxx": "Hercules_DJControl_Inpulse_200.midi.xml", "match": ["DJControl Inpulse 200"], "audio": "Inpulse 200",
        "jogValue": "signed", "padChannels": (6, 7, 8, 9),
        "about": "The Hercules DJControl Inpulse 200, the first one (two decks, its own sound card). Chosen as the output in "
                 "Settings ▸ Audio, the mix plays on its master output and the headphones on its headphone socket.",
        "over": {},
    },
    {   # (Mixxx's Inpulse 200 mapping is the first one's: the MK2's pads are laid out otherwise; djay's alone)
        "name": "DJControl Inpulse 200 MK2", "maker": "Hercules", "file": "hercules_inpulse_200_mk2.json", "djay": "Hercules DJ Control Inpulse 200 MK2",
        "match": ["DJControl Inpulse 200 Mk2"], "audio": "Inpulse 200",
        "jogValue": "signed", "padChannels": (6, 7, 8, 9),
        "about": "The Hercules DJControl Inpulse 200 MK2 (two decks, its own sound card). Chosen as the output in Settings ▸ "
                 "Audio, the mix plays on its master output and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "DJControl Inpulse 300", "maker": "Hercules", "models": "DJControl Inpulse 300 / 300 MK2", "file": "hercules_inpulse_300.json", "djay": "Hercules DJControl Inpulse 300 MK2",
        "mixxx": "Hercules_DJControl_Inpulse_300.midi.xml", "match": ["DJControl Inpulse 300"], "audio": "Inpulse 300",
        "jogValue": "signed", "padChannels": (6, 7, 8, 9),
        "about": "The Hercules DJControl Inpulse 300 and 300 MK2 (two decks, its own sound card). Chosen as the output in "
                 "Settings ▸ Audio, the mix plays on its master output and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "DJControl Inpulse 500", "maker": "Hercules", "file": "hercules_inpulse_500.json", "djay": "Hercules DJ Control Inpulse 500",
        "mixxx": "Hercules_DJControl_Inpulse_500.midi.xml", "match": ["DJControl Inpulse 500"], "audio": "Inpulse 500",
        "jogValue": "signed", "padChannels": (6, 7, 8, 9),
        "about": "The Hercules DJControl Inpulse 500 (two decks, its own sound card). Chosen as the output in Settings ▸ "
                 "Audio, the mix plays on its master output and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "MC7000", "maker": "Denon DJ", "file": "denon_mc7000.json", "djay": "Denon DJ MC7000", "mixxx": "Denon-MC7000.midi.xml",
        "match": ["DENON DJ MC7000", "MC7000"], "audio": "MC7000", "init": ["F0 00 20 7F 03 01 F7"],
        "cc14": [(1, 0x09, 0x77), (2, 0x09, 0x77)],   # (its pitch faders: MSB 9, LSB 119, as Mixxx's script has them)
        "jogValue": "signed", "padChannels": (),
        "about": "The Denon DJ MC7000 (four decks: Phrase DJ's two on 1 and 2; its own sound card). Chosen as the output in "
                 "Settings ▸ Audio, the mix plays on its master outputs and the headphones on its headphone socket.",
        "over": {},
    },
    {
        "name": "Mixtour Pro", "maker": "Reloop", "file": "reloop_mixtour_pro.json", "djay": "Reloop MIXTOUR PRO",
        "match": ["Reloop Mixtour Pro", "Mixtour Pro"], "audio": "Mixtour Pro",
        "jogValue": "signed", "padChannels": (5, 6),
        "about": "The Reloop Mixtour Pro (four channels: Phrase DJ's two decks on 1 and 2; its own sound card). Chosen as the "
                 "output in Settings ▸ Audio, the mix plays on its master output and the headphones on its headphone socket. "
                 "Its pads play the deck's pad mode, as Phrase DJ's own pads do (djay keeps the Mixtour Pro's pad modes in "
                 "its own code); with SHIFT, the pads' second row (in hot cues: clear one).",
        "over": mixtour_pro(),
    },
]

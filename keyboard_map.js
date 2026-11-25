// Keyboard shortcuts for TWO / FOUR DECK: the built-in layouts (Phrase DJ's and djay Pro's), your own saved sets, and
// the key names they're written in. twodeck.html plays them; Settings ▸ Keyboard edits them. Your sets and the one in
// use are kept in the page's storage (djay.keyboard).
//
// A layout is a list of "key": "action" pairs:
//   keys     where the key is on the keyboard (the same keys whatever its language): "Q", "1", ";", "Space", "Return",
//            "Left", with any modifiers first: "Shift+Q", "Alt+W", "Cmd+Left", "Ctrl+Alt+3"
//   actions  "deck1.play", "deck2.hotCue3" … for a deck (ACTIONS.deck), or "playLast", "library", "view" (ACTIONS.page)
(() => {
const STEMS = ["Vocals", "Melody", "Bass", "Drums"];
const n4 = [1, 2, 3, 4];
// [id, what it does, held: it acts until the key is let go]
const ACTIONS = {
  deck: [
    ["play", "Play / pause"], ["cue", "CUE (held: plays from the cue point)", true], ["sync", "Sync"], ["keySync", "Key sync"],
    ["load", "Load the song clicked in the library"],
    ...n4.map(n => [`hotCue${n}`, `Hot cue ${n} (empty: set it; held: play from it)`, true]),
    ...n4.map(n => [`setCue${n}`, `Set hot cue ${n} here`]),
    ...n4.map(n => [`clearCue${n}`, `Clear hot cue ${n}`]),
    ...n4.map(n => [`stem${n}`, `${STEMS[n - 1]} on / off`]),
    ...n4.map(n => [`solo${n}`, `${STEMS[n - 1]} alone (again: all back)`]),
    ["jumpBack", "Back 1 bar"], ["jumpFwd", "Forward 1 bar"], ["jumpBack8", "Back 8 bars"], ["jumpFwd8", "Forward 8 bars"],
    ["nudgeDown", "Nudge slower", true], ["nudgeUp", "Nudge faster", true], ["tempoDown", "Tempo −0.1 BPM"], ["tempoUp", "Tempo +0.1 BPM"],
    ["loop", "Loop on / off"], ["loopIn", "Loop in"], ["loopOut", "Loop out"], ["reloop", "Reloop"], ["loopHalf", "Loop ÷ 2"], ["loopDouble", "Loop × 2"],
  ],
  page: [["playLast", "Play / pause the deck used last"], ["library", "Open / close the library"], ["view", "Waveforms: one lane / stem lanes"]],
};

const deckKeys = (d, keys) => Object.fromEntries(Object.entries(keys).map(([k, a]) => [k, `deck${d}.${a}`]));
const PRESETS = {
  // deck 1 under the left hand, deck 2 under the right, the same keys in the same places
  phrasedj: { name: "Phrase DJ", keys: {
    ...deckKeys(1, { "1": "hotCue1", "2": "hotCue2", "3": "hotCue3", "4": "hotCue4", "Shift+1": "clearCue1", "Shift+2": "clearCue2", "Shift+3": "clearCue3", "Shift+4": "clearCue4",
      "Q": "stem1", "W": "stem2", "E": "stem3", "R": "stem4", "Shift+Q": "solo1", "Shift+W": "solo2", "Shift+E": "solo3", "Shift+R": "solo4",
      "A": "nudgeDown", "S": "nudgeUp", "D": "jumpBack", "F": "jumpFwd", "Shift+D": "jumpBack8", "Shift+F": "jumpFwd8",
      "Z": "cue", "X": "play", "C": "sync", "Shift+G": "load", "Cmd+Left": "load" }),
    ...deckKeys(2, { "7": "hotCue1", "8": "hotCue2", "9": "hotCue3", "0": "hotCue4", "Shift+7": "clearCue1", "Shift+8": "clearCue2", "Shift+9": "clearCue3", "Shift+0": "clearCue4",
      "U": "stem1", "I": "stem2", "O": "stem3", "P": "stem4", "Shift+U": "solo1", "Shift+I": "solo2", "Shift+O": "solo3", "Shift+P": "solo4",
      "J": "nudgeDown", "K": "nudgeUp", "L": "jumpBack", ";": "jumpFwd", "Shift+L": "jumpBack8", "Shift+;": "jumpFwd8",
      "M": "cue", ",": "play", ".": "sync", "Shift+H": "load", "Cmd+Right": "load" }),
    "Space": "playLast", "Return": "library", "V": "view",
  } },
  // djay Pro for Mac's default shortcuts (help.algoriddim.com/user-manual/djay-pro-mac/settings/shortcuts), for what
  // Phrase DJ has: its skip backward / forward are a bar here, its pitch bend a nudge
  djay: { name: "djay Pro", keys: {
    ...deckKeys(1, { "1": "play", "2": "sync", "Shift+2": "keySync", "3": "jumpBack", "4": "jumpFwd", "Alt+3": "nudgeDown", "Alt+4": "nudgeUp",
      "Ctrl+Alt+3": "tempoDown", "Ctrl+Alt+4": "tempoUp", "Q": "cue", "W": "hotCue1", "E": "hotCue2", "R": "hotCue3", "T": "hotCue4",
      "Alt+W": "setCue1", "Alt+E": "setCue2", "Alt+R": "setCue3", "Alt+T": "setCue4",
      "A": "loop", "S": "loopIn", "D": "loopOut", "Alt+A": "reloop", "Alt+S": "loopHalf", "Alt+D": "loopDouble", "Cmd+Left": "load" }),
    ...deckKeys(2, { "0": "play", "9": "sync", "Shift+9": "keySync", "7": "jumpBack", "8": "jumpFwd", "Alt+7": "nudgeDown", "Alt+8": "nudgeUp",
      "Ctrl+Alt+7": "tempoDown", "Ctrl+Alt+8": "tempoUp", "P": "cue", "O": "hotCue1", "I": "hotCue2", "U": "hotCue3", "Y": "hotCue4",
      "Alt+O": "setCue1", "Alt+I": "setCue2", "Alt+U": "setCue3", "Alt+Y": "setCue4",
      "L": "loop", "J": "loopIn", "K": "loopOut", "Alt+L": "reloop", "Alt+J": "loopHalf", "Alt+K": "loopDouble", "Cmd+Right": "load" }),
    "Space": "playLast", "Return": "library",
  } },
};

// ---- key names ↔ the event's code (where the key is)
const NAMED = { Space: "Space", Return: "Enter", Tab: "Tab", Delete: "Backspace", Left: "ArrowLeft", Right: "ArrowRight", Up: "ArrowUp",
  Down: "ArrowDown", ";": "Semicolon", "'": "Quote", ",": "Comma", ".": "Period", "/": "Slash", "[": "BracketLeft", "]": "BracketRight",
  "\\": "Backslash", "-": "Minus", "=": "Equal", "`": "Backquote" };
const NAME_OF = Object.fromEntries(Object.entries(NAMED).map(([n, c]) => [c, n]));
const SHOWN = { Space: "Space", Return: "↩", Tab: "⇥", Delete: "⌫", Left: "←", Right: "→", Up: "↑", Down: "↓" };
const MODS = [["Ctrl", "ctrlKey", "⌃"], ["Alt", "altKey", "⌥"], ["Shift", "shiftKey", "⇧"], ["Cmd", "metaKey", "⌘"]];
const codeOf = name => /^[A-Z]$/.test(name) ? `Key${name}` : /^[0-9]$/.test(name) ? `Digit${name}` : /^F([1-9]|1[0-9])$/.test(name) ? name : NAMED[name];
const nameOf = code => /^Key[A-Z]$/.test(code) ? code.slice(3) : /^Digit[0-9]$/.test(code) ? code.slice(5) : /^F([1-9]|1[0-9])$/.test(code) ? code : NAME_OF[code];

/** "alt+shift+w" → "Alt+Shift+W" (modifiers in the Mac's order), or null if the key isn't one we know. */
function canonical(combo) {
  const parts = String(combo).split("+").map(s => s.trim()), last = parts.pop() || (parts.length ? "+" : "");
  const key = last.length === 1 ? last.toUpperCase() : last[0].toUpperCase() + last.slice(1).toLowerCase();
  if (!codeOf(key)) return null;
  const have = new Set(parts.map(p => p.toLowerCase().replace(/^(option|opt)$/, "alt").replace(/^(command|meta)$/, "cmd").replace(/^control$/, "ctrl")));
  return [...MODS.filter(([m]) => have.has(m.toLowerCase())).map(([m]) => m), key].join("+");
}
/** A key press as a layout writes it ("Shift+Q"), or null for a key that isn't one (a modifier alone, an unknown key). */
function fromEvent(e) {
  const key = nameOf(e.code);
  return key ? [...MODS.filter(([, p]) => e[p]).map(([m]) => m), key].join("+") : null;
}
/** As a key cap shows it: "⌥⇧W", "⌘←". */
function pretty(combo) {
  const parts = String(combo).split("+"), key = parts.pop();
  return parts.map(p => (MODS.find(([m]) => m === p) || [, , p])[2]).join("") + (SHOWN[key] || key);
}

// ---- what an action is
const BY_ID = new Map([...ACTIONS.deck.map(a => [a[0], { label: a[1], hold: !!a[2], deck: true }]), ...ACTIONS.page.map(a => [a[0], { label: a[1], deck: false }])]);
/** "deck2.hotCue3" → { deck: 1 (0-based), act: "hotCue3", label, hold }, or null if it isn't one. */
function action(s) {
  const m = /^(?:deck([1-4])\.)?(\w+)$/.exec(String(s)), a = m && BY_ID.get(m[2]);
  if (!a || a.deck !== !!m[1]) return null;
  return { deck: m[1] ? +m[1] - 1 : null, act: m[2], label: a.label, hold: !!a.hold };
}

// ---- your sets, and which is in use
const STORE = "djay.keyboard";
function load() {
  let s = null; try { s = JSON.parse(localStorage.getItem(STORE) || "null"); } catch (_) {}
  return { use: (s && s.use) || "phrasedj", sets: (s && s.sets && typeof s.sets === "object") ? s.sets : {} };
}
function save(st) { try { localStorage.setItem(STORE, JSON.stringify(st)); } catch (_) {} }
function layouts(st = load()) {
  return [...Object.entries(PRESETS).map(([id, l]) => ({ id, ...l, builtIn: true })), ...Object.entries(st.sets).map(([id, l]) => ({ id, ...l, builtIn: false }))];
}
function current(st = load()) { return layouts(st).find(l => l.id === st.use) || { id: "phrasedj", ...PRESETS.phrasedj, builtIn: true }; }
/** A layout as the page plays it: "Shift+Q" → its action. Keys or actions it doesn't know are left out. */
function compile(layout) {
  const m = new Map();
  for (const [k, a] of Object.entries((layout && layout.keys) || {})) { const c = canonical(k), x = action(a); if (c && x) m.set(c, x); }
  return m;
}

window.PhraseKeys = { ACTIONS, PRESETS, STORE, canonical, fromEvent, pretty, action, load, save, layouts, current, compile };
})();

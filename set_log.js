// One line about a song for PhraseDJ.log, so a set can be followed afterwards: who and what, its tempo, whose grid it is,
// and a warning when that grid's tempo jumps an octave (a deck synced to it changes speed there). Shared by the deck
// modes (served at /set-log.js).
window.songLog = info => {
  if (!info) return "no song";
  const b = info.beats || [], w = [];
  for (let i = 0; i + 16 < b.length; i += 16) w.push(960 / (b[i + 16] - b[i]));   // (BPM over each 16 beats)
  const lo = Math.min(...w), hi = Math.max(...w);
  return `${info.artist ? `${info.artist} – ` : ""}${info.title} (${String(info.uuid || "").slice(0, 8)})` +
    ` · ${info.bpm ? info.bpm.toFixed(2) : "?"} BPM · ${info.noGrid ? "no grid" : info.gridSource === "djay6" ? "djay 6's grid" : info.gridSource === "estimate" ? "Phrase DJ's grid" : "djay's grid"}` +
    (info.gridNote ? ` (${info.gridNote})` : "") + (w.length && hi > 1.4 * lo ? ` · grid tempo jumps ${lo.toFixed(0)}–${hi.toFixed(0)} BPM` : "") +
    (info.keyIndex != null ? ` · key ${info.keyIndex}` : "");
};

// The section color dice for the deck modes (TWO / FOUR DECK, AUTO-MODE, MASHUP): new colors for the sections of every
// song on the decks, picked as PHRASE EDITOR's dice picks them (HTML color names, far apart, never ones that vanish against
// the background, never one like the playhead's red), saved with each song (POST /api/section-colors/<uuid>), so they show in every mode.
//   SectionDice.shuffle([{uuid, info}...]) -> Promise of the number of songs recolored (info.colors is updated)
(() => {
const HTML_COLORS = "AliceBlue F0F8FF AntiqueWhite FAEBD7 Aqua 00FFFF Aquamarine 7FFFD4 Azure F0FFFF Beige F5F5DC Bisque FFE4C4 Black 000000 BlanchedAlmond FFEBCD Blue 0000FF BlueViolet 8A2BE2 Brown A52A2A BurlyWood DEB887 CadetBlue 5F9EA0 Chartreuse 7FFF00 Chocolate D2691E Coral FF7F50 CornflowerBlue 6495ED Cornsilk FFF8DC Crimson DC143C Cyan 00FFFF DarkBlue 00008B DarkCyan 008B8B DarkGoldenrod B8860B DarkGray A9A9A9 DarkGreen 006400 DarkKhaki BDB76B DarkMagenta 8B008B DarkOliveGreen 556B2F DarkOrange FF8C00 DarkOrchid 9932CC DarkRed 8B0000 DarkSalmon E9967A DarkSeaGreen 8FBC8F DarkSlateBlue 483D8B DarkSlateGray 2F4F4F DarkTurquoise 00CED1 DarkViolet 9400D3 DeepPink FF1493 DeepSkyBlue 00BFFF DimGray 696969 DodgerBlue 1E90FF FireBrick B22222 FloralWhite FFFAF0 ForestGreen 228B22 Fuchsia FF00FF Gainsboro DCDCDC GhostWhite F8F8FF Gold FFD700 Goldenrod DAA520 Gray 808080 Green 008000 GreenYellow ADFF2F Honeydew F0FFF0 HotPink FF69B4 IndianRed CD5C5C Indigo 4B0082 Ivory FFFFF0 Khaki F0E68C Lavender E6E6FA LavenderBlush FFF0F5 LawnGreen 7CFC00 LemonChiffon FFFACD LightBlue ADD8E6 LightCoral F08080 LightCyan E0FFFF LightGoldenrodYellow FAFAD2 LightGray D3D3D3 LightGreen 90EE90 LightPink FFB6C1 LightSalmon FFA07A LightSeaGreen 20B2AA LightSkyBlue 87CEFA LightSlateGray 778899 LightSteelBlue B0C4DE LightYellow FFFFE0 Lime 00FF00 LimeGreen 32CD32 Linen FAF0E6 Magenta FF00FF Maroon 800000 MediumAquamarine 66CDAA MediumBlue 0000CD MediumOrchid BA55D3 MediumPurple 9370DB MediumSeaGreen 3CB371 MediumSlateBlue 7B68EE MediumSpringGreen 00FA9A MediumTurquoise 48D1CC MediumVioletRed C71585 MidnightBlue 191970 MintCream F5FFFA MistyRose FFE4E1 Moccasin FFE4B5 NavajoWhite FFDEAD Navy 000080 OldLace FDF5E6 Olive 808000 OliveDrab 6B8E23 Orange FFA500 OrangeRed FF4500 Orchid DA70D6 PaleGoldenrod EEE8AA PaleGreen 98FB98 PaleTurquoise AFEEEE PaleVioletRed DB7093 PapayaWhip FFEFD5 PeachPuff FFDAB9 Peru CD853F Pink FFC0CB Plum DDA0DD PowderBlue B0E0E6 Purple 800080 RebeccaPurple 663399 Red FF0000 RosyBrown BC8F8F RoyalBlue 4169E1 SaddleBrown 8B4513 Salmon FA8072 SandyBrown F4A460 SeaGreen 2E8B57 Seashell FFF5EE Sienna A0522D Silver C0C0C0 SkyBlue 87CEEB SlateBlue 6A5ACD SlateGray 708090 Snow FFFAFA SpringGreen 00FF7F SteelBlue 4682B4 Tan D2B48C Teal 008080 Thistle D8BFD8 Tomato FF6347 Turquoise 40E0D0 Violet EE82EE Wheat F5DEB3 White FFFFFF WhiteSmoke F5F5F5 Yellow FFFF00 YellowGreen 9ACD32".split(" ").reduce((m, v, i, a) => (i % 2 ? m : (m[a[i].toLowerCase()] = { name: a[i], rgb: [0, 2, 4].map(j => parseInt(a[i + 1].slice(j, j + 2), 16)) }, m)), {});
function oklab([r, g, b]) {
  const lin = c => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
  const [R, G, B] = [lin(r), lin(g), lin(b)];
  const l = Math.cbrt(0.4122214708 * R + 0.5363325363 * G + 0.0514459929 * B), m = Math.cbrt(0.2119034982 * R + 0.6806995451 * G + 0.1073969566 * B),
    s2 = Math.cbrt(0.0883024619 * R + 0.2817188376 * G + 0.6299787005 * B);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s2, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s2, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s2];
}
// HTML color names for the picker and dice, in hue order (light to dark within a hue).
// Grays, whites and black are left out: anything named white/gray/black/silver/gainsboro, anything nearly
// colorless, and the very pale tints that read as white (Snow, Ivory, Honeydew, MintCream, ...).
for (const c of Object.values(HTML_COLORS)) { c.lab = oklab(c.rgb); c.chroma = Math.hypot(c.lab[1], c.lab[2]); c.hue = Math.atan2(c.lab[2], c.lab[1]); }
// never a color like the playhead's red (#d03b3b; #e66767 dark): close to it (OKLab), or a strong color of its hue
const PLAYHEAD_LABS = [oklab([208, 59, 59]), oklab([230, 103, 103])], PLAYHEAD_HUE = Math.atan2(PLAYHEAD_LABS[0][2], PLAYHEAD_LABS[0][1]);
const likePlayhead = c => PLAYHEAD_LABS.some(p => Math.hypot(...p.map((v, i) => v - c.lab[i])) < 0.12)
  || (c.chroma > 0.1 && Math.abs(((c.hue - PLAYHEAD_HUE + 3 * Math.PI) % (2 * Math.PI)) - Math.PI) < 0.3);
const isNeutral = c => /white|gray|grey|black|silver|gainsboro/i.test(c.name) || c.chroma < 0.04 || (c.lab[0] > 0.965 && c.chroma < 0.08);
const PICKER_COLORS = Object.values(HTML_COLORS).filter(c => !isNeutral(c) && !likePlayhead(c))
  .sort((p, q) => (Math.round(p.hue * 6) - Math.round(q.hue * 6)) || (q.lab[0] - p.lab[0]));
const currentTheme = () => document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
function diceColors() { const dark = currentTheme() === "dark"; return PICKER_COLORS.filter(c => (dark ? c.lab[0] > 0.32 : c.lab[0] < 0.9)); }
function randomColors(types) {
  const pool = diceColors().sort(() => Math.random() - 0.5), out = {}, used = [];
  for (const L of types) {
    let pick = null;
    for (const minDist of [0.14, 0.1, 0.06, 0]) {
      pick = pool.find(c => !used.includes(c) && used.every(u => Math.hypot(...u.lab.map((v, i) => v - c.lab[i])) >= minDist));
      if (pick) break;
    }
    used.push(pick); out[L] = pick.name;
  }
  return out;
}
async function shuffle(decks) {
  const seen = new Set(); let n = 0;
  for (const { uuid, info } of decks) {
    if (!uuid || !info || seen.has(uuid)) continue;
    seen.add(uuid);
    const types = [...new Set((info.sections || []).map(z => z.type))];
    if (!types.length) continue;
    const colors = randomColors(types);
    const r = await fetch(`/api/section-colors/${uuid}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ colors }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.status);
    info.colors = j.colors; n++;
  }
  return n;
}
// a saved section color the waveform may use (not one like the playhead's red; an unknown name: yes)
const usable = name => { const c = HTML_COLORS[String(name || "").toLowerCase()]; return !c || !likePlayhead(c); };
window.SectionDice = { shuffle, randomColors, usable };
})();

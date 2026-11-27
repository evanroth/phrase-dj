// The theme and the highlight colour, put into every page (and the Settings overlay) as it starts, so its canvases
// read them too; an open page follows a change (the storage event).
//   Theme (localStorage "djay.theme"): a theme, with ":dark" for its inverted version (the Invert button: __djayInvert);
//   the old System / Light / Dark read as HTML Colors (Dark inverted):
//     "html"   HTML Colors: the light look, every colour an HTML colour name (panels, highlight, sections, labels);
//     "all"    All Colors: the pages' own light look; any colour can be picked;
//     "evan"   (after evan-roth.com: white, black type, square corners, and its pyramid's 12 stripe colours);
//     "fills"  Fiber Optics (after evan-roth.com/~/shows; was Color Fills, first "shows"): every colour from the site's
//              12, the waveforms' too; every block of the page on its own colour, dealt at random, and the sections'
//              colours dealt from them (a song's own picks give way); the dice deals them all again;
//     "fills+" Fiber Optics+: the same, each block's controls on a second colour of their own;
//     "grad"   Gradient: Fiber Optics+ with every block a gradient of two, and every section of the waveforms too.
//   A new copy starts in Gradient. A theme chosen starts on its default look: yours (the heart), or for Gradient its
//   own (GRAD_LOOK, Evan's look of 2026-11-22); the dice deals new colours.
//   In every theme, ⌥-click a block to pick its colours from what the theme allows.
//   User themes (localStorage "djay.userThemes", the default's id in "djay.userTheme"): a look saved with the heart
//   button (after Invert, put into each page here): the theme with its inversion, the highlight colour, and in Color
//   Fills the colours dealt to the blocks and sections; the newest saved is the default, the app opens with it.
//   Settings ▸ User themes lists them (__djayLooks: use, rename, delete).
//   Highlight (localStorage "djay.highlight"): an HTML colour name (knob arcs, Sync / Key sync / cue buttons, progress
//   bars, focus rings: every page's --seq); DeepPink unless set ("original": the pages' own blue). A palette theme
//   brings its own unless a highlight was chosen.
extension AppDelegate {
    static let highlightScript = """
    (() => {
      // the site's 12 (evan-roth.com: .color-1 … .color-12); white type on the dark ones
      const SITE = ["#2531F5", "#EF8732", "#75FB4C", "#964B00", "#737F8F", "#FFFFFF", "#E93423", "#000000", "#FFFF55", "#8218F6", "#ED72B1", "#75FBFE"];
      const WHITE_INK = new Set(["#2531F5", "#000000", "#8218F6", "#964B00", "#737F8F"]);
      const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)).join(", ");
      // the HTML colour names (the HTML Colors theme: every colour one of these), name → "#RRGGBB"
      const HTML_NAMES = (() => { const a = "AliceBlue F0F8FF AntiqueWhite FAEBD7 Aqua 00FFFF Aquamarine 7FFFD4 Azure F0FFFF Beige F5F5DC Bisque FFE4C4 Black 000000 BlanchedAlmond FFEBCD Blue 0000FF BlueViolet 8A2BE2 Brown A52A2A BurlyWood DEB887 CadetBlue 5F9EA0 Chartreuse 7FFF00 Chocolate D2691E Coral FF7F50 CornflowerBlue 6495ED Cornsilk FFF8DC Crimson DC143C Cyan 00FFFF DarkBlue 00008B DarkCyan 008B8B DarkGoldenrod B8860B DarkGray A9A9A9 DarkGreen 006400 DarkKhaki BDB76B DarkMagenta 8B008B DarkOliveGreen 556B2F DarkOrange FF8C00 DarkOrchid 9932CC DarkRed 8B0000 DarkSalmon E9967A DarkSeaGreen 8FBC8F DarkSlateBlue 483D8B DarkSlateGray 2F4F4F DarkTurquoise 00CED1 DarkViolet 9400D3 DeepPink FF1493 DeepSkyBlue 00BFFF DimGray 696969 DodgerBlue 1E90FF FireBrick B22222 FloralWhite FFFAF0 ForestGreen 228B22 Fuchsia FF00FF Gainsboro DCDCDC GhostWhite F8F8FF Gold FFD700 Goldenrod DAA520 Gray 808080 Green 008000 GreenYellow ADFF2F Honeydew F0FFF0 HotPink FF69B4 IndianRed CD5C5C Indigo 4B0082 Ivory FFFFF0 Khaki F0E68C Lavender E6E6FA LavenderBlush FFF0F5 LawnGreen 7CFC00 LemonChiffon FFFACD LightBlue ADD8E6 LightCoral F08080 LightCyan E0FFFF LightGoldenrodYellow FAFAD2 LightGray D3D3D3 LightGreen 90EE90 LightPink FFB6C1 LightSalmon FFA07A LightSeaGreen 20B2AA LightSkyBlue 87CEFA LightSlateGray 778899 LightSteelBlue B0C4DE LightYellow FFFFE0 Lime 00FF00 LimeGreen 32CD32 Linen FAF0E6 Magenta FF00FF Maroon 800000 MediumAquamarine 66CDAA MediumBlue 0000CD MediumOrchid BA55D3 MediumPurple 9370DB MediumSeaGreen 3CB371 MediumSlateBlue 7B68EE MediumSpringGreen 00FA9A MediumTurquoise 48D1CC MediumVioletRed C71585 MidnightBlue 191970 MintCream F5FFFA MistyRose FFE4E1 Moccasin FFE4B5 NavajoWhite FFDEAD Navy 000080 OldLace FDF5E6 Olive 808000 OliveDrab 6B8E23 Orange FFA500 OrangeRed FF4500 Orchid DA70D6 PaleGoldenrod EEE8AA PaleGreen 98FB98 PaleTurquoise AFEEEE PaleVioletRed DB7093 PapayaWhip FFEFD5 PeachPuff FFDAB9 Peru CD853F Pink FFC0CB Plum DDA0DD PowderBlue B0E0E6 Purple 800080 RebeccaPurple 663399 Red FF0000 RosyBrown BC8F8F RoyalBlue 4169E1 SaddleBrown 8B4513 Salmon FA8072 SandyBrown F4A460 SeaGreen 2E8B57 Seashell FFF5EE Sienna A0522D Silver C0C0C0 SkyBlue 87CEEB SlateBlue 6A5ACD SlateGray 708090 Snow FFFAFA SpringGreen 00FF7F SteelBlue 4682B4 Tan D2B48C Teal 008080 Thistle D8BFD8 Tomato FF6347 Turquoise 40E0D0 Violet EE82EE Wheat F5DEB3 White FFFFFF WhiteSmoke F5F5F5 Yellow FFFF00 YellowGreen 9ACD32".split(" "), o = {};
        for (let i = 0; i < a.length; i += 2) o[a[i]] = "#" + a[i + 1]; return o; })();
      const HTML_HEX = [...new Set(Object.values(HTML_NAMES))];
      const nameOf = h => Object.keys(HTML_NAMES).find(n => HTML_NAMES[n] === String(h).toUpperCase()) || h;
      // the palette themes' tokens, light, then dark (Invert)
      const BASE = `
        --muted: #70808F !important; --select: #E3E6FF !important;
        --play: #FF0200 !important; --on: #00B300 !important;
        --loop: rgba(34, 50, 251, 0.12) !important; --loop-edge: #2232FB !important;
        --cue-1: #FF7F00 !important; --cue-2: #00FF00 !important; --cue-3: #FEFF00 !important; --cue-4: #FF69B4 !important;
        --cue-5: #00FFFF !important; --cue-6: #70808F !important; --cue-7: #964B00 !important; --cue-8: #8F00FF !important;
        --sec-1: 34, 50, 251; --sec-2: 255, 127, 0; --sec-3: 0, 200, 0; --sec-4: 143, 0, 255; --sec-5: 150, 75, 0; --sec-6: 0, 190, 200; --sec-7: 255, 105, 180;`;
      const LIGHT = `
        --bg: #FFFFFF !important; --panel: #F4F4F4 !important; --ink: #000000 !important; --ink-2: #1A1A1A !important;
        --line: #000000 !important; --grid: #C8C8C8 !important; --chip-ink: #000000 !important;
        --wave-free: #70808F !important; --wave-free-soft: #C9CFD6 !important; color-scheme: light !important;`;
      const DARK = `
        --bg: #000000 !important; --panel: #0C0C0C !important; --ink: #FFFFFF !important; --ink-2: #E6E6E6 !important;
        --line: #FFFFFF !important; --grid: #3A3A3A !important; --chip-ink: #FFFFFF !important; --muted: #9AA3AD !important;
        --select: rgba(117, 251, 254, 0.16) !important; --wave-free: #9AA3AD !important; --wave-free-soft: #3A4048 !important;
        color-scheme: dark !important;`;
      // Color Fills: only the site's 12 (greys are its slate; see-through ones are its colours, thinned)
      const S = c => SITE[c - 1], SLATE = S(5);
      const FILLS = `
        --bg: #FFFFFF !important; --panel: #FFFFFF !important; --ink: #000000 !important; --ink-2: #000000 !important;
        --line: #000000 !important; --grid: rgba(${rgb(SLATE)}, 0.45) !important; --chip-ink: #000000 !important; --muted: ${SLATE} !important;
        --select: rgba(${rgb(S(1))}, 0.14) !important; --seq: ${S(1)} !important; --play: ${S(7)} !important; --on: ${S(3)} !important;
        --loop: rgba(${rgb(S(2))}, 0.22) !important; --loop-edge: ${S(2)} !important;
        --wave-free: ${SLATE} !important; --wave-free-soft: rgba(${rgb(SLATE)}, 0.45) !important;
        --cue-1: ${S(2)} !important; --cue-2: ${S(3)} !important; --cue-3: ${S(12)} !important; --cue-4: ${S(11)} !important;
        --cue-5: ${S(1)} !important; --cue-6: ${S(10)} !important; --cue-7: ${S(4)} !important; --cue-8: ${SLATE} !important;   /* (the eight that show on white: not white, black, yellow or the playhead's red) */
        --g-V: ${S(11)} !important; --g-B: ${S(1)} !important; --g-D: ${S(2)} !important; --g-OT: ${S(1)} !important; --g-BA: ${S(10)} !important;
        --fx-vol: #000000 !important; --fx-filter: ${S(10)} !important; --fx-echo: ${S(2)} !important;
        --body: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif !important;
        --display: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif !important;
        color-scheme: light !important;`;
      const FILLS_DARK = `
        --bg: #000000 !important; --panel: #000000 !important; --ink: #FFFFFF !important; --ink-2: #FFFFFF !important;
        --line: #FFFFFF !important; --chip-ink: #FFFFFF !important; --seq: ${S(12)} !important; --select: rgba(${rgb(S(12))}, 0.16) !important;
        --fx-vol: #FFFFFF !important;
        color-scheme: dark !important;`;
      // HTML Colors (was Light): today's light look, every colour an HTML colour name; inverted, a dark one
      const HTML_LIGHT = `
        --bg: WhiteSmoke !important; --panel: White !important; --ink: Black !important; --ink-2: DimGray !important; --muted: SlateGray !important;
        --line: Gainsboro !important; --grid: Gainsboro !important; --chip-ink: Black !important; --select: rgba(0, 0, 0, 0.07) !important;
        --wave-free: LightSeaGreen !important; --wave-free-soft: rgba(32, 178, 170, 0.32) !important;
        --loop: rgba(255, 140, 0, 0.22) !important; --loop-edge: DarkOrange !important;
        --seq: RoyalBlue !important; --play: Crimson !important; --on: SeaGreen !important;
        --g-V: MediumVioletRed !important; --g-B: LightSeaGreen !important; --g-D: DarkGoldenrod !important; --g-OT: LightSeaGreen !important; --g-BA: RoyalBlue !important;
        --vu-g: MediumSeaGreen !important; --vu-y: Goldenrod !important; --vu-r: Crimson !important; --vu-off: Gainsboro !important;
        --fx-vol: Black !important; --fx-filter: MediumOrchid !important; --fx-echo: DarkOrange !important;
        --cue-1: RoyalBlue !important; --cue-2: DarkOrange !important; --cue-3: MediumSeaGreen !important; --cue-4: Goldenrod !important;
        --cue-5: Orchid !important; --cue-6: Green !important; --cue-7: SlateBlue !important; --cue-8: DarkTurquoise !important;
        --pie-1: RoyalBlue; --pie-2: DarkOrange; --pie-3: MediumSeaGreen; --pie-4: Goldenrod; --pie-5: Orchid; --pie-6: White;
        --pie-7: Crimson; --pie-8: DimGray; --pie-9: Gold; --pie-10: SlateBlue; --pie-11: HotPink; --pie-12: DarkTurquoise;
        color-scheme: light !important;`;
      const HTML_DARK = `
        --bg: Black !important; --panel: Black !important; --ink: WhiteSmoke !important; --ink-2: Silver !important; --muted: DarkGray !important;
        --line: DimGray !important; --grid: DarkSlateGray !important; --chip-ink: White !important; --select: rgba(255, 255, 255, 0.08) !important;
        --wave-free: MediumTurquoise !important; --wave-free-soft: rgba(72, 209, 204, 0.3) !important;
        --loop: rgba(255, 165, 0, 0.22) !important; --loop-edge: Orange !important;
        --seq: DodgerBlue !important; --play: Tomato !important; --on: MediumSeaGreen !important;
        --g-V: HotPink !important; --g-B: MediumTurquoise !important; --g-D: Goldenrod !important; --g-OT: MediumTurquoise !important; --g-BA: CornflowerBlue !important;
        --vu-off: DarkSlateGray !important; --vu-r: Tomato !important; --fx-vol: White !important;
        color-scheme: dark !important;`;
      const SQUARE = p => `:root[data-palette="${p}"] :is(button, select, input, textarea, section, .deck, .lib, .chart, .fx, .box, .tag, canvas, .pad, .stem, .busy, .seg label, .seg button, .toc a, .ss-chip, .mixer, .sdeck, header) { border-radius: 0 !important; }`;
      // a block: its colour (--er-c), its type's (--er-i), and its controls' (--er-p: Color Fills+; else its own colour).
      // Registered, so they glide: the controls fade with the block in Color Fills
      const PROPS = ["--er-c", "--er-p", "--er-i"].map(n => `@property ${n} { syntax: "<color>"; inherits: true; initial-value: transparent; }`).join("\\n");
      // a block on its own colour: every theme (dealt in Fiber Optics and Gradient; picked with ⌥-click in all of them)
      const BLOCK_RULES = p => `
          :root[data-palette="${p}"] .er-block { background-color: var(--er-c) !important; color: var(--er-i);
            --panel: var(--er-p); --bg: var(--er-p); --ink: var(--er-i); --ink-2: var(--er-i); --muted: var(--er-m);
            --line: var(--er-i); --chip-ink: var(--er-i); --select: var(--er-s);
            --g-V: var(--er-i); --g-B: var(--er-i); --g-D: var(--er-i); --g-OT: var(--er-i); --g-BA: var(--er-i);   /* (text in a block: its type colour, e.g. MASHUP's deck names) */
            transition: --er-c 1.2s ease-in-out, --er-p 1.2s ease-in-out, --er-i 1.2s ease-in-out; }
          :root[data-palette="${p}"] .er-block .lm-x[aria-pressed="true"] { color: var(--er-i) !important; }   /* (an excluded song's mark, red, would vanish on red) */
          :root[data-palette="${p}"] .er-block canvas { background-color: #FFFFFF !important; }
          :root[data-palette="${p}"][data-theme="dark"] .er-block canvas { background-color: #000000 !important; }`;
      const FILL_BLOCKS = p => `
          :root[data-palette="${p}"] { ${FILLS} }
          :root[data-palette="${p}"][data-theme="dark"] { ${FILLS_DARK} }
          ${SQUARE(p)} ${BLOCK_RULES(p)}`;
      const PALETTES = {
        html: PROPS + `:root[data-palette="html"] { ${HTML_LIGHT} } :root[data-palette="html"][data-theme="dark"] { ${HTML_DARK} }` + BLOCK_RULES("html"),
        all: PROPS + BLOCK_RULES("all"),   // (All Colors: the pages' own light / dark look; any colour picked)
        evan: PROPS + `:root[data-palette="evan"] { ${BASE} ${LIGHT} --seq: #2232FB !important;
            --body: "Helvetica Neue", Helvetica, Arial, sans-serif !important; --display: "Helvetica Neue", Helvetica, Arial, sans-serif !important; }
          :root[data-palette="evan"][data-theme="dark"] { ${DARK} }
          ${SQUARE("evan")}` + BLOCK_RULES("evan"),
        fills: PROPS + FILL_BLOCKS("fills"),
        "fills+": PROPS + FILL_BLOCKS("fills+"),
        // Gradient: Fiber Optics+ with every panel a gradient of two of the 12, at an angle (--er-g); the waveforms'
        // sections one colour each, as Fiber Optics+
        grad: PROPS + FILL_BLOCKS("grad") + `:root[data-palette="grad"] .er-block { background-image: var(--er-g) !important; }`
      };
      // the themes that deal every block a colour (and the sections theirs); the others colour only what's picked
      const FILL_THEMES = new Set(["fills", "fills+", "grad"]);
      // an app, not a document: dragging over the library, the decks or any control never highlights text (text fields
      // still select and edit)
      const NO_SELECT = `html, body { -webkit-user-select: none; user-select: none; }
        input, textarea, [contenteditable], [contenteditable] * { -webkit-user-select: text; user-select: text; }\\n`;
      // "evan:dark" → { base: "evan", dark: true }. Old names: "shows" (Fiber Optics' first), and System, Light and Dark,
      // now HTML Colors (Dark: inverted; System: as the Mac is)
      const parse = th => { let [b, v] = String(th || "").split(":"), dark = v === "dark";
        if (b === "shows") b = "fills";
        if (!b) b = "grad";   // (a new copy: Gradient, in its default look, GRAD_LOOK)
        else if (b === "light") b = "html"; else if (b === "dark") { b = "html"; dark = true; }
        if (!PALETTES[b]) b = "html";
        return { base: b, dark }; };
      const canon = th => { const { base, dark } = parse(th); return dark ? `${base}:dark` : base; };
      const read = () => { let th = null; try { th = localStorage.getItem("djay.theme"); } catch (_) {} try { const t = new URLSearchParams(location.search).get("theme"); if (t) th = t; } catch (_) {} return canon(th); };   // (?theme=…: a test)
      window.__djayTheme = () => parse(read());   // (Settings: which theme, inverted or not)
      let lastBase = null;
      const apply = fromLook => {
        const th = read(), { base, dark } = parse(th), pal = PALETTES[base];
        // another theme: its own colours (what was picked in the last one doesn't carry over), its default look's if it
        // has one (yours, or Gradient's own: GRAD_LOOK), else dealt
        const switched = lastBase !== null && base !== lastBase;
        if (switched) { deal = []; deal2 = []; dealG = []; picked = false; fromLook = fromLook || true; }
        lastBase = base;
        // (at start: the colours on screen when the app last closed, if they were this theme's; else the default look's)
        const V = fromLook === "start" ? getLive(base) : null;
        if (V) { deal = (V.blocks || []).slice(); deal2 = (V.blocks2 || []).slice(); dealG = (V.blocksG || []).slice(); picked = !!V.picked; }
        else if (fromLook) { const L = current(); if (L) { deal = (L.blocks || []).slice(); deal2 = (L.blocks2 || []).slice(); dealG = (L.blocksG || []).slice(); picked = true; } }
        let c = null; try { c = localStorage.getItem("djay.highlight"); } catch (_) {}
        const root = document.documentElement;
        root.dataset.palette = base; root.dataset.theme = dark ? "dark" : "light";
        // the highlight: an HTML colour name (any colour, "#rrggbb", in All Colors and Gradient); HTML Colors and All
        // Colors start on DeepPink, the others on their own
        if (!c) c = base === "html" || base === "all" ? "DeepPink" : "theme";
        if (c !== "theme" && c !== "original" && !/^[A-Za-z]+$/.test(c) && !/^#[0-9a-fA-F]{6}$/.test(c)) c = "DeepPink";
        if (/^#/.test(c) && base === "html") c = nameOf(nearestOf(HTML_HEX, c));
        let s = document.getElementById("djay-highlight");
        if (!s) { s = document.createElement("style"); s.id = "djay-highlight"; (document.head || document.documentElement).appendChild(s); }
        s.textContent = NO_SELECT + (pal || "") + (c === "original" || c === "theme" ? "" : `\\n:root, :root[data-theme] { --seq: ${c} !important; }`);
        sections(fromLook && !V ? "look" : false); blocks(); favUI();
      };
      // Invert: light ⇄ dark, in every theme. Returns what it's now ("light" / "dark").
      window.__djayInvert = () => {
        const { base, dark } = parse(read()), next = dark ? base : `${base}:dark`, now = dark ? "light" : "dark";
        try { localStorage.setItem("djay.theme", next); } catch (_) {}
        apply();
        return now;
      };
      const fills = () => FILL_THEMES.has(document.documentElement.dataset.palette);
      window.__djayFills = fills;   // (the pages: their dice leave the songs' own colours alone then, and use the theme's)
      // ---- section colours you set (Settings ▸ Display; localStorage "djay.sectionColors": {Verse: "#rrggbb", …}): a
      // type set there has that colour in every theme and every song (over the theme's deal and a song's own picks);
      // the others as before. The pages ask __djaySecColor(type) and read --sec-1 … --sec-7 as ever
      const SEC_TYPES = ["Verse", "Chorus", "Bridge", "Break", "Instrumental", "Intro", "Outro"];
      const secFixed = () => { try { const t = new URLSearchParams(location.search).get("secfix");   // (?secfix=<json>: a test, nothing saved)
        const o = JSON.parse(t || localStorage.getItem("djay.sectionColors") || "{}"); return o && typeof o === "object" ? o : {}; } catch (_) { return {}; } };
      const okHex = v => typeof v === "string" && /^#[0-9a-fA-F]{6}$/.test(v);
      window.__djaySecColor = T => { const v = secFixed()[T]; return okHex(v) ? v : null; };
      const nearestOf = (list, h) => { const c = rgb(h).split(", ").map(Number);
        return list.reduce((b, x) => { const d = rgb(x).split(", ").map(Number).reduce((a, v, j) => a + (v - c[j]) ** 2, 0); return d < b[1] ? [x, d] : b; }, [list[0], Infinity])[0]; };
      const nearest12 = h => nearestOf(SITE, h);
      window.__djaySite = SITE; window.__djayNearest12 = nearest12;   // (Settings: its section colour swatches)
      window.__djayHtml = HTML_NAMES; window.__djayNearestHtml = h => nameOf(nearestOf(HTML_HEX, h));
      // how often each colour is dealt: brown 6×, violet 3× less often than the others, in the blocks and in the
      // sections. The weights are tuned (a 60 000-deal simulation) for each dealer, as each avoids repeats its own way
      // and that alone would bring a rare colour back in: sections 0.168 and 0.332 of the others, blocks 0.169 and 0.335
      const W_SECTIONS = { "#964B00": 0.0246, "#8218F6": 0.0533 }, W_BLOCKS = { "#964B00": 0.1184, "#8218F6": 0.2492 };
      // a colour from `from`, by weight (`press(c)`: a further factor, e.g. against one already used)
      const draw = (from, press = () => 1, W = W_BLOCKS) => {
        const w = from.map(c => (W[c] ?? 1) * press(c)), tot = w.reduce((a, b) => a + b, 0);
        let r = Math.random() * tot; for (let i = 0; i < from.length; i++) { r -= w[i]; if (r <= 0) return from[i]; }
        return from[from.length - 1];
      };
      const shuffle = a => { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; };
      // ---- the sections' 7 colours (--sec-1 … --sec-7, on the page's root: the pages read them), dealt from the 12
      // less white, black, the playhead's red and slate (the waveform's own grey); kept for the session (every page the
      // same), dealt again by the dice
      const secNow = () => [1, 2, 3, 4, 5, 6, 7].map(i => document.documentElement.style.getPropertyValue(`--sec-${i}`)).join("|");
      function sections(again) {   // (again: dealt anew, the dice; "look": the default user theme's)
        const root = document.documentElement, was = secNow() + [1, 2, 3, 4, 5, 6, 7].map(i => root.style.getPropertyValue(`--sec2-${i}`)).join("|");
        const told = () => {
          if (secNow() + [1, 2, 3, 4, 5, 6, 7].map(i => root.style.getPropertyValue(`--sec2-${i}`)).join("|") !== was) dispatchEvent(new Event("djay-sections"));
          // (and for VIDEO's waveform layers, pages of their own: the colours in use, in shared storage; the app's own
          // page writes them, only when they change)
          if (window.top !== window) return;
          const v = n => [1, 2, 3, 4, 5, 6, 7].map(i => root.style.getPropertyValue(`--${n}-${i}`).trim() || null);
          const live = JSON.stringify({ dealt: fills(), sec: v("sec"), sec2: v("sec2") });
          try { if (localStorage.getItem("djay.liveSections") !== live) localStorage.setItem("djay.liveSections", live); } catch (_) {}
        };   // (the pages draw the waveforms again)
        // (Color Fills: always one of the theme's 12; a colour picked outside them shows as the nearest)
        // (HTML Colors: the nearest HTML colour name)
        const pal = root.dataset.palette, snap = h => fills() ? nearest12(h) : pal === "html" ? nearestOf(HTML_HEX, h) : h;
        const fixedOnes = () => { const f = secFixed(); SEC_TYPES.forEach((T, i) => { if (okHex(f[T])) { root.style.setProperty(`--sec-${i + 1}`, rgb(snap(f[T]))); root.style.removeProperty(`--sec2-${i + 1}`); } }); };
        if (!fills()) { for (let i = 1; i <= 7; i++) { root.style.removeProperty(`--sec-${i}`); root.style.removeProperty(`--sec2-${i}`); } fixedOnes(); told(); return; }
        let deal = null; try { deal = JSON.parse(sessionStorage.getItem("djay.fillSections") || "null"); } catch (_) {}
        // (a new launch: the sections as the app last closed with them, in this theme)
        if (again !== "look" && again !== true && (!Array.isArray(deal) || deal.length !== 7)) { const V = getLive(pal); if (V && Array.isArray(V.sections) && V.sections.length === 7) deal = V.sections.slice(); }
        const L = again === "look" ? current() : null;
        if (L && Array.isArray(L.sections) && L.sections.length === 7) { deal = L.sections.slice(); try { sessionStorage.setItem("djay.fillSections", JSON.stringify(deal)); } catch (_) {} }
        else if (again === true || !Array.isArray(deal) || deal.length !== 7) {
          // (not yellow: it hardly shows on the white waveform; a colour twice only rarely: one already used weighs
          // 30× less, so brown and violet stay rare)
          const from = SITE.filter(c => !["#FFFFFF", "#000000", S(7), SLATE, S(9)].includes(c)), used = new Map();
          deal = [];
          for (let i = 0; i < 7; i++) { const c = draw(from, x => (used.get(x) ? 1 / 30 : 1), W_SECTIONS); used.set(c, (used.get(c) || 0) + 1); deal.push(c); }
          try { sessionStorage.setItem("djay.fillSections", JSON.stringify(deal)); } catch (_) {}
        }
        // (a deal from before, or a saved look's: never white, black, yellow, the playhead's red or slate on a waveform)
        const BAD = ["#FFFFFF", "#000000", S(7), SLATE, S(9)], okFrom = SITE.filter(c => !BAD.includes(c));
        if (deal.some(c => BAD.includes(c))) {
          deal = deal.map(c => BAD.includes(c) ? draw(okFrom.filter(x => !deal.includes(x)).length ? okFrom.filter(x => !deal.includes(x)) : okFrom, () => 1, W_SECTIONS) : c);
          try { sessionStorage.setItem("djay.fillSections", JSON.stringify(deal)); } catch (_) {}
        }
        // brown and violet (the rare ones) never on Verse or Chorus (--sec-1, --sec-2: most of every song): swapped with
        // a rarer section's colour, so a deal (or a saved look's) keeps its colours
        const RARE = ["#964B00", "#8218F6"];
        for (const i of [0, 1]) if (RARE.includes(deal[i])) {
          const j = [2, 3, 4, 5, 6].find(x => !RARE.includes(deal[x]));
          if (j != null) { [deal[i], deal[j]] = [deal[j], deal[i]]; try { sessionStorage.setItem("djay.fillSections", JSON.stringify(deal)); } catch (_) {} }
        }
        deal.forEach((c, i) => root.style.setProperty(`--sec-${i + 1}`, rgb(c)));
        try { sessionStorage.setItem("djay.fillSections", JSON.stringify(deal)); } catch (_) {}
        saveLive();
        // (Gradient: the panels are gradients, the waveforms aren't: each section one colour, no --sec2-N)
        for (let i = 1; i <= 7; i++) root.style.removeProperty(`--sec2-${i}`);
        fixedOnes();
        told();
      }
      // ---- the page's blocks, each on one of the 12 (white type on the dark ones); the page's own background colour
      // is left out. Dealt by the blocks' order on the page, so a block drawn again keeps its colour; the dice deals
      // again. Color Fills+: a second colour for each block's controls (another with the same colour of type).
      const SEL = "header, section, .deck, .mixer, .lib, .sdeck, .stage .box, dialog, .transport, .chart, .deckbar, .tabs, .libpanel";   // (the last five: PHRASE EDITOR's)
      // (deal: each block's colour; deal2: its controls'; dealG: Gradient's [from, to, angle]. In the themes that don't
      // deal, only what was ⌥-clicked is set. picked: from a look or a pick, whose colours stand as they are)
      let deal = [], deal2 = [], dealG = [], picked = false;
      // ---- the colours on screen (blocks, gradients, sections), kept across launches (localStorage "djay.liveLook",
      // for one theme: another theme deals its own): the app opens as it closed. The app's own page writes it
      const LIVE = "djay.liveLook";
      function getLive(base) { try { const o = JSON.parse(localStorage.getItem(LIVE) || "null"); return o && o.base === base ? o : null; } catch (_) { return null; } }
      function saveLive() {
        if (window.top !== window) return;
        const base = document.documentElement.dataset.palette; if (!base) return;
        let sec = null; if (fills()) try { sec = JSON.parse(sessionStorage.getItem("djay.fillSections") || "null"); } catch (_) {}
        const v = JSON.stringify({ base, blocks: deal, blocks2: deal2, blocksG: dealG, picked, sections: sec });
        try { if (localStorage.getItem(LIVE) !== v) localStorage.setItem(LIVE, v); } catch (_) {}
      }
      // white type on a dark colour (the 12 as the site has it; any other by its lightness)
      const lum = h => { const [r, g, b] = rgb(h).split(", ").map(Number); return 0.299 * r + 0.587 * g + 0.114 * b; };
      const whiteInk = c => SITE.includes(c) ? WHITE_INK.has(c) : lum(c) < 140;
      const ANGLES = [0, 45, 90, 135, 180, 225, 270, 315];
      const gradAt = (i, c) => {   // (Gradient: from its colour to another with the same colour of type)
        if (!dealG[i] || dealG[i][0] !== c) {
          const same = pool().filter(x => x !== c && WHITE_INK.has(x) === WHITE_INK.has(c));
          dealG[i] = [c, same.length ? draw(same) : c, ANGLES[Math.floor(Math.random() * ANGLES.length)]];
        }
        return `linear-gradient(${dealG[i][2]}deg, ${dealG[i][0]}, ${dealG[i][1]})`;
      };
      const pool = () => { const dark = document.documentElement.dataset.theme === "dark"; return SITE.filter(c => c !== (dark ? "#000000" : "#FFFFFF")); };
      const colourAt = i => {
        while (deal.length <= i) {   // by weight, never the same as the block before, rarely one used in the last few
          const recent = deal.slice(-5), last = deal[deal.length - 1];
          deal.push(draw(pool().filter(c => c !== last), c => (recent.includes(c) ? 1 / 4 : 1)));
        }
        return deal[i];
      };
      const controlsAt = (i, c) => {
        while (deal2.length <= i) deal2.push(null);
        if (!deal2[i] || (deal2[i] === c && !picked) || (!picked && WHITE_INK.has(deal2[i]) !== WHITE_INK.has(c))) {
          const same = pool().filter(x => x !== c && WHITE_INK.has(x) === WHITE_INK.has(c));
          deal2[i] = same.length ? draw(same) : c;
        }
        return deal2[i];
      };
      let pending = false;
      const ER_VARS = ["--er-c", "--er-p", "--er-i", "--er-m", "--er-s", "--er-g"];
      const unblock = el => {
        if (!el.classList.contains("er-block") && !el.dataset.erPad) return;
        el.classList.remove("er-block"); ER_VARS.forEach(v => el.style.removeProperty(v));
        if (el.dataset.erPad) { for (const p of ["left", "right", "top", "bottom"]) el.style.removeProperty(`padding-${p}`); delete el.dataset.erPad; }
      };
      function blocks() {
        const pal = document.documentElement.dataset.palette, dealt = fills(), plus = pal === "fills+" || pal === "grad";
        let i = 0;
        document.querySelectorAll(SEL).forEach(el => {
          if (el.querySelector(SEL)) return;   // (the innermost blocks: each deck, the mixer, each panel on its own)
          const k = i++; el.dataset.erK = k;   // (every block can be ⌥-clicked)
          // the themes that don't deal: only a block that was picked; the rest as the theme has them
          if (!dealt && !deal[k]) { unblock(el); return; }
          const c = dealt ? colourAt(k) : deal[k], p = plus ? controlsAt(k, c) : (!dealt && deal2[k]) || c, w = whiteInk(c);
          if (pal === "grad") el.style.setProperty("--er-g", gradAt(k, c)); else el.style.removeProperty("--er-g");
          if (el.style.getPropertyValue("--er-c") !== c || el.style.getPropertyValue("--er-p") !== p) {
            el.style.setProperty("--er-c", c); el.style.setProperty("--er-p", p); el.style.setProperty("--er-i", w ? "#FFFFFF" : "#000000");
            el.style.setProperty("--er-m", w ? "rgba(255,255,255,0.72)" : "rgba(0,0,0,0.62)");
            el.style.setProperty("--er-s", w ? "rgba(255,255,255,0.18)" : "rgba(0,0,0,0.10)");
          }
          el.classList.add("er-block");
          // on its colour, nothing touches its edges: at least 10 px either side (a block drawn on the page's own
          // background had none)
          if (!el.dataset.erPad) {
            const cs = getComputedStyle(el);
            if (parseFloat(cs.paddingLeft) < 10) el.style.setProperty("padding-left", "10px");
            if (parseFloat(cs.paddingRight) < 10) el.style.setProperty("padding-right", "10px");
            // and its contents in the middle: a bar spaced only below (above its rule, e.g. "2px 0 8px") gets the same above
            const pt = parseFloat(cs.paddingTop), pb = parseFloat(cs.paddingBottom), v = Math.max(pt, pb);
            if (pt !== pb && v <= 12) { el.style.setProperty("padding-top", `${v}px`); el.style.setProperty("padding-bottom", `${v}px`); }
            // and some of its colour above and below what it holds (TWO DECK's waveforms filled theirs to the edge)
            if (Math.max(pt, pb) < 8) { el.style.setProperty("padding-top", "8px"); el.style.setProperty("padding-bottom", "8px"); }
            el.dataset.erPad = "1";
          }
        });
        // TWO / FOUR DECK: each waveform lane's deck number, and the mixer channel's, on its deck's colour (Gradient:
        // its deck's gradient)
        document.querySelectorAll(".wv[id^='wv'] > .wn, .ch[id^='ch'] .cn").forEach(wn => {
          const id = (wn.closest(".wv, .ch") || {}).id || "", d = document.getElementById(`deck${id.slice(2)}`), c = d && d.style.getPropertyValue("--er-c");
          if (!c) { wn.style.removeProperty("background"); wn.style.removeProperty("color"); return; }
          wn.style.setProperty("background", (pal === "grad" && d.style.getPropertyValue("--er-g")) || c, "important"); wn.style.setProperty("color", d.style.getPropertyValue("--er-i"), "important");
        });
        saveLive();
      }
      { const st = document.createElement("style"); st.textContent = `.er-pick { background: #fff; color: #000; border: 2px solid #000; padding: 8px 10px; font: 12px -apple-system, sans-serif; box-shadow: 0 4px 16px rgba(0,0,0,.3); }
        .er-pick .er-pk-row { display: flex; align-items: center; gap: 4px; margin: 0 0 6px; } .er-pick .er-pk-row span { width: 54px; }
        .er-pick button { width: 20px; height: 20px; padding: 0; border: 1px solid #000; border-radius: 3px; cursor: pointer; }
        .er-pick button[aria-pressed="true"] { outline: 2px solid #000; outline-offset: 1px; } .er-pick p { margin: 2px 0 0; color: #555; }
        .er-pick .er-sw { display: flex; flex-wrap: wrap; gap: 4px; } .er-pick .er-pk-row.many { align-items: flex-start; }
        .er-pick .er-pk-row.many button { width: 14px; height: 14px; border-radius: 2px; }
        .er-pick input[type=color] { width: 44px; height: 24px; padding: 0; border: 1px solid #000; }
        .er-pick button.er-auto { width: auto; height: auto; padding: 2px 6px; font: 11px -apple-system, sans-serif; background: #f2f2f2; color: #000; }`;
        (document.head || document.documentElement).appendChild(st); }
      const later = () => { if (pending) return; pending = true; requestAnimationFrame(() => { pending = false; blocks(); }); };
      const watch = () => new MutationObserver(ms => { if (ms.some(m => m.addedNodes.length)) later(); }).observe(document.documentElement, { childList: true, subtree: true });
      if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => { blocks(); watch(); }); else { blocks(); watch(); }
      window.__djayDealBlocks = () => { deal = []; deal2 = []; picked = false; blocks(); };
      // ⌥-click a panel, in every theme: pick its colour (and its buttons'; not in Fiber Optics, where they're its own)
      // from what the theme allows: Fiber Optics and Evan Roth the 12, HTML Colors the HTML colour names, All Colors any
      // colour, Gradient two colours and an angle. It shows at once; the heart saves it as a look (the default)
      let pickEl = null;
      const closePick = () => { if (pickEl) { pickEl.remove(); pickEl = null; } };
      const HTML_BY_HUE = HTML_HEX.slice().sort((a, b) => {
        const hsl = h => { const [r, g, b] = rgb(h).split(", ").map(v => v / 255), mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn, l = (mx + mn) / 2;
          if (d < 0.08) return [-1, l]; const hu = mx === r ? ((g - b) / d + 6) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4; return [Math.floor(hu * 2), l]; };
        const A = hsl(a), B = hsl(b); return A[0] - B[0] || B[1] - A[1]; });
      const sw = (which, c, cur, label) => `<button type="button" class="${which === "x" ? "" : "sw"}" data-w="${which}" data-c="${c}" title="${nameOf(c)}" aria-label="${label} ${nameOf(c)}" aria-pressed="${cur === c}" style="background:${c}"></button>`;
      document.addEventListener("click", e => {
        if (pickEl && !pickEl.contains(e.target)) closePick();
        if (!e.altKey) return;
        const blk = e.target.closest && e.target.closest("[data-er-k]"); if (!blk) return;
        e.preventDefault(); e.stopPropagation(); closePick();
        const k = +blk.dataset.erK, pal = document.documentElement.dataset.palette, dealt = fills();
        const curB = dealt ? colourAt(k) : deal[k] || null, curP = deal2[k] || null, buttons = pal !== "fills";
        const rowOf = (label, which, cur) => {
          if (pal === "all" || pal === "grad") return `<div class="er-pk-row"><span>${label}</span><input type="color" data-w="${which}" value="${cur || "#ffffff"}" aria-label="${label} colour"></div>`;
          const list = pal === "html" ? HTML_BY_HUE : SITE;
          return `<div class="er-pk-row${pal === "html" ? " many" : ""}"><span>${label}</span><div class="er-sw">${list.map(c => sw(which, c, cur, label)).join("")}</div></div>`;
        };
        const g = dealG[k] || [curB || "#2531F5", "#FFFFFF", 90];
        pickEl = document.createElement("div"); pickEl.className = "er-pick"; pickEl.setAttribute("role", "dialog"); pickEl.setAttribute("aria-label", "Panel colours");
        pickEl.innerHTML = (pal === "grad"
            ? `<div class="er-pk-row"><span>Panel</span><input type="color" data-w="g0" value="${g[0]}" aria-label="Gradient from"> to <input type="color" data-w="g1" value="${g[1]}" aria-label="Gradient to">
               <input type="range" data-w="ga" min="0" max="360" step="15" value="${g[2]}" aria-label="Gradient angle" style="width:90px"></div>`
            : rowOf("Panel", "b", curB))
          + (buttons ? rowOf("Buttons", "p", curP || curB) : "")
          + `<p>${dealt ? "" : `<button type="button" class="er-auto" data-w="auto">As the theme has it</button> · `}The heart saves it as your look.</p>`;
        const W = pal === "html" ? 470 : 330;
        pickEl.style.cssText = `position:fixed;z-index:2147483647;left:${Math.max(8, Math.min(e.clientX, innerWidth - W - 8))}px;top:${Math.max(8, Math.min(e.clientY, innerHeight - (pal === "html" ? 330 : 120)))}px;max-width:${W}px`;
        const set = (which, v) => {
          if (dealt) colourAt(k);
          while (deal2.length <= k) deal2.push(null);
          if (which === "auto") { deal[k] = null; deal2[k] = null; dealG[k] = null; }
          else if (which === "b") deal[k] = v;
          else if (which === "p") deal2[k] = v;
          else { const G = dealG[k] = (dealG[k] || g).slice(); G[{ g0: 0, g1: 1, ga: 2 }[which]] = which === "ga" ? +v : v; deal[k] = G[0]; }
          if (pal === "fills+" && !deal2[k]) controlsAt(k, deal[k]);
          picked = true; blocks(); favUI();
        };
        pickEl.addEventListener("click", ev => {
          const b = ev.target.closest("button[data-w]"); if (!b) return;
          ev.stopPropagation(); set(b.dataset.w, b.dataset.c);
          if (b.dataset.w === "auto") { closePick(); return; }
          pickEl.querySelectorAll(`button[data-w="${b.dataset.w}"]`).forEach(x => x.setAttribute("aria-pressed", String(x === b)));
        });
        pickEl.addEventListener("input", ev => { const t = ev.target; if (t.dataset && t.dataset.w) set(t.dataset.w, t.value); });
        document.body.appendChild(pickEl);
      }, true);
      addEventListener("keydown", e => { if (e.key === "Escape") closePick(); });
      // (testing, ?pickdemo=1: ⌥-clicks deck 2, picks pink for it and black for its buttons (Gradient: pink to blue),
      // leaves the picker open)
      try { if (new URLSearchParams(location.search).get("pickdemo") === "1") setTimeout(() => {
        const d = document.getElementById("deck1"); if (!d) return; const r = d.getBoundingClientRect();
        d.dispatchEvent(new MouseEvent("click", { bubbles: true, altKey: true, clientX: r.left + 40, clientY: r.top + 40 }));
        if (!pickEl) return;   // (each theme's picker: swatches, or colour inputs)
        const b = pickEl.querySelector('button[data-w="b"][data-c="#ED72B1"], button[data-w="b"][data-c="#FF69B4"]') || pickEl.querySelector('button[data-w="b"]'); if (b) b.click();
        const pb = pickEl.querySelector('button[data-w="p"][data-c="#000000"]'); if (pb) pb.click();
        const put = (w, v) => { const i = pickEl.querySelector(`input[data-w="${w}"]`); if (i) { i.value = v; i.dispatchEvent(new Event("input", { bubbles: true })); } };
        put("b", "#ff69b4"); put("p", "#222222"); put("g0", "#ff69b4"); put("g1", "#2531f5"); put("ga", "135");
      }, 2500); } catch (_) {}
      // a button the same colour as the block it's on (a green play button on a green deck) gets an outline in the
      // block's type colour, so its edges show; checked a few times a second (buttons change colour as they're used)
      const sameColour = (a, b) => a.split(" ").join("") === b.split(" ").join("");
      setInterval(() => {
        if (!document.querySelector(".er-block")) { document.querySelectorAll("[data-er-ol]").forEach(b => { b.style.removeProperty("outline"); b.style.removeProperty("outline-offset"); delete b.dataset.erOl; }); return; }
        document.querySelectorAll(".er-block").forEach(blk => {
          const bg = getComputedStyle(blk).backgroundColor, ink = blk.style.getPropertyValue("--er-i") || "#000000";
          blk.querySelectorAll("button").forEach(b => {
            if (b.closest(".sw, .er-pick, .wsw")) return;   // (colour swatches show their own colour)
            const on = sameColour(getComputedStyle(b).backgroundColor, bg) && !sameColour(getComputedStyle(b).borderTopColor, ink);
            if (on && !b.dataset.erOl) { b.style.setProperty("outline", `2px solid ${ink}`); b.style.setProperty("outline-offset", "-2px"); b.dataset.erOl = "1"; }
            else if (!on && b.dataset.erOl) { b.style.removeProperty("outline"); b.style.removeProperty("outline-offset"); delete b.dataset.erOl; }
          });
        });
      }, 300);
      // the dice (Randomize section colours): in Color Fills, the blocks' colours and the sections' dealt again
      document.addEventListener("click", e => { if (e.target.closest && e.target.closest("#dice") && fills()) { window.__djayDealBlocks(); sections(true); favUI(); } }, true);
      // ---- user themes: a look saved with the heart (the newest saved, or one picked in Settings, is the default)
      const LOOKS = "djay.userThemes", DEFAULT = "djay.userTheme", N = 24;   // (the first N blocks' colours are kept)
      // (looks named by the themes' old names show the new ones: Color Fills is Fiber Optics, Light is HTML Colors)
      const renamed = n => String(n || "").replace(/^Color Fills/, "Fiber Optics").replace(/^(Light|System|Dark)(?= |$)/, m => m === "Dark" ? "HTML Colors · inverted" : "HTML Colors");
      const getLooks = () => { try { const a = JSON.parse(localStorage.getItem(LOOKS) || "[]"); return Array.isArray(a) ? a.map(L => ({ ...L, name: renamed(L.name) })) : []; } catch (_) { return []; } };
      const setLooks = a => { try { localStorage.setItem(LOOKS, JSON.stringify(a)); } catch (_) {} };
      const defaultId = () => { try { return localStorage.getItem(DEFAULT) || ""; } catch (_) { return ""; } };
      const hl = () => { try { return localStorage.getItem("djay.highlight") || ""; } catch (_) { return ""; } };
      // the default, if it's the theme in use (its dealt colours apply then)
      // Gradient's default look (inverted or not), when your own default isn't a Gradient one: the colours it starts with
      // (the dice deals new ones)
      const GRAD_LOOK = {"theme":"grad","highlight":"theme","sections":["#2531F5","#75FBFE","#EF8732","#ED72B1","#75FB4C","#75FBFE","#75FBFE"],"sections2":null,"blocks":["#75FBFE","#ED72B1","#EF8732","#ffd877","#001e57","#737F8F","#E93423","#75FBFE","#75FB4C","#2531F5","#ED72B1","#EF8732","#8218F6","#737F8F","#000000","#2531F5","#E93423","#000000","#EF8732","#FFFF55","#000000","#8218F6","#75FB4C","#737F8F"],"blocks2":["#E93423","#75FBFE","#ED72B1","#fffb00","#000000","#2531F5","#75FB4C","#FFFF55","#ED72B1","#737F8F","#E93423","#75FB4C","#2531F5","#2531F5","#737F8F","#737F8F","#ED72B1","#737F8F","#FFFF55","#ED72B1","#2531F5","#737F8F","#EF8732","#000000"],"blocksG":[["#75FBFE","#E93423",90],["#ED72B1","#75FBFE",135],["#EF8732","#ED72B1",0],["#ffd877","#450e59",15],["#001e57","#7a7a7a",90],["#737F8F","#000000",45],["#E93423","#FFFF55",0],["#75FBFE","#75FB4C",180],["#75FB4C","#FFFF55",225],["#2531F5","#737F8F",225],["#ED72B1","#75FB4C",90],["#EF8732","#FFFF55",90],["#8218F6","#2531F5",0],["#737F8F","#2531F5",180],["#000000","#2531F5",45],["#2531F5","#737F8F",0],["#E93423","#EF8732",135],["#000000","#2531F5",225],["#EF8732","#FFFF55",135],["#FFFF55","#ED72B1",90],["#000000","#737F8F",180],["#8218F6","#737F8F",0],["#75FB4C","#E93423",270],["#737F8F","#8218F6",315]],"name":"Gradient","id":"gradient-default"};
      function current() { const L = getLooks().find(x => x.id === defaultId()); return L && canon(L.theme) === read() ? L : parse(read()).base === "grad" ? GRAD_LOOK : null; }
      const NAMES = { html: "HTML Colors", all: "All Colors", evan: "Evan Roth", fills: "Fiber Optics", "fills+": "Fiber Optics+", grad: "Gradient" };
      // what's on screen now, as a look
      function now() {
        const th = read(), { base, dark } = parse(th), f = FILL_THEMES.has(base), plus = base === "fills+" || base === "grad";
        let sec = null; try { sec = JSON.parse(sessionStorage.getItem("djay.fillSections") || "null"); } catch (_) {}
        let sec2 = null; try { sec2 = JSON.parse(sessionStorage.getItem("djay.fillSections2") || "null"); } catch (_) {}
        if (f) for (let i = 0; i < N; i++) { const c = colourAt(i); if (plus) controlsAt(i, c); if (base === "grad") gradAt(i, c); }
        // (the themes that don't deal: what was picked, if anything)
        const any = deal.slice(0, N).some(Boolean), pad = a => Array.from({ length: N }, (_, i) => a[i] ?? null);
        return { theme: th, highlight: hl(), sections: f ? sec : null, sections2: base === "grad" ? sec2 : null,
                 blocks: f ? deal.slice(0, N) : any ? pad(deal) : null, blocks2: plus ? deal2.slice(0, N) : any ? pad(deal2) : null,
                 blocksG: base === "grad" ? pad(dealG) : null,
                 name: `${NAMES[base] || base}${dark ? " · inverted" : ""}` };
      }
      const same = (a, b) => JSON.stringify([canon(a.theme), a.highlight, a.sections, a.blocks, a.blocks2, a.blocksG || null]) === JSON.stringify([canon(b.theme), b.highlight, b.sections, b.blocks, b.blocks2, b.blocksG || null]);
      function saveLook() {
        const L = now(), a = getLooks(), d = new Date();
        const look = { ...L, id: d.getTime().toString(36), name: `${L.name} · ${d.toLocaleDateString(undefined, { day: "numeric", month: "short" })} ${d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}`, at: d.getTime() };
        a.push(look); setLooks(a);
        try { localStorage.setItem(DEFAULT, look.id); } catch (_) {}
        favUI(); return look;
      }
      function useLook(id) {
        const L = getLooks().find(x => x.id === id); if (!L) return;
        try {
          localStorage.setItem(DEFAULT, id);
          localStorage.setItem("djay.theme", canon(L.theme));
          if (L.highlight) localStorage.setItem("djay.highlight", L.highlight); else localStorage.removeItem("djay.highlight");
        } catch (_) {}
        apply(true);
      }
      function removeLook(id) {
        setLooks(getLooks().filter(x => x.id !== id));
        if (defaultId() === id) try { localStorage.removeItem(DEFAULT); } catch (_) {}
        favUI();
      }
      function renameLook(id, name) { const a = getLooks(), L = a.find(x => x.id === id); if (L && name.trim()) { L.name = name.trim().slice(0, 80); setLooks(a); } }
      // once (asked 2026-10-31): the default look's deck 1 (its second block) red with teal controls, deck 2 (its
      // fourth) blue with orange controls; only while deck 1 is as it was or as the earlier asks left it
      try {
        if (!localStorage.getItem("djay.once.deckColours3")) {
          const a = getLooks(), L = a.find(x => x.id === defaultId());
          if (L && L.blocks && L.blocks2 && ["#75FB4C", "#75FBFE"].includes(L.blocks[1])) {
            L.blocks[1] = "#E93423"; L.blocks2[1] = "#75FBFE"; L.blocks[3] = "#2531F5"; L.blocks2[3] = "#EF8732"; setLooks(a);
          }
          localStorage.setItem("djay.once.deckColours3", "1");
        }
      } catch (_) {}
      window.__djayLooks = { list: getLooks, defaultId, save: saveLook, use: useLook, remove: removeLook, rename: renameLook, now };
      // the heart: right after Invert; filled while what's on screen is the default user theme
      const HEART = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M12 20.5s-7.5-4.6-9.3-9.2C1.5 8.2 3.4 4.5 7 4.5c2.1 0 3.6 1.2 5 3 1.4-1.8 2.9-3 5-3 3.6 0 5.5 3.7 4.3 6.8-1.8 4.6-9.3 9.2-9.3 9.2z" fill="var(--fav-fill, none)" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>';
      function favUI() {
        const b = document.getElementById("fav"); if (!b) return;
        const L = getLooks().find(x => x.id === defaultId()), on = !!L && same(L, now());
        b.setAttribute("aria-pressed", String(on));
        b.style.setProperty("--fav-fill", on ? "currentColor" : "none");
        b.title = on ? `Saved: this look is your default (${L.name}). Settings ▸ User themes lists your saved looks` : "Save this look (theme, colours, inverted or not) as a user theme, and as the default the app opens with";
      }
      function toast(t) {
        let el = document.getElementById("djay-fav-toast");
        if (!el) { el = document.createElement("div"); el.id = "djay-fav-toast"; el.setAttribute("role", "status");
          el.style.cssText = "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:99;padding:8px 14px;font:500 13px var(--body, system-ui);background:var(--ink);color:var(--bg);border-radius:6px;pointer-events:none;transition:opacity .3s";
          document.body.appendChild(el); }
        el.textContent = t; el.style.opacity = "1"; clearTimeout(el._t); el._t = setTimeout(() => { el.style.opacity = "0"; }, 2600);
      }
      function addFav() {
        const inv = document.getElementById("invert"); if (!inv || document.getElementById("fav")) return;
        const b = document.createElement("button");
        b.type = "button"; b.className = inv.className; b.id = "fav"; b.innerHTML = HEART; b.setAttribute("aria-label", "Save this look as a user theme");
        b.onclick = () => {
          const L = getLooks().find(x => x.id === defaultId());
          if (L && same(L, now())) { toast(`Already saved, and your default: ${L.name}`); return; }
          const s = saveLook(); toast(`Saved as a user theme, and the default: ${s.name}`);
        };
        inv.after(b); favUI();
      }
      if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", addFav); else addFav();
      apply("start");
      // ?selftest=themeclose (testing, any mode): a theme picked in Settings stays once Settings closes; put back after
      if (new URLSearchParams(location.search).get("selftest") === "themeclose" && window.top === window) {
        const log = m => { try { window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `selftest themeclose ${location.pathname}: ${m}` }); } catch (_) {} };
        const t = JSON.parse(sessionStorage.getItem("djay.themeTest") || "null");
        if (!t) setTimeout(() => {
          const was = localStorage.getItem("djay.theme") || "", P = new URLSearchParams(location.search).get("pick"), pick = P != null ? P : was.startsWith("evan") ? "dark" : "evan";
          sessionStorage.setItem("djay.themeTest", JSON.stringify({ was, pick }));
          const g = document.querySelector("button.gear, a[href^='/settings']"); if (!g) { log("no gear"); return; }
          g.click();
          setTimeout(() => {
            const f = document.querySelector("iframe[title=Settings]"); if (!f) { log("no Settings overlay"); return; }
            const w = f.contentWindow, r = w.document.querySelector(`input[name=theme][value="${pick}"]`);
            r.checked = true; r.dispatchEvent(new w.Event("change"));
            log(`was "${was}", picked "${pick}": stored "${localStorage.getItem("djay.theme")}", page ${document.documentElement.dataset.palette || "-"}/${document.documentElement.dataset.theme || "-"}; closing`);
            w.document.getElementById("back").click();
            setTimeout(() => {   // (a page that doesn't rebuild: checked here)
              if (!sessionStorage.getItem("djay.themeTest")) return;
              sessionStorage.removeItem("djay.themeTest");
              log(`closed: stored "${localStorage.getItem("djay.theme")}", page ${document.documentElement.dataset.palette || "-"}/${document.documentElement.dataset.theme || "-"}`);
              if (was) localStorage.setItem("djay.theme", was); else localStorage.removeItem("djay.theme");
            }, 4000);
          }, 2500);
        }, 5000);
        else setTimeout(() => {   // (rebuilt by the change)
          sessionStorage.removeItem("djay.themeTest");
          log(`rebuilt: stored "${localStorage.getItem("djay.theme")}", page ${document.documentElement.dataset.palette || "-"}/${document.documentElement.dataset.theme || "-"}`);
          if (t.was) localStorage.setItem("djay.theme", t.was); else localStorage.removeItem("djay.theme");
        }, 4000);
      }
      // a script error or unhandled rejection on any page, to the app's log (its message, file and line; tools/selftests.py
      // fails a run on these)
      addEventListener("error", e => { try { window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `page error ${location.pathname}: ${e.message} (${String(e.filename || "").split("/").pop()}:${e.lineno})` }); } catch (_) {} });
      addEventListener("unhandledrejection", e => { try { window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `page error ${location.pathname}: unhandled ${String((e.reason && e.reason.stack) || e.reason).slice(0, 400)}` }); } catch (_) {} });
      // every write of the theme to the app's log, with where it came from (the theme coming back after Settings closes:
      // which page, which code, wrote it)
      try {
        const set0 = Storage.prototype.setItem, rm0 = Storage.prototype.removeItem;
        const note = (op, k, v) => { if (k !== "djay.theme") return;
          const st = (new Error().stack || "").split(String.fromCharCode(10)).slice(2, 6).map(l => l.trim().split(location.origin).join("")).join(" ← ");
          try { window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `theme ${op} "${v ?? ""}" on ${location.pathname}${window.top === window ? "" : " (in a frame)"} · ${st}` }); } catch (_) {} };
        Storage.prototype.setItem = function (k, v) { if (this === localStorage) note("set", k, v); return set0.call(this, k, v); };
        Storage.prototype.removeItem = function (k) { if (this === localStorage) note("removed", k, null); return rm0.call(this, k); };
      } catch (_) {}
      // ?settheme=<theme> (testing): put a theme back after a test
      { const st = new URLSearchParams(location.search).get("settheme"); if (st != null && window.top === window) { try { if (st) localStorage.setItem("djay.theme", st); else localStorage.removeItem("djay.theme"); window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `settheme: "${localStorage.getItem("djay.theme")}"` }); } catch (_) {} } }
      // ?selftest=themeback (testing): Settings as a page (not the overlay), a theme picked, Back: the page it returns
      // to (from the back / forward cache) shows that theme; put back after
      if (new URLSearchParams(location.search).get("selftest") === "themeback" && window.top === window) {
        const log = m => { try { window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `selftest themeback ${location.pathname}: ${m}` }); } catch (_) {} };
        const t = JSON.parse(sessionStorage.getItem("djay.themeBack") || "null");
        if (location.pathname.startsWith("/settings")) setTimeout(() => {
          const r = document.querySelector(`input[name=theme][value="${t.pick}"]`); r.checked = true; r.dispatchEvent(new Event("change"));
          log(`picked "${t.pick}": stored "${localStorage.getItem("djay.theme")}"; Back`); document.getElementById("back").click();
        }, 2500);
        else if (t) setTimeout(() => {   // (back by a fresh load, not the cache)
          if (!sessionStorage.getItem("djay.themeBack")) return;
          sessionStorage.removeItem("djay.themeBack");
          log(`back (loaded again): stored "${localStorage.getItem("djay.theme")}", page ${document.documentElement.dataset.palette || "-"}/${document.documentElement.dataset.theme || "-"}`);
          if (t.was) localStorage.setItem("djay.theme", t.was); else localStorage.removeItem("djay.theme");
        }, 2500);
        else setTimeout(() => {
          const was = localStorage.getItem("djay.theme") || "", pick = was.startsWith("evan") ? "dark" : "evan";
          sessionStorage.setItem("djay.themeBack", JSON.stringify({ was, pick }));
          log(`was "${was}"; to Settings`); location.href = "/settings?selftest=themeback";
        }, 4000);
        addEventListener("pageshow", e => {
          const u = JSON.parse(sessionStorage.getItem("djay.themeBack") || "null"); if (!u || location.pathname.startsWith("/settings") || !e.persisted) return;
          setTimeout(() => {
            sessionStorage.removeItem("djay.themeBack");
            log(`back (from the cache): stored "${localStorage.getItem("djay.theme")}", page ${document.documentElement.dataset.palette || "-"}/${document.documentElement.dataset.theme || "-"}`);
            if (u.was) localStorage.setItem("djay.theme", u.was); else localStorage.removeItem("djay.theme");
          }, 1500);
        });
      }
      // ?selftest=looks (testing): save the look, deal new colours (not it any more), use the saved one (it again, its
      // colours back), delete it; everything it touched in storage put back as it was; the results to the app's log
      if (new URLSearchParams(location.search).get("selftest") === "looks") setTimeout(() => {
        const keys = ["djay.theme", "djay.highlight", LOOKS, DEFAULT], kept = keys.map(k => localStorage.getItem(k)), sec = sessionStorage.getItem("djay.fillSections");
        const log = m => { try { window.webkit.messageHandlers.engine.postMessage({ cmd: "log", msg: `selftest looks: ${m}` }); } catch (_) {} };
        const pressed = () => document.getElementById("fav") && document.getElementById("fav").getAttribute("aria-pressed");
        try {
          const n0 = getLooks().length, L = saveLook(), first = deal.slice(0, 6).join(",");
          log(`saved "${L.name}": ${getLooks().length - n0} more, default ${defaultId() === L.id}, heart ${pressed()}, blocks ${first}`);
          window.__djayDealBlocks(); sections(true); favUI();
          log(`dealt again: heart ${pressed()}, blocks ${deal.slice(0, 6).join(",")}`);
          useLook(L.id);
          log(`used it: heart ${pressed()}, blocks back ${deal.slice(0, 6).join(",") === first}, sections back ${JSON.stringify(L.sections) === sessionStorage.getItem("djay.fillSections")}`);
          removeLook(L.id);
          log(`deleted: ${getLooks().length === n0}, default cleared ${defaultId() !== L.id}, heart ${pressed()}`);
        } catch (e) { log(`failed: ${e.message}`); }
        keys.forEach((k, i) => { if (kept[i] == null) localStorage.removeItem(k); else localStorage.setItem(k, kept[i]); });
        if (sec == null) sessionStorage.removeItem("djay.fillSections"); else sessionStorage.setItem("djay.fillSections", sec);
        log("storage put back");
      }, 3000);
      window.__applyHighlight = () => apply(false);
      addEventListener("storage", e => { if (e.key === "djay.sectionColors") sections(); });
      addEventListener("storage", e => { if (e.key === "djay.highlight" || e.key === "djay.theme" || e.key === DEFAULT) apply(e.key === DEFAULT || e.key === "djay.theme"); if (e.key === LOOKS) favUI(); });
      // back to this page from the back / forward cache (Back from Settings as a whole page, say): it was frozen as it
      // was, and missed the theme picked meanwhile: the stored one now
      addEventListener("pageshow", e => { if (e.persisted) apply(true); });
    })();
    """
}

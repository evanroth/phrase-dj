// A controller's lights, by action: TWO / FOUR DECK, AUTO-MODE and MASHUP say the state of each thing they show
// (deck 1's SYNC on, pad 3's colour, effect 2 armed …) as [action, deck, v, value], value as djay's for the Rane (127
// lit, 1 dim, 0 off, a pad colour: djay's palette, +64 dimmed). The app lights each control by what it's bound to
// (MappingEngine.lights: a pad rebound to SYNC lights with SYNC); the S3 shows them its own way (KontrolS3.showLights).
window.CtlLights = {
  // a list of states: on(action, deck, lit, off = 1, v = 1) a button's (127 lit, else `off`); set(action, deck, v, value)
  list() {
    const L = [];
    return { L, on: (a, k, lit, off = 1, v = 1) => { L.push([a, k, v, lit ? 127 : off]); }, set: (a, k, v, value) => { L.push([a, k, v, value]); } };
  },
  sent: "", at: 0,
  // to the app (dd.lights) when they change, and once a second anyway (a controller just connected); force: now
  post(L, post, force) {
    const s = JSON.stringify(L), t = performance.now();
    if (s === this.sent && !force && t - this.at < 1000) return;
    this.sent = s; this.at = t;
    post({ cmd: "dd.lights", s: L });
  },
};

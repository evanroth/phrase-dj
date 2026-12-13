// Syntax-checks every page's inline scripts (node --check only sees .js files), then each page's classic scripts
// together, in the order the page loads them: a name declared with let / const / class in two of them (e.g. a page and
// /autodj-shared.js) is a SyntaxError in the browser that stops the second script. Needs nothing but node.
//   node tools/check_pages.js
const fs = require("fs"), path = require("path"), vm = require("vm"), os = require("os"), { execFileSync } = require("child_process");
const ROOT = path.join(__dirname, "..");
const pages = execFileSync("git", ["ls-files", "*.html"], { cwd: ROOT, encoding: "utf8" }).split("\n").filter(Boolean);
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "pages-"));
let bad = 0;
const fail = (what, e) => { bad++; console.log(`FAIL ${what}: ${String(e.message || e).split("\n").slice(0, 4).join(" | ")}`); };

for (const page of pages) {
  const html = fs.readFileSync(path.join(ROOT, page), "utf8");
  const classic = [];   // [name, source] in load order
  for (const m of html.matchAll(/<script([^>]*)>([\s\S]*?)<\/script>/g)) {
    const attrs = m[1], type = (attrs.match(/type="([^"]+)"/) || [])[1], src = (attrs.match(/src="\/([^"]+)"/) || [])[1];
    const line = html.slice(0, m.index).split("\n").length;
    if (src) {   // the server's shared files: /song-drop.js is song_drop.js (phrasedj_server.py FILES)
      const file = path.join(ROOT, src.replace(/-/g, "_"));
      if (fs.existsSync(file)) classic.push([src, fs.readFileSync(file, "utf8")]);
      else if (!/^vendor\//.test(src)) fail(`${page}: <script src="/${src}">`, "no such file");
      continue;
    }
    if (type && type !== "module" && type !== "text/javascript") continue;   // (json data, import maps)
    const f = path.join(tmp, `${path.basename(page)}.${line}.${type === "module" ? "mjs" : "js"}`);
    fs.writeFileSync(f, m[2]);
    try { execFileSync(process.execPath, ["--check", f], { stdio: "pipe" }); }
    catch (e) { fail(`${page}:${line}`, e.stderr.toString().split("\n").filter(Boolean).slice(1).join(" | ")); continue; }
    if (type !== "module") classic.push([`${page}:${line}`, m[2]]);
  }
  // one script per file is how the browser runs them; joined, a top-level let / const / class clash shows up
  if (classic.length > 1) {
    try { new vm.Script(classic.map(([, s]) => s).join("\n;\n"), { filename: page }); }
    catch (e) { fail(`${page} (${classic.map(([n]) => n).join(" + ")})`, e); }
  }
}
fs.rmSync(tmp, { recursive: true, force: true });
console.log(bad ? `${bad} problem(s)` : `all ${pages.length} pages parse, alone and together`);
process.exit(bad ? 1 : 0);

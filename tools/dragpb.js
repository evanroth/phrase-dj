// Prints the macOS drag pasteboard (what the last drag carried) as JSON. Read-only.
// djay drags playlists with private types only (com.algoriddim.medialibrary.MediaGroup = "user:<playlist id>"),
// which browsers ignore, so phrasedj_server.py reads them here instead.
ObjC.import("AppKit");
const pb = $.NSPasteboard.pasteboardWithName($.NSPasteboardNameDrag), out = { changeCount: pb.changeCount, items: [] };
const items = pb.pasteboardItems;
for (let i = 0; i < Math.min(items.count, 50); i++) {
  const it = items.objectAtIndex(i), types = it.types, row = {};
  for (let k = 0; k < types.count; k++) {
    const t = types.objectAtIndex(k).js;
    if (!/^com\.algoriddim\.|^public\.(file-url|utf8-plain-text)$/.test(t)) continue;
    const s = it.stringForType(t);
    row[t] = s && s.js ? s.js.slice(0, 2000) : null;
  }
  out.items.push(row);
}
JSON.stringify(out);

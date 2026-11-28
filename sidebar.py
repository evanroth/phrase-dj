"""The library sidebar: Phrase DJ's own playlists and folders, and the order of everything in it (djay's playlists and
folders among them, moved where you put them).

djay's library is never written. What's made or moved here is kept in Phrase DJ's own file
(~/Library/Application Support/PhraseDJ/sidebar.json): our playlists (a name and song ids), our folders (a name) and
the tree, the sidebar's order (ids only, djay's and ours), and the dividers in playlists (djay's too: a line, with
your note, before or after a song, to group a playlist's songs; not songs themselves). djay's playlists keep their songs and names (read only);
only where they sit in the sidebar is ours. One djay adds later goes where djay has it (in its folder, if that's in
the tree; else at the end).
"""
import os
import re
import threading
import uuid

import config  # noqa: E402
import datafile
FILE = os.path.join(os.path.dirname(config.SETTINGS_FILE), "sidebar.json")   # (beside the settings: a test copy's own)
LOCK = threading.Lock()
HEX32 = re.compile(r"[0-9a-f]{32}")
_cache = (None, {})   # (the file's stamp, its JSON) for showing: the lists ask on every request, read again only on a change


def _stamp():
    try:
        st = os.stat(FILE)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _read(for_write=True):
    """The sidebar file. For a change (`for_write`), a file that's there but can't be read raises datafile.Unreadable,
    so nothing is saved over it; for showing, it reads as empty (djay's playlists only, in djay's order), and is shared
    between calls, so it's never changed."""
    global _cache
    if for_write:
        d = datafile.read(FILE) or {}
    else:
        st = _stamp()
        if st != _cache[0]:
            _cache = (st, datafile.read_or_empty(FILE, {}))
        d = _cache[1]
    d.setdefault("playlists", {})   # id: {name, tracks}
    d.setdefault("folders", {})     # id: {name}
    d.setdefault("tree", None)      # [{id, children?}] (None: djay's order, nothing moved yet)
    d.setdefault("dividers", {})    # playlist id: [{id, at: song uuid, side: before / after, style, text}]
    d.setdefault("songDividers", {})   # song uuid: style. Songs shown as a divider wherever they are (a silent track
    #                                    used as one in djay, which has no dividers)
    return d


def _write(d):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    datafile.write(FILE, d, indent=1)


def _djay(lib):
    """djay's shown items: id -> (kind, parent folder id or None, name), in djay's order."""
    out = {}
    by_id = {p["id"]: p for p in lib.playlists}
    for i in lib.order:
        if i in by_id:
            out[i] = ("playlist", by_id[i].get("parent"), by_id[i]["name"])
        elif i in lib.folders and lib.folders[i].get("shown"):
            f = lib.folders[i]
            out[i] = ("folder", f.get("parent"), f["name"])
    return out


def _tree(lib, d):
    """The sidebar as nodes {id, kind, own, name, children (a folder's)}: the saved order, then djay's not in it yet
    (in their djay folder if that's here), then ours not in it (at the end)."""
    dj = _djay(lib)
    placed, by_id = set(), {}

    def node(i):
        if i in d["playlists"]:
            n = {"id": i, "kind": "playlist", "own": True, "name": d["playlists"][i].get("name", "")}
        elif i in d["folders"]:
            n = {"id": i, "kind": "folder", "own": True, "name": d["folders"][i].get("name", ""), "children": []}
        elif i in dj:
            n = {"id": i, "kind": dj[i][0], "own": False, "name": dj[i][2]}
            if dj[i][0] == "folder":
                n["children"] = []
        else:
            return None
        placed.add(i)
        by_id[i] = n
        return n

    def build(saved):
        out = []
        for s in saved if isinstance(saved, list) else []:
            i = s.get("id") if isinstance(s, dict) else None
            if not isinstance(i, str) or i in placed:
                continue
            n = node(i)
            if n is None:
                continue
            if n["kind"] == "folder":
                n["children"] = build(s.get("children"))
            out.append(n)
        return out

    roots = build(d["tree"])
    for i, (_, parent, _) in dj.items():   # (djay's order: a folder before what's in it)
        if i in placed:
            continue
        n = node(i)
        host = by_id.get(parent)
        (host["children"] if host and host["kind"] == "folder" else roots).append(n)
    for i in list(d["folders"]) + list(d["playlists"]):
        if i not in placed:
            roots.append(node(i))
    return roots


def _shape(nodes):
    """The tree to save: ids only."""
    return [{"id": n["id"], **({"children": _shape(n["children"])} if n["kind"] == "folder" else {})} for n in nodes]


def _walk(nodes, path=()):
    """Every node, in sidebar order, with its path (its folders' names)."""
    for n in nodes:
        yield n, list(path)
        if n["kind"] == "folder":
            yield from _walk(n["children"], path + (n["name"],))


def _find(nodes, i):
    """(node, its parent's children list, index) or None."""
    for k, n in enumerate(nodes):
        if n["id"] == i:
            return n, nodes, k
        if n["kind"] == "folder":
            r = _find(n["children"], i)
            if r:
                return r
    return None


def _playlist_tracks(lib, d, n):
    if n["own"]:
        return list(d["playlists"].get(n["id"], {}).get("tracks", []))
    p = next((p for p in lib.playlists if p["id"] == n["id"]), None)
    return list(p["tracks"]) if p else []


def _folder_tracks(lib, d, n):
    out = []
    for c, _ in _walk(n["children"]):
        if c["kind"] == "playlist":
            out += _playlist_tracks(lib, d, c)
    return list(dict.fromkeys(out))


# ---- reading (the caller holds the server's LOCK, the library refreshed)

def sidebar(lib, counts):
    """The tree for the page: each node with its songs' count and how many have stems (counts(tracks) -> (n, stems))."""
    with LOCK:
        d = _read(for_write=False)
        roots = _tree(lib, d)

        def out(nodes):
            r = []
            for n in nodes:
                tr = _folder_tracks(lib, d, n) if n["kind"] == "folder" else _playlist_tracks(lib, d, n)
                c, s = counts(tr)
                r.append({"id": n["id"], "kind": n["kind"], "own": n["own"], "name": n["name"], "count": c, "stems": s,
                          **({"children": out(n["children"])} if n["kind"] == "folder" else {})})
            return r
        return out(roots)


def flat(lib):
    """Every folder and playlist in sidebar order, as the other pages' playlist lists have them:
    {id, name, path, tracks, nums?, folder?, playlists?, own?}."""
    with LOCK:
        d = _read(for_write=False)
        roots = _tree(lib, d)
        by_id = {p["id"]: p for p in lib.playlists}
        r = []
        for n, path in _walk(roots):
            if n["kind"] == "folder":
                kids = sum(1 for c, _ in _walk(n["children"]) if c["kind"] == "playlist")
                r.append({"id": n["id"], "name": n["name"], "path": path, "folder": True, "playlists": kids,
                          "tracks": _folder_tracks(lib, d, n), "own": n["own"]})
            elif n["own"]:
                r.append({"id": n["id"], "name": n["name"], "path": path, "own": True, "tracks": _playlist_tracks(lib, d, n)})
            elif n["id"] in by_id:
                r.append({**by_id[n["id"]], "path": path})
        return r


def subtree(lib, ids):
    """The chosen playlists and folders (a folder: with everything in it), parents first: [{id, name, parent (a chosen
    folder's id, or None), folder, songs}], as an export takes them (onelibrary.export_drive)."""
    with LOCK:
        d = _read(for_write=False)
        roots = _tree(lib, d)
        want, out = set(ids), []
        def walk(nodes, parent, inside):
            for n in nodes:
                take = inside or n["id"] in want
                if take:
                    folder = n["kind"] == "folder"
                    songs = [] if folder else _playlist_tracks(lib, d, n)
                    out.append({"id": n["id"], "name": n["name"], "parent": parent, "folder": folder, "songs": songs})
                if n["kind"] == "folder":
                    walk(n["children"], n["id"] if take else parent, take)
        walk(roots, None, False)
        return out


def find(lib, pid):
    """A playlist or folder by id (ours or djay's), its songs as the sidebar has them; None if neither."""
    return next((p for p in flat(lib) if p["id"] == pid), None)


# ---- changes

def replace_song(old, new):
    """A song's id changed (new), or it left the library (None): our playlists follow. djay's aren't ours to change."""
    with LOCK:
        d = _read()
        changed = False
        for p in d["playlists"].values():
            cur = p.get("tracks") or []
            if old in cur:
                changed = True
                p["tracks"] = list(dict.fromkeys(new if u == old else u for u in cur if new or u != old))
        if changed:
            _write(d)


STYLES = ("line", "thick", "dashed", "band", "stars", "heading", "palestine", "g-blocks", "g-braille", "g-runes", "g-wires", "g-shapes",
          "g-errors", "g-flags", "g-dizzy", "g-binary")


def dividers(pid):
    """A playlist's dividers, and the style a new one gets (the last one chosen)."""
    with LOCK:
        d = _read(for_write=False)
    return d["dividers"].get(str(pid).upper(), []), d.get("dividerStyle") or "line"


def song_dividers():
    """{song uuid: style}: the songs shown as a divider in every playlist (Treat as Divider)."""
    with LOCK:
        return dict(_read(for_write=False)["songDividers"])


def _reanchor(divs, order, gone):
    """Songs leaving a playlist: a divider beside one moves to the next song left (before it), else the one before
    (after it); with no song left, it goes."""
    keep = [u for u in order if u not in gone]
    for dv in list(divs):
        if dv["at"] not in gone:
            continue
        k = order.index(dv["at"]) if dv["at"] in order else len(order)
        nxt = next((u for u in order[k + 1:] if u not in gone), None)
        prv = next((u for u in reversed(order[:k]) if u not in gone), None)
        if nxt:
            dv["at"], dv["side"] = nxt, "before"
        elif prv:
            dv["at"], dv["side"] = prv, "after"
        else:
            divs.remove(dv)
    return keep


def change(lib, body):
    """One change from the page: {op, ...}. Returns {ok, id?}. Raises ValueError for a bad one."""
    op = body.get("op")
    with LOCK:
        d = _read()
        roots = _tree(lib, d)
        res = {"ok": True}
        name = str(body.get("name") or "").strip()[:200]

        def place(n, parent, index):
            host = roots
            if parent:
                f = _find(roots, parent)
                if not f or f[0]["kind"] != "folder":
                    raise ValueError("no such folder")
                host = f[0]["children"]
            index = len(host) if index is None else max(0, min(len(host), int(index)))
            host.insert(index, n)

        if op in ("new-playlist", "new-folder"):
            i = str(uuid.uuid4()).upper()
            folder = op == "new-folder"
            if folder:
                d["folders"][i] = {"name": name or "New Folder"}
            else:
                tracks = [u for u in body.get("tracks") or [] if isinstance(u, str) and HEX32.fullmatch(u)]
                d["playlists"][i] = {"name": name or "New Playlist", "tracks": list(dict.fromkeys(tracks))}
            place({"id": i, "kind": "folder" if folder else "playlist", "own": True, "name": "", **({"children": []} if folder else {})},
                  body.get("parent"), body.get("index"))
            res["id"] = i
        elif op == "rename":
            i = body.get("id")
            if i in d["playlists"]:
                d["playlists"][i]["name"] = name or d["playlists"][i]["name"]
            elif i in d["folders"]:
                d["folders"][i]["name"] = name or d["folders"][i]["name"]
            else:
                raise ValueError("only Phrase DJ's own playlists and folders can be renamed (djay's are read only)")
        elif op == "delete":
            i = body.get("id")
            f = _find(roots, i)
            if not f or not f[0]["own"]:
                raise ValueError("only Phrase DJ's own playlists and folders can be deleted (djay's are read only)")
            n, host, k = f
            host[k:k + 1] = n.get("children", [])   # (a folder: what's in it stays, where the folder was)
            d["playlists"].pop(i, None)
            d["folders"].pop(i, None)
        elif op == "move":
            i, parent = body.get("id"), body.get("parent") or None
            f = _find(roots, i)
            if not f:
                raise ValueError("no such playlist or folder")
            n, host, k = f
            if parent and (parent == i or (n["kind"] == "folder" and _find(n["children"], parent))):
                raise ValueError("a folder can't go inside itself")
            index = body.get("index")
            host.pop(k)
            place(n, parent, index)
        elif op in ("divider-add", "divider-set", "divider-delete", "divider-move"):
            i = str(body.get("id") or "").upper()
            if not re.fullmatch(r"[0-9A-F-]{36}", i):
                raise ValueError("no such playlist")
            divs = d["dividers"].setdefault(i, [])
            if op == "divider-add":
                at, side = body.get("at"), body.get("side")
                if not (isinstance(at, str) and HEX32.fullmatch(at)) or side not in ("before", "after"):
                    raise ValueError("a divider goes before or after a song")
                dv = {"id": str(uuid.uuid4()).upper(), "at": at, "side": side, "style": d.get("dividerStyle") or "line", "text": ""}
                # (more than one at the same place: the new one nearest the song it's after, or furthest from the one it's before)
                divs.append(dv)
                res["div"] = dv
            else:
                dv = next((x for x in divs if x["id"] == body.get("div")), None)
                if not dv:
                    raise ValueError("no such divider")
                if op == "divider-delete":
                    divs.remove(dv)
                elif op == "divider-move":   # {at, side}: now before / after that song (last of any already there)
                    at, side = body.get("at"), body.get("side")
                    if not (isinstance(at, str) and HEX32.fullmatch(at)) or side not in ("before", "after"):
                        raise ValueError("a divider goes before or after a song")
                    divs.remove(dv)
                    dv["at"], dv["side"] = at, side
                    divs.append(dv)
                else:
                    if body.get("style") in STYLES:
                        dv["style"] = d["dividerStyle"] = body["style"]   # (the last chosen: new dividers' style)
                    if "text" in body:
                        dv["text"] = str(body.get("text") or "").strip()[:300]
            if not divs:
                d["dividers"].pop(i, None)
        elif op == "song-divider":   # {uuids, on, style?}: those songs shown as a divider in every playlist (or a song again)
            us = [u for u in body.get("uuids") or [] if isinstance(u, str) and HEX32.fullmatch(u)]
            if not us:
                raise ValueError("no such song")
            sd, st = d["songDividers"], body.get("style")
            for u in us:
                if not body.get("on", True):
                    sd.pop(u, None)
                else:
                    sd[u] = st if st in STYLES else sd.get(u) or d.get("dividerStyle") or "line"
            if st in STYLES:
                d["dividerStyle"] = st   # (the last chosen: new dividers' style)
        elif op == "reorder":   # {id, tracks}: the playlist's songs in a new order (the same songs, each once)
            i = body.get("id")
            if i not in d["playlists"]:
                raise ValueError("only Phrase DJ's own playlists can be re-ordered (djay's are read only)")
            us = body.get("tracks") or []
            cur = d["playlists"][i].get("tracks", [])
            if not isinstance(us, list) or len(us) != len(cur) or set(us) != set(cur) or len(set(us)) != len(us):
                raise ValueError("the playlist changed: reload it and try again")
            d["playlists"][i]["tracks"] = list(us)
            res["count"] = len(us)
        elif op in ("add-tracks", "remove-tracks"):
            i = body.get("id")
            if i not in d["playlists"]:
                raise ValueError("songs can only be added to Phrase DJ's own playlists (djay's are read only)")
            us = [u for u in body.get("tracks") or [] if isinstance(u, str) and HEX32.fullmatch(u)]
            cur = d["playlists"][i].setdefault("tracks", [])
            if op == "add-tracks":
                cur += [u for u in dict.fromkeys(us) if u not in cur]
            else:
                gone = set(us)
                d["playlists"][i]["tracks"] = [u for u in cur if u not in gone]
                _reanchor(d.get("dividers", {}).get(i, []), cur, gone)
            res["count"] = len(d["playlists"][i]["tracks"])
        else:
            raise ValueError("unknown change")
        d["tree"] = _shape(roots)
        _write(d)
        return res

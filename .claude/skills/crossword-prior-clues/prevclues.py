#!/usr/bin/env python3
"""Find John's earlier clues for a list of crossword entries.

Usage: prevclues.py ENTRIES.tsv [--puzzles DIR] > draft.json

ENTRIES.tsv holds one "SLOT<TAB>ENTRY" per line. Entries match on letters and
digits only, so "AC/DC" finds "ACDC" and "AÇAÍ" finds "ACAI".

Output is a JSON list, one record per entry that has history:

  {"slot", "entry",
   "open": [clue...],   # commented out, an uncommented alternate, or only
                        # in a grid file beside a usable text file
   "ran":  [clue...]}   # first clue of an uncommented block, or from a grid
                        # file in a folder with no usable text file

A clue is {"clue", "num", "title", "slot", "src"}. Where a folder has a text
file with slot blocks, that file is the clue list John submitted. Its other
grid files are working copies or rejected versions, so their clues are open.
"""
import argparse, json, os, re, subprocess, sys, unicodedata

DEFAULT = os.path.expanduser("~/Library/CloudStorage/Dropbox/Crosswords/Puzzles")
GRID_EXT = (".puz", ".ipuz", ".pdf")


def grid_rank(fn):
    """Order a folder's grid files by how likely each is the submitted version.

    0: the submission PDF, named after the constructors ("Kugelman_Title.pdf").
    1: a plain .puz or .ipuz.
    2: drafts, venue copies with their edits, and blank or solution printouts.
    """
    low = fn.lower()
    if re.search(r"draft|edit|blank|solution|lock|title page|avc|av-club|universal|nyt|\d{4}", low):
        return 2
    if low.endswith(".pdf"):
        return 0 if "kugelman" in low else 2
    return 1


def norm(s):
    return re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFKD", s).upper())


def ckey(s):
    s = unicodedata.normalize("NFKD", re.sub(r"<[^>]+>", "", s.lower()))
    return re.sub(r"[^a-z0-9]", "", s)


def folder_label(d):
    m = re.match(r"(\d+)\. (.*?) \(\d+x\d+\)(?: with (.*))?$", d)
    if not m:
        return d[:3], d
    title = m.group(2) + (f" with {m.group(3)}" if m.group(3) else "")
    return m.group(1), title


# --- Text files -------------------------------------------------------------
# A block is a header line, "[#] [SLOT] ENTRY", then clue lines indented by
# two or more spaces or a tab, each optionally prefixed with "#".
HDR = re.compile(r"^(#)?\s?(?:(\d+[AD])[ \t]+)?([A-Z0-9À-Ý][A-Z0-9À-Ý '’&./\-]*?)\s*$")
CLUE = re.compile(r"^(#)?(?:[ \t]{2,}|\t)(\S.*?)\s*$")


def text_blocks(path):
    blocks, cur = [], None
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            m = CLUE.match(line)
            if m and cur is not None:
                cur["clues"].append((m.group(2), bool(m.group(1))))
                continue
            m = HDR.match(line)
            if m and (m.group(2) or len(m.group(3)) >= 2):
                cur = {"slot": m.group(2), "entry": m.group(3),
                       "commented": bool(m.group(1)), "clues": []}
                blocks.append(cur)
            elif line.strip() not in ("", "#"):
                cur = None
    return [b for b in blocks if b["slot"] or b["clues"]]


# --- Grid files -------------------------------------------------------------
def puz_clues(path):
    b = open(path, "rb").read()
    w, h, n = b[0x2C], b[0x2D], int.from_bytes(b[0x2E:0x30], "little")
    sol = b[0x34:0x34 + w * h].decode("latin-1")
    def dec(s):
        try:
            return s.decode("utf-8")
        except UnicodeDecodeError:
            return s.decode("cp1252", errors="replace")
    strings = [dec(s) for s in b[0x34 + 2 * w * h:].split(b"\0")]
    clues = strings[3:3 + n]
    blk = lambda r, c: not (0 <= r < h and 0 <= c < w) or sol[r * w + c] in ".:"
    out, num, i = [], 0, 0
    for r in range(h):
        for c in range(w):
            if blk(r, c):
                continue
            a = blk(r, c - 1) and not blk(r, c + 1)
            d = blk(r - 1, c) and not blk(r + 1, c)
            num += a or d
            for go, tag, dr, dc in ((a, "A", 0, 1), (d, "D", 1, 0)):
                if go and i < len(clues):
                    ans, rr, cc = "", r, c
                    while not blk(rr, cc):
                        ans += sol[rr * w + cc]; rr += dr; cc += dc
                    out.append((f"{num}{tag}", ans, clues[i])); i += 1
    return out


def ipuz_clues(path):
    j = json.load(open(path, encoding="utf-8"))
    sol, grid = j["solution"], j["puzzle"]
    val = lambda v: v.get("value") if isinstance(v, dict) else v
    cell = lambda v: v.get("cell") if isinstance(v, dict) else v
    pos = {str(cell(v)): (r, c) for r, row in enumerate(grid) for c, v in enumerate(row)
           if cell(v) not in (0, "0", "#", None, "")}
    out = []
    for key, tag, dr, dc in (("Across", "A", 0, 1), ("Down", "D", 1, 0)):
        for cl in j["clues"].get(key, []):
            n, t = (cl["number"], cl["clue"]) if isinstance(cl, dict) else cl
            r, c = pos[str(n)]
            ans = ""
            while 0 <= r < len(sol) and 0 <= c < len(sol[0]) and val(sol[r][c]) not in ("#", None):
                ans += val(sol[r][c]); r += dr; c += dc
            out.append((f"{n}{tag}", ans, t))
    return out


def pdf_clues(path):
    """Submission PDFs list each clue as "N  Clue text   ANSWER", with a long
    clue's overflow on the next line, indented."""
    try:
        text = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True,
                              text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    out, tag, prev = [], None, ""
    for line in text.splitlines():
        s = line.strip()
        if s in ("ACROSS", "DOWN"):
            tag = s[0]
        elif m := re.match(r"^(\d+)\s+(.+?)\s{2,}([A-Z]+)$", s):
            if tag:
                out.append([m.group(1) + tag, m.group(3), m.group(2)])
        elif s and prev.strip() and out and line[:1].isspace():
            out[-1][2] += " " + s
        prev = line
    return [tuple(c) for c in out]


def grid_clues(path):
    try:
        if path.endswith(".puz"):
            return puz_clues(path)
        if path.endswith(".ipuz"):
            return ipuz_clues(path)
        return pdf_clues(path)
    except Exception as e:  # a malformed file shouldn't stop the search
        print(f"skipped {path}: {e}", file=sys.stderr)
        return []


# --- Main -------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("entries")
    ap.add_argument("--puzzles", default=DEFAULT)
    args = ap.parse_args()

    entries = []
    for line in open(args.entries, encoding="utf-8"):
        if line.strip():
            slot, entry = line.rstrip("\n").split("\t")[:2]
            entries.append((slot.strip(), entry.strip()))
    recs = {norm(e): {"slot": s, "entry": e, "open": [], "ran": []}
            for s, e in entries}

    for d in sorted(os.listdir(args.puzzles)):
        path = os.path.join(args.puzzles, d)
        if not os.path.isdir(path):
            continue
        num, title = folder_label(d)
        files = sorted(os.listdir(path))
        seen = {}  # (entry key, clue key) already found in this folder's text
        nblocks = 0
        for fn in files:
            if not fn.endswith(".txt"):
                continue
            for b in text_blocks(os.path.join(path, fn)):
                nblocks += bool(b["slot"])
                for alt in re.split(r"\s+/\s+", b["entry"]):
                    k = norm(alt)
                    if k not in recs:
                        continue
                    for i, (text, commented) in enumerate(b["clues"]):
                        c = {"clue": text, "num": num, "title": title, "slot": b["slot"], "src": fn}
                        hashed = b["commented"] or commented
                        # Slotless blocks are theme brainstorming, never a clue list.
                        ran = not hashed and i == 0 and bool(b["slot"])
                        recs[k]["ran" if ran else "open"].append(c)
                        if seen.get((k, ckey(text)), 0) is not None:
                            seen[(k, ckey(text))] = None if (ran or hashed) else c
        ran_here = set()  # entries with a ran clue from this folder's grid files
        for fn in sorted(files, key=grid_rank):
            if not fn.lower().endswith(GRID_EXT):
                continue
            for slot, ans, text in grid_clues(os.path.join(path, fn)):
                k = norm(ans)
                if k not in recs or not text.strip() or text == "<<NO CLUE>>":
                    continue
                if (k, ckey(text)) in seen and (nblocks or seen[(k, ckey(text))] is None):
                    continue  # the text file already has it
                alt = seen.get((k, ckey(text)))
                seen[(k, ckey(text))] = None
                c = {"clue": text, "num": num, "title": title, "slot": slot, "src": fn}
                if nblocks or k in ran_here:  # a working copy or later edit
                    recs[k]["open"].append(c)
                else:  # no usable text file: the best grid file is the record
                    if alt:
                        recs[k]["open"].remove(alt)
                    recs[k]["ran"].append(c)
                    ran_here.add(k)

    out = []
    for _, e in entries:
        r = recs[norm(e)]
        if not (r["open"] or r["ran"]):
            continue
        out.append(r)
        recs[norm(e)] = {"open": [], "ran": []}  # emit a repeated entry once
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    print(f"{len(out)} of {len(entries)} entries have history", file=sys.stderr)


if __name__ == "__main__":
    main()

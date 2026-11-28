#!/usr/bin/env python3
"""Drop repeated open clues from prevclues.py output and render the HTML page.

Usage: render.py DRAFT.json REPEATS.json --title "Puzzle" --total N -o page.html

REPEATS.json lists open clues that repeat a ran clue's wording or pun,
matching on letters only:

  {"ENTRY": ["open clue", ...]}

Those clues, and any open clue worded exactly like a ran clue, are left off
the page. A listed clue that matches nothing is an error, so a typo can't
silently keep a repeat. Clues that ran render struck through.
"""
import argparse, html, json, os, re, unicodedata

ckey = lambda s: re.sub(r"[^a-z0-9]", "", unicodedata.normalize(
    "NFKD", re.sub(r"<[^>]+>", "", s.lower())))

ap = argparse.ArgumentParser()
ap.add_argument("draft")
ap.add_argument("repeats")
ap.add_argument("--title", required=True)
ap.add_argument("--total", type=int, required=True, help="number of entries in the puzzle")
ap.add_argument("-o", "--out", required=True)
a = ap.parse_args()
data = json.load(open(a.draft, encoding="utf-8"))
repeats = json.load(open(a.repeats, encoding="utf-8"))
errors = [f"unknown entry {e}" for e in repeats if e not in {r["entry"] for r in data}]
dropped = 0
for r in data:
    ran = {ckey(c["clue"]) for c in r["ran"]}
    strike = {ckey(c) for c in repeats.get(r["entry"], [])}
    found = {ckey(c["clue"]) for c in r["open"]} & strike
    errors += [f"{r['entry']}: no open clue {k!r}" for k in strike - found]
    before = len(r["open"])
    keep, seen = [], strike | ran
    for c in r["open"]:
        if ckey(c["clue"]) not in seen:
            seen.add(ckey(c["clue"])); keep.append(c)
    r["open"] = keep
    dropped += before - len(r["open"])
    r["ran"].sort(key=lambda c: c["num"])
if errors:
    raise SystemExit("\n".join(errors))

tmpl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "template.html"),
            encoding="utf-8").read()
blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
page = (tmpl.replace("__TITLE__", html.escape(a.title))
        .replace("__DATA__", blob).replace("__TOTAL__", str(a.total)))
open(a.out, "w", encoding="utf-8").write(page)
print(f"wrote {a.out}: {len(data)} entries, {dropped} repeated open clues left off")

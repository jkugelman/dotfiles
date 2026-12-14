#!/usr/bin/env python3
"""Find trivial changed lines in a walk-and-talk review, by kind.

Reads the review's repo, base and head from its manifest, sorts every added
line into a kind of trivial change or none, and prints either a report to read
or the targets to pass to `walk_and_talk.py mark`.

Kinds:
  imports       use/mod lines (Rust), import/from (Python), import (JS/TS)
  reexports     `pub use` lines, which define a module's public API
  empty-init    `field: Vec::new(),` and other empty values in struct literals
  passthrough   `field,` shorthand, `field: self.field,`, `let field = x.field;`
  ignored       `field: _,` in exhaustive destructures
  none-arg      a lone `None,` argument
  derives       a `#[derive(...)]` line that replaces another
  lint-allows   `#[allow(...)]` lines and the comment lines just above them
  deps          lines in dependency manifests and lockfiles that already existed
  boilerplate   lines shared by many sibling files, such as the same file in
                other crates, or by the files `--corpus` names; never control
                flow or `..` struct updates
  snapshots     generated snapshot files (`.snap`)

The field kinds (empty-init, passthrough, ignored) and none-arg, derives and
deps skip files the review adds: in new code, they're part of reading the new
item.

Blank lines, punctuation-only lines, empty comments and short common lines
(`Self {`, `init,`) are filler: they're picked when they sit between two
picked lines.
"""

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

KINDS = [
    "imports",
    "reexports",
    "empty-init",
    "passthrough",
    "ignored",
    "none-arg",
    "derives",
    "lint-allows",
    "deps",
    "boilerplate",
    "snapshots",
]
DEFAULT_OFF = {"reexports", "snapshots"}
FIELD_KINDS = {"empty-init", "passthrough", "ignored"}

LOCKFILES = {
    "Cargo.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "go.sum",
    "uv.lock",
    "poetry.lock",
}
MANIFESTS = {"Cargo.toml", "package.json", "go.mod", "pyproject.toml"}

VIS = r"(?:pub(?:\([a-z:]+\))? )?"
EMPTY = r"(?:Vec::new\(\)|vec!\[\]|None|Default::default\(\)|String::new\(\)|\[\]|\{\}|false)"

# A line is boilerplate when at least this share of its corpus has it too.
BOILERPLATE_SHARE = 0.2
MIN_CORPUS = 5
# Control flow and struct-update syntax say something even when they're common.
CONTROL = re.compile(r"^(?:return\b|if\b|else\b|\} else\b|match\b|break\b|continue\b|\.\.)")
# Shorter common lines (`Self {`, `init,`) count only as filler.
MIN_BOILERPLATE_CHARS = 12


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True)


def load_review(manifest, layer):
    m = json.loads(Path(manifest).read_text())
    if "layers" in m:
        if layer is None:
            sys.exit(f"{manifest} is a stack: pass --layer N (1 is the bottom PR)")
        lay = m["layers"][layer - 1]
        return lay.get("repo", m["repo"]), lay["base"], lay["head"]
    return m["repo"], m["base"], m["head"]


def is_filler(s):
    """Blank, punctuation-only, or an empty comment."""
    return not re.search(r"[A-Za-z0-9]", s) or s in ("//", "//!", "///", "#", "#[cfg(test)]")


class Corpus:
    """Line counts over files at head, for spotting boilerplate."""

    def __init__(self, repo, head, added_files, globs):
        self.repo = repo
        self.head = head
        self.files = [
            f
            for f in git(repo, "ls-tree", "-r", "--name-only", head).split("\n")
            if f and f not in added_files
        ]
        self.globs = globs
        self.cache = {}
        self.sibling_cache = {}

    def _read(self, paths):
        proc = subprocess.run(
            ["git", "-C", self.repo, "cat-file", "--batch"],
            input="".join(f"{self.head}:{p}\n" for p in paths).encode(),
            capture_output=True,
            check=True,
        )
        out, pos, texts = proc.stdout, 0, []
        for _ in paths:
            nl = out.index(b"\n", pos)
            header = out[pos:nl].split()
            size = int(header[2])
            texts.append(out[nl + 1 : nl + 1 + size].decode(errors="replace"))
            pos = nl + 1 + size + 1
        return texts

    def _counts(self, pattern_key, paths):
        if pattern_key not in self.cache:
            counts = Counter()
            for text in self._read(paths) if paths else []:
                counts.update({line.strip() for line in text.split("\n")})
            self.cache[pattern_key] = (len(paths), counts)
        return self.cache[pattern_key]

    def siblings(self, path):
        """The pattern that swaps one directory of `path` for `*` and matches
        the most other files: `crates/x/src/lib.rs` -> `crates/*/src/lib.rs`."""
        if path not in self.sibling_cache:
            self.sibling_cache[path] = self._siblings(path)
        return self.sibling_cache[path]

    def _siblings(self, path):
        parts = path.split("/")
        best = (None, [])
        for i in range(len(parts) - 1):
            pat = "/".join(parts[:i] + ["*"] + parts[i + 1 :])
            hits = [f for f in self.files if f != path and fnmatch.fnmatchcase(f, pat) and f.count("/") == path.count("/")]
            if len(hits) > len(best[1]):
                best = (pat, hits)
        return best

    def share(self, path, line):
        """The largest share of files in any of `path`'s corpora that have `line`."""
        shares = []
        pat, hits = self.siblings(path)
        if len(hits) >= MIN_CORPUS:
            n, counts = self._counts(pat, hits)
            shares.append(counts[line] / n)
        for g in self.globs:
            hits = [f for f in self.files if fnmatch.fnmatchcase(f, g)]
            if len(hits) >= MIN_CORPUS:
                n, counts = self._counts(g, hits)
                shares.append(counts[line] / n)
        return max(shares, default=0)


def hunks(repo, base, head):
    """Yield (path, is_new, [(head_line, text)], removed_lines) per hunk."""
    new = added_files(repo, base, head)
    path = None
    cur = None
    for line in git(repo, "diff", "-U0", "--no-color", base, head).split("\n"):
        if line.startswith("diff "):
            if cur:
                yield cur
            cur = None
            continue
        if line.startswith("+++ "):
            path = line[6:] if line != "+++ /dev/null" else None
            continue
        if line.startswith("--- "):
            continue
        m = re.match(r"^@@ -\S+ \+(\d+)(?:,\d+)? @@", line)
        if m:
            if cur:
                yield cur
            cur = (path, path in new, [], [])
            n = int(m.group(1))
            continue
        if cur is None or path is None:
            continue
        if line.startswith("+"):
            cur[2].append((n, line[1:]))
            n += 1
        elif line.startswith("-"):
            cur[3].append(line[1:])
    if cur:
        yield cur


def added_files(repo, base, head):
    return set(git(repo, "diff", "--name-only", "--diff-filter=A", base, head).split())


def classify(s, path, is_new, removed_derive):
    """The kind of an added line (stripped), with its field, or (None, None)."""
    name = Path(path).name
    if name.endswith(".snap"):
        return "snapshots", None
    if name in LOCKFILES or name in MANIFESTS:
        return (None, None) if is_new else ("deps", None)
    if re.match(r"^pub(?:\([a-z:]+\))? use\s", s):
        return "reexports", None
    if (
        re.match(r"^use\s", s)
        or re.match(VIS + r"mod [a-z_][a-z0-9_]*;$", s)
        or re.match(r"^(?:import\s|from\s+\S+\s+import\s)", s)
    ):
        return "imports", None
    if re.match(r"^#!?\[allow\(", s):
        return "lint-allows", None
    if is_new:
        return None, None
    if s.startswith("#[derive(") and removed_derive:
        return "derives", None
    if s == "None,":
        return "none-arg", None
    m = re.match(r"^([a-z_][a-z0-9_]*): _,$", s)
    if m:
        return "ignored", m.group(1)
    m = re.match(r"^([a-z_][a-z0-9_]*): " + EMPTY + ",$", s)
    if m:
        return "empty-init", m.group(1)
    m = re.match(r"^([a-z_][a-z0-9_]*),$", s) or re.match(
        r"^([a-z_][a-z0-9_]*): self\.\1,$", s
    )
    if m:
        return "passthrough", m.group(1)
    m = re.match(r"^let (?:mut )?([a-z_][a-z0-9_]*) = [a-z_][a-z0-9_.]*\.\1;$", s)
    if m:
        return "passthrough", m.group(1)
    return None, None


def find(repo, base, head, corpus):
    """Every added line as [path, line, kind, field, text, hunk_index, filler]."""
    rows = []
    for i, (path, is_new, added, removed) in enumerate(hunks(repo, base, head)):
        removed_derive = any(r.strip().startswith("#[derive(") for r in removed)
        block_kind = None  # a multi-line `use … {` gives its lines its kind
        hrows = []
        for n, text in added:
            s = text.strip()
            kind, field = classify(s, path, is_new, removed_derive)
            if block_kind:
                kind, field = block_kind, None
                if s.endswith("};"):
                    block_kind = None
            elif kind in ("imports", "reexports") and s.endswith("{"):
                block_kind = kind
            filler = is_filler(s)
            if kind is None and not filler and corpus is not None and not CONTROL.match(s):
                if corpus.share(path, s) >= BOILERPLATE_SHARE:
                    if len(s) >= MIN_BOILERPLATE_CHARS:
                        kind = "boilerplate"
                    else:
                        filler = True
            hrows.append([path, n, kind, field, text, i, filler])
        # Comment lines directly above an `#[allow]` explain it, and go with it.
        for j, row in enumerate(hrows):
            if row[2] == "lint-allows":
                k = j - 1
                while k >= 0 and hrows[k][4].strip().startswith("//") and hrows[k][1] == hrows[k + 1][1] - 1:
                    hrows[k][2] = "lint-allows"
                    k -= 1
        rows.extend(hrows)
    return rows


def added_fields(repo, base, head):
    """Fields and parameters the review adds to items that already existed.

    A declaration (`name: Type,`) counts when its hunk adds at most a few code
    lines, which is how a field or parameter added to an existing struct or
    function looks. A bigger hunk is a new item, whose fields are new code.
    """
    names = set()
    for path, is_new, added, _ in hunks(repo, base, head):
        if is_new or not path.endswith(".rs"):
            continue
        code = [t.strip() for _, t in added if t.strip() and not t.strip().startswith("//")]
        if len(code) > 4:
            continue
        for s in code:
            m = re.match(VIS + r"(?:mut )?([a-z_][a-z0-9_]*): (.+),$", s)
            if not m:
                continue
            if re.search(r"::(?:new|default)\(|!|\bself\.|^(?:None|Some\(|true|false|\d)", m.group(2)):
                continue
            names.add(m.group(1))
    return names


def select(rows, kinds, fields, scope, excluded):
    """The lines to mark: the chosen kinds, then filler between them."""

    def chosen(row):
        path, n, kind, field = row[:4]
        if kind not in kinds or f"{path}:{n}" in excluded:
            return False
        return not (kind in FIELD_KINDS and fields is not None and field not in fields)

    by_hunk = defaultdict(list)
    for row in rows:
        by_hunk[row[5]].append(row)
    picked = set()
    # A hunk whose every added line is chosen or filler goes whole.
    for hrows in by_hunk.values():
        if any(chosen(r) for r in hrows) and all(chosen(r) or r[6] for r in hrows):
            picked |= {(r[0], r[1]) for r in hrows}
    if scope == "lines":
        picked |= {(r[0], r[1]) for r in rows if chosen(r)}
        filler = {(r[0], r[1]) for r in rows if r[6] and f"{r[0]}:{r[1]}" not in excluded}
        for path in {p for p, _ in picked}:
            ns = sorted(n for p, n in picked if p == path)
            for a, b in zip(ns, ns[1:]):
                gap = {(path, k) for k in range(a + 1, b)}
                if gap and gap <= filler:
                    picked |= gap
    return picked


def ranges(picked):
    out = []
    for path in sorted({p for p, _ in picked}):
        ns = sorted(n for p, n in picked if p == path)
        start = prev = ns[0]
        for n in ns[1:] + [None]:
            if n == prev + 1:
                prev = n
                continue
            out.append(f"{path}:{start}" + (f"-{prev}" if prev != start else ""))
            if n is not None:
                start = prev = n
    return out


def report(rows, picked, kinds):
    by_kind = defaultdict(list)
    for row in rows:
        if (row[0], row[1]) in picked and row[2] in kinds:
            by_kind[row[2]].append(row)
    for kind in KINDS:
        krows = by_kind[kind]
        if not krows:
            continue
        files = len({r[0] for r in krows})
        print(f"== {kind}: {len(krows)} lines in {files} files")
        if kind in FIELD_KINDS:
            counts = Counter(r[3] for r in krows)
            print("   fields: " + ", ".join(f"{f} ({c})" for f, c in sorted(counts.items())))
        for row in krows:
            print(f"   {row[0]}:{row[1]}\t{row[4].strip()[:110]}")
    filler = [r for r in rows if (r[0], r[1]) in picked and r[2] not in kinds]
    if filler:
        print(f"== filler between picked lines: {len(filler)} lines")
        for row in filler:
            if row[4].strip():
                print(f"   {row[0]}:{row[1]}\t{row[4].strip()[:110]}")
    print(f"\n{len(picked)} lines in {len(ranges(picked))} ranges")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("manifest")
    p.add_argument("--layer", type=int, help="layer of a stack manifest, 1 = bottom")
    p.add_argument(
        "--kinds",
        default=",".join(k for k in KINDS if k not in DEFAULT_OFF),
        help="comma-separated kinds (default: all but " + " and ".join(sorted(DEFAULT_OFF)) + ")",
    )
    p.add_argument(
        "--fields",
        help="comma-separated field names: empty-init, passthrough and ignored "
        "lines count only for these (default: the fields and parameters the "
        "review adds to existing structs and functions)",
    )
    p.add_argument(
        "--any-field", action="store_true",
        help="count empty-init, passthrough and ignored lines for any field",
    )
    p.add_argument(
        "--corpus", action="append", default=[], metavar="GLOB",
        help="also count lines shared by the files at head matching GLOB as "
        "boilerplate, for every changed file (repeatable)",
    )
    p.add_argument(
        "--scope",
        choices=["hunks", "lines"],
        default="lines",
        help="hunks: only hunks whose every added line is picked or filler; "
        "lines: every picked line, and filler between them (default)",
    )
    p.add_argument(
        "--exclude", action="append", default=[], metavar="PATH:LINE",
        help="leave out this line (repeatable)",
    )
    p.add_argument(
        "--targets", action="store_true",
        help="print path:range targets for `walk_and_talk.py mark`, one per line",
    )
    a = p.parse_args()
    kinds = set(a.kinds.split(","))
    unknown = kinds - set(KINDS)
    if unknown:
        sys.exit(f"unknown kinds: {', '.join(sorted(unknown))}")
    repo, base, head = load_review(a.manifest, a.layer)
    if a.any_field:
        fields = None
    elif a.fields:
        fields = set(a.fields.split(","))
    else:
        fields = added_fields(repo, base, head)
        print("fields: " + ", ".join(sorted(fields)), file=sys.stderr)
    corpus = Corpus(repo, head, added_files(repo, base, head), a.corpus) if "boilerplate" in kinds else None
    rows = find(repo, base, head, corpus)
    picked = select(rows, kinds, fields, a.scope, set(a.exclude))
    if a.targets:
        print("\n".join(ranges(picked)))
    else:
        report(rows, picked, kinds)


if __name__ == "__main__":
    main()

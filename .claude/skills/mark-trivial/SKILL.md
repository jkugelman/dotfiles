---
name: mark-trivial
description: Use when John asks to mark trivial changes reviewed in a walk-and-talk review (imports, empty field initializations, fields passed through, dependency lines), or to find what's trivial in one. Also offer it after building or updating a walk-and-talk review of a large diff. An adjunct to walk-and-talk, which runs the review page.
---

# Mark trivial changes reviewed

Finds the trivial lines in a walk-and-talk review's diff, sorted by kind, asks John which kinds to mark, and marks them reviewed on his page. It saves him clicking through lines nobody needs to read.

`scripts/find_trivial.py <manifest>` reads the review's `repo`, `base` and `head` from its manifest (`--layer N` for a stack) and sorts every added line into a kind:

| Kind | What it matches | Default |
|---|---|---|
| `imports` | `use` and `mod x;` lines, Python and JS imports | on |
| `empty-init` | `field: Vec::new(),`, `None`, `vec![]`, `Default::default()` and similar | on |
| `passthrough` | `field,` shorthand, `field: self.field,`, `let field = x.field;` | on |
| `ignored` | `field: _,` in exhaustive destructures | on |
| `none-arg` | a lone `None,` argument | on |
| `derives` | a `#[derive(...)]` line that replaces another | on |
| `lint-allows` | `#[allow(...)]` lines and the comment lines just above them | on |
| `deps` | dependency manifests and lockfiles in files that already existed | on |
| `boilerplate` | lines that at least a fifth of the line's corpus shares, such as the parts of a new dissector's `lib.rs`, `Cargo.toml` and `build.rs` copied from crate to crate | on |
| `reexports` | `pub use` lines, which define a module's public API | off |
| `snapshots` | generated `.snap` files, which record expected output | off |

`empty-init`, `passthrough` and `ignored` count only for the fields and parameters the review adds to existing structs and functions. The script detects them from small hunks and prints them on stderr; `--fields a,b` names them instead, and `--any-field` drops the filter.

The field kinds, `none-arg`, `derives` and `deps` skip files the review adds: in new code, they're part of reading the new item.

A line's corpus for `boilerplate` is its siblings: the files at head that match its path with one directory swapped for `*`, such as `dissectors/dissectors/*/src/lib.rs`. `--corpus GLOB` adds another corpus for every file; it's how test code that copies a dissector's shape (test dissectors in a test module) gets its boilerplate found. Control flow and `..` struct updates never count, so a new crate's customizations stay unmarked: its name, metadata, dependencies and logic.

Blank lines, punctuation, empty comments, `#[cfg(test)]` and short common lines (`Self {`, `init,`) are filler, picked only between two picked lines.

## Steps

1. Run the report and read every line it lists. walk-and-talk requires reading each change before marking it for the reviewer.

   ```bash
   python3 ~/.claude/skills/mark-trivial/scripts/find_trivial.py <manifest>
   ```

2. Show John a table of the kinds found, with a count and an example of each, and say which you'd mark.
   Then list the maybes: changes you noticed while reading that look trivial but fall outside the kinds, such as a debug `.field(…)` line, or boilerplate a `--corpus` would catch.
   Name any line in a chosen kind that isn't trivial, like an empty default that carries meaning, and leave it out with `--exclude path:line`.

3. Mark what he picks. Pipe the targets through `xargs`, because zsh doesn't split an unquoted variable into words:

   ```bash
   python3 ~/.claude/skills/mark-trivial/scripts/find_trivial.py <manifest> --kinds imports,deps --targets \
     | xargs uv run ~/.claude/skills/walk-and-talk/scripts/walk_and_talk.py mark <manifest>
   ```

   `--scope lines` (the default) marks trivial lines wherever they are, including inside hunks with real code, plus the blank lines between them. `--scope hunks` marks only hunks where every added line is trivial.

4. Report the count `mark` prints, and anything you left out and why.

After the review moves to new commits, run it again: marks move with their lines, and changed lines lose theirs.

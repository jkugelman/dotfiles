---
name: crossword-prior-clues
description: Use when John is cluing a new crossword (usually a Google Sheet with Slot and Entry columns) and wants his previous clues for its entries — what he can reuse and what already ran — pulled from his puzzle files under ~/Library/CloudStorage/Dropbox/Crosswords/Puzzles.
---

# Prior clues for a new puzzle

Gathers every clue John has written before for a new puzzle's entries and
sorts them into two groups:

- **Open**: clues he can reuse. These are clues commented out with `#`,
  plus uncommented alternates that didn't run.
- **Ran**: clues already published. Never repeat one, or a near-copy of
  its wording or pun.

The result is an artifact page with one row per entry and one line per
clue: open clues first, then clues that ran, struck through. Open clues that
repeat one that ran are left off.

## Where clues live

Each puzzle has a folder `NNN. Title (WxH)[ with Collaborator]`. Its record
is usually a `.txt` clue file in the format the `crossword-clue-sheet` skill
describes: a header line `[#] [SLOT] ENTRY`, then indented clue lines.

- **A commented-out block (`# 14A ENTRY`)** is from a rejected puzzle or an
  abandoned grid. All of its clues are open.
- **In an uncommented block**, the first clue is the one that ran. The rest
  are alternates, and alternates count as open.
- **A block with no slot** is theme brainstorming. Its clues are open.
- **Old files vary in format**: tab-separated, entries without spaces, theme
  brainstorming. Entries match on letters and digits only.

**Grid files** (`.puz`, `.ipuz`, submission PDFs) fill the gaps:

- **Folder with a text file**: the text file named after the puzzle is the
  clue list John submitted. Every other file there is a working copy, a
  rejected version or a venue's edit, such as #010's PDF, #018's `.puz` and
  #042's Universal `.puz`. Their clues are open, and worth scraping.
- **No text file, or one with no slot blocks** (midis, early puzzles, #014,
  #015, #050): the submitted grid file is the record. That's the submission
  PDF named after the constructors (`AlswagerKugelman_EscapeTheEvilX.pdf`),
  else a plain `.puz` or `.ipuz`. Drafts and venue copies are open.

One puzzle has at most one ran clue per entry. Two means a working copy was
mistaken for the submitted list.

## Steps

1. **Get the entries.** Read the Clues tab of the puzzle's Sheet with the
   Google Sheets tools, then write `SLOT<TAB>ENTRY` lines to a `.tsv` in the
   scratchpad.

2. **Search.** Run:

   ```
   ~/.claude/skills/crossword-prior-clues/prevclues.py entries.tsv > draft.json
   ```

   Each record has `open` and `ran` lists.

3. **Drop repeats.** Read each entry's open clues against its ran clues.
   Drop an open clue only when its wording or its pun is essentially the
   same as one that ran. Alternates are often slight rewordings of each other.

   | Dropped | After this ran |
   |---|---|
   | ATRIA "Check-in spaces" | "Check-in areas" |
   | AÇAÍ "Three-syllabled fruit" | "Trisyllabic fruit" |
   | SLY "Vulpine adjective" | "Vulpine" |
   | CIA "Org. HQed in Langley" | "Langley org." |

   Sharing a subject or meaning is not a repeat:

   | Open | After this ran |
   |---|---|
   | AHEM "[Hey!]" | "[Excuse me]" |
   | REX "Roman king" | "Title for Oedipus or a Tyrannosaurus" |
   | PRIMO "S tier" | "Top tier" |
   | RAIL "Skate park fixture" | "Grindable bar at a skate park" |

   Open clues worded exactly like a ran clue are dropped automatically.

4. **List the repeats** in `repeats.json`:

   ```json
   {"SLY": ["Vulpine adjective"], "KIA": ["Rio or Carnival, e.g."]}
   ```

5. **Render and publish.** Run:

   ```
   ~/.claude/skills/crossword-prior-clues/render.py draft.json repeats.json \
     --title "<Puzzle title>" --total <entry count> -o prior-clues.html
   ```

   It refuses a repeat that matches no clue. Publish the page with the
   Artifact tool.

6. **Report in chat.** List the dropped clues and the close calls you left
   open, so John can overrule them.

## Common mistakes

- **Trusting a `.puz` or PDF over the text file.** It's a working copy, a
  rejected grid, or a venue's edit.
- **Ignoring alternates.** They're reusable, and they're where most of the
  near-repeats hide.
- **Striking clues that only share a subject.** Two skate-park clues for
  RAIL are both fine unless they use the same pun.
- **Listing entries with no history.** One count on the page is enough.

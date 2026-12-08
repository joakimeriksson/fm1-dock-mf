# The card: how a module shows on fm1-dock's module page

A module that ships to fm1-dock gets a card on its module page (`docs/modules/modules.json` there): a title, a few
lines on what it is, how it saves, a screenshot. The card is written here, beside the module, in
`modules/<dir>/catalog.json`, reviewed with the module, and copied as it is when the module ships. The ship step adds
what it knows itself: `file`, `version`, `size_kib`, `screenshot`, `source` and `untested`.

`tools/check_module.py` checks the card (check "card"); a factory module without one gets a warning, and cannot
ship.

## The maintainer's rule: cards alike

Every card on the page is about the same size, so that the page reads as a grid and no column is left empty beside a
tall card:

- **`description`: 140 to 200 characters**, one line: what it is and the one thing that sets it apart. The page's
  cards have 117 to 193 (median 160). Everything else goes in **`more`** (30 to 600), shown when the card is opened.
- **`save`: 60 to 200 characters**: how the player keeps what they made (median 106 on the page). A module that
  saves by itself says so.
- **`imports`** (a module that takes files): `{label, accept, what, warn}`, `what` 40 to 200 characters.
- **`voices`** up to 90, **`alt`** (the screenshot, for a screen reader: what is on the screen) 15 to 180, **`title`**
  up to 14.

## The fields

| Field | | |
| --- | --- | --- |
| `title`, `module` | needed | `module` is the name the host shows: `module.cfg`'s `name` |
| `by`, `author_url` | `by` needed | who made it; `author_url` an https:// link |
| `license` | needed | the licences, as LICENSING.md would give them |
| `voices` | needed | `"8"`, `"1 (mono), with its sequencer"` |
| `description`, `more` | `description` needed | above |
| `save`, `imports`, `songs` | if it has them | |
| `tags` | needed | 1 to 6 lowercase words; reuse the page's: synth, poly, mono, vintage, sequencer, acid, songs, ... |
| `kind` | needed | analog, digital, keys, ambient, effect, utility or play |
| `accent` | needed | `#rrggbb`: the colour of its screen; not one of a similar module's |
| `alt` | needed | what the screenshot shows |
| `original`, `links` | optional | https:// links: the original, a page, the source |

Write it plainly, in the page's voice: the other cards in fm1-dock's `docs/modules/modules.json` are the pattern.
Example: `modules/acid1/catalog.json`.

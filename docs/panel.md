# The panel: buttons, keys and their LEDs

Every module that takes the panel (`HB_F_PANEL`) uses the LEDs, so the player sees what the panel means now. The
buttons' printed names (FX, SEL, ENV, PLAY ...) say little about what a module does with them: the LEDs say which
ones do something here, which are on, and the keys' LEDs show what is playing. The maintainer asked for this for
every module; the planner plans it, the builder builds it, the reviewer checks it.

## The calls

`H->led(id, on)`: `id` a button (`HB_BTN_FX` ... `HB_BTN_REC`), a note key (`HB_LED_KEY(k)`, k = 0 F3 .. 26 G5), or on
the SMK-37 one of its own buttons (`HB_LED_XBTN(id)`, with `HB_F_XBTN`). `on`: 0 off, 1 lit, 2 the glow (a dim light;
`$FM1_DOCK/firmware/dock/hb_module.h`: "what could be pressed"). A host older than the glow lights it fully, so a
glow must still read sensibly when lit.

## Buttons

- **Off:** the button does nothing on this page, in this mode.
- **Glow:** it does something here: pressing it opens a page, toggles a setting, starts something. The player
  learns the module's panel by looking at it.
- **Lit:** its state is on: PLAY while playing, REC while writing, SEQ (or the button that opened it) while its page
  is shown, a toggle that is on (a mode, a hold, an effect).
- Change them when the page or the state changes, not only at init: a button that means something on one page and
  nothing on the next goes from glow to off.

## Keys

The keys' LEDs show what is happening, in a way the player can read at a glance:

- **What sounds:** the keys of the notes sounding lit (a synth played live, an arpeggio as it steps).
- **A sequence:** the step playing now lit, moving with each step; the steps that hold a note glow; rests and steps
  past the pattern's length off. In step write, the step under the cursor lit.
- **Where the keys choose something** (a pattern, a song, a preset, a drum voice): the keys that choose glow, the
  one chosen lit.
- **Illustrations:** when the keys are free (nothing to choose, nothing to show), a module may draw on them what it
  plays: an LFO's phase as a moving light, an envelope or a level as a bar, the chord held. Never where it hides
  what the keys mean in that mode.

### Sixteen steps: the lower row

For 16 steps (a sequencer's, a drum pattern's, 16 choices), use only the **lower row**, the "white" keys. F3 to G5
has exactly 16, one per step, as a drum machine's step buttons; the upper row (the "black" keys) stays free for
other uses (a function, a page, accent and slide in step write).

| Step | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Key | F3 | G3 | A3 | B3 | C4 | D4 | E4 | F4 | G4 | A4 | B4 | C5 | D5 | E5 | F5 | G5 |
| k | 0 | 2 | 4 | 6 | 7 | 9 | 11 | 12 | 14 | 16 | 18 | 19 | 21 | 23 | 24 | 26 |

```c
static const uint8_t STEP_KEY[16] = {0, 2, 4, 6, 7, 9, 11, 12, 14, 16, 18, 19, 21, 23, 24, 26};
H->led(HB_LED_KEY(STEP_KEY[step]), 1);
```

The same keys select the steps (`HB_EV_KEY_DOWN` with k in `STEP_KEY`). Fewer than 16 (8 patterns, 4 songs): the
first ones of the lower row.

## Rules

- **From the main loop only:** `ui()` or `draw()`, never `render()` or a realtime `midi()` (they run in the audio
  interrupt). `render()` may record what changed (a step number); `draw()` sets the LEDs from it.
- **Only on change:** keep what each LED shows and call `led()` when it differs; at most once per LED per pass.
- **Off at `release()`:** every LED the module lit, so the next module starts from a dark panel.
- **Checked:** the harness writes every LED change to `sim-leds.txt` beside `sim.wav` (`tools/hbsim.py`, and
  `tools/check_module.py`'s run under `build/check/<module>/sim/`); a call from the audio interrupt or out of range
  is a warning in the check. Write a script (`sdk/host/hb_host_sim.c` lists the commands) that plays and pages
  through the module, and quote its LED lines in the pull request: what the player will see.

Copy from: `$FM1_DOCK/modules/eminent/em_module.c` (PLAY, REC and SEQ lit by state).

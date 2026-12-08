# SPDX-License-Identifier: GPL-3.0-only
"""tools/check_module.py's card check (level 6, modules/NAME/catalog.json): the card fm1-dock's module page shows. A
good card passes; each rule of docs/catalog.md fails a card that breaks it. No toolchain, no module. Needs FM1_DOCK
(the check imports fm1-dock's tools).

  python3 -m unittest discover -s tests/check -v"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import check_module as cm  # noqa: E402

GOOD = {"title": "TINY", "module": "TINY", "by": "Someone", "license": "GPL-3.0-only", "voices": "8",
        "description": "A small test synth: one saw per voice and a filter, eight voices, velocity from the keys; it "
                       "exists to show what a card in the module page looks like.",
        "save": "Press SAVE, turn PRESETS to pick a slot (1 to 16), press SAVE again. HOME cancels it.",
        "tags": ["synth", "poly"], "kind": "analog", "accent": "#ffc21a", "alt": "TINY's screen: its four knobs"}


def problems(**change):
    d = dict(GOOD, **change)
    for k in [k for k, v in change.items() if v is None]:
        del d[k]
    return cm.card_problems(d, "TINY")


class Card(unittest.TestCase):
    def test_a_good_card(self):
        self.assertEqual(problems(), [])

    def test_acid1s_card(self):
        d = json.loads((ROOT / "modules/acid1/catalog.json").read_text())
        self.assertEqual(cm.card_problems(d, "ACID1"), [])

    def test_description_length(self):
        self.assertIn("put the rest in `more`", " ".join(problems(description="x" * 201)))
        self.assertTrue(problems(description="Too short."))
        self.assertEqual(problems(description="y" * 140), [])

    def test_save_and_imports_like_the_other_cards(self):
        self.assertTrue(problems(save="SAVE."))
        self.assertTrue(problems(save="z" * 201))
        self.assertTrue(problems(imports={"label": "Import", "accept": ".syx", "what": "x"}))
        self.assertEqual(problems(imports={"label": "Import .syx…", "accept": ".syx",
                                           "what": "DX7 voices: a 32-voice bank or single voices."}), [])

    def test_required_fields(self):
        for k in cm.CARD_NEEDS:
            self.assertIn(f"{k}: missing", problems(**{k: None}))

    def test_fields_the_ship_step_writes_are_refused(self):
        for k in ("file", "version", "screenshot", "untested"):
            self.assertIn("ship step", " ".join(problems(**{k: "x"})))

    def test_the_name_must_be_the_modules(self):
        self.assertTrue(problems(module="OTHER"))

    def test_values(self):
        self.assertTrue(problems(kind="weird"))
        self.assertTrue(problems(accent="yellow"))
        self.assertTrue(problems(tags=["Synth!"]))
        self.assertTrue(problems(tags=[]))
        self.assertTrue(problems(links=[{"label": "x", "url": "http://insecure"}]))
        self.assertTrue(problems(author_url="javascript:alert(1)"))
        self.assertTrue(problems(description="two\nlines " + "x" * 140))

    def test_not_an_object(self):
        self.assertTrue(cm.card_problems([], "TINY"))


if __name__ == "__main__":
    unittest.main()

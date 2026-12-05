# SPDX-License-Identifier: GPL-3.0-only
"""tools/check_module.py's defaults, as CLAUDE.md gives them: JIELI_TOOLCHAIN is ~/.jieli/toolchain when it is not
set (fm1-dock's tools/build.py has no default of its own, and the factory's scheduled job passes it only when it is
set), and a value that is set is kept. Needs FM1_DOCK (the check reads fm1-dock's tools), not the toolchain.

  python3 -m unittest discover -s tests/check -v"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
SHOW = "import os, sys; sys.path.insert(0, sys.argv[1]); import check_module; print(os.environ['JIELI_TOOLCHAIN'])"


def toolchain(**env):
    e = {k: v for k, v in os.environ.items() if k != "JIELI_TOOLCHAIN"}
    e.setdefault("FM1_DOCK", str(Path.home() / "work" / "fm1-dock"))     # found before HOME changes
    e.update(env)
    return subprocess.run([sys.executable, "-c", SHOW, str(TOOLS)], env=e, capture_output=True, text=True,
                          check=True).stdout.strip()


class Toolchain(unittest.TestCase):
    def test_default(self):
        self.assertEqual(toolchain(HOME="/home/x"), "/home/x/.jieli/toolchain")

    def test_kept(self):
        self.assertEqual(toolchain(JIELI_TOOLCHAIN="/opt/jl"), "/opt/jl")


if __name__ == "__main__":
    unittest.main()

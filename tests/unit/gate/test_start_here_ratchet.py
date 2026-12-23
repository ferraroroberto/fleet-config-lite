"""The verification run's start-here-ratchet stage (stdlib unittest, no deps).

Run:  python -m unittest discover -s tests -v

`scripts/start_here_ratchet.py` exits 3 when a page or the README cannot be read as UTF-8,
which `test_structure_ratchet.assert_ratchet_passes` fails as NOT CONFIRMED.
"""

from __future__ import annotations

import tomllib
import unittest

import fleet_ratchets

from tests.unit.gate.test_structure_ratchet import REPO_ROOT, assert_ratchet_passes

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

SCRIPT = _RATCHETS / "start_here_ratchet.py"


class Declaration(unittest.TestCase):
    def test_ratchet_is_declared(self) -> None:
        fleet = tomllib.loads((REPO_ROOT / ".fleet.toml").read_text(encoding="utf-8"))
        self.assertIs(fleet["start_here_ratchet"]["enabled"], True)
        self.assertNotIn("exempt", fleet["start_here_ratchet"])


class RealRepoRatchet(unittest.TestCase):
    def test_both_guide_pages_exist_and_the_readme_links_the_start_page(self) -> None:
        assert_ratchet_passes(self, SCRIPT)


if __name__ == "__main__":
    unittest.main()

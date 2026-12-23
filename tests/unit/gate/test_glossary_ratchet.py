"""The verification run's glossary-ratchet stage (stdlib unittest, no deps).

Run:  python -m unittest discover -s tests -v

`scripts/glossary_ratchet.py` exits 3 when it cannot measure the tree (the fleet glossary
missing, git unusable, a file that cannot be read), which
`test_structure_ratchet.assert_ratchet_passes` fails as NOT CONFIRMED.
"""

from __future__ import annotations

import tomllib
import unittest

import fleet_ratchets

from tests.unit.gate.test_structure_ratchet import REPO_ROOT, assert_ratchet_passes

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

SCRIPT = _RATCHETS / "glossary_ratchet.py"


class Declaration(unittest.TestCase):
    def test_ratchet_is_declared(self) -> None:
        fleet = tomllib.loads((REPO_ROOT / ".fleet.toml").read_text(encoding="utf-8"))
        table = fleet["glossary_ratchet"]
        self.assertIs(table["enabled"], True)
        self.assertTrue((REPO_ROOT / table["baseline"]).is_file())
        for name in ("fleet_glossary",):
            self.assertTrue((REPO_ROOT / fleet["vendored"][name]["dest"]).is_file())


class RealRepoRatchet(unittest.TestCase):
    def test_no_avoided_word_count_rises_beyond_the_baseline(self) -> None:
        assert_ratchet_passes(self, SCRIPT)


if __name__ == "__main__":
    unittest.main()

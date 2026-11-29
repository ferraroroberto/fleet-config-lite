"""The verification run's personal-data-ratchet stage (stdlib unittest, no deps).

Run:  python -m unittest discover -s tests -v

`scripts/personal_data_ratchet.py` exits 3 when it cannot measure the tree (no machine-local
term list, git unusable, a file that cannot be read), which
`test_structure_ratchet.assert_ratchet_passes` fails as NOT CONFIRMED.
"""

from __future__ import annotations

import tomllib
import unittest

from test_structure_ratchet import REPO_ROOT, assert_ratchet_passes

SCRIPT = REPO_ROOT / "scripts" / "personal_data_ratchet.py"
DEFAULT_BASELINE = ".ratchets/personal-data.json"


class Declaration(unittest.TestCase):
    def test_ratchet_is_declared_and_its_scripts_are_vendored(self) -> None:
        fleet = tomllib.loads((REPO_ROOT / ".fleet.toml").read_text(encoding="utf-8"))
        table = fleet["personal_data_ratchet"]
        self.assertIs(table["enabled"], True)
        self.assertTrue((REPO_ROOT / table.get("baseline", DEFAULT_BASELINE)).is_file())
        for name in ("personal_data_ratchet", "ratchet_baseline"):
            entry = fleet["vendored"][name]
            self.assertEqual(entry["dest"], f"scripts/{name}.py")
            self.assertTrue((REPO_ROOT / entry["dest"]).is_file())

    def test_no_rule_or_file_is_left_out(self) -> None:
        """This repo is public: narrowing the scan is a decision a diff to this test must show."""
        fleet = tomllib.loads((REPO_ROOT / ".fleet.toml").read_text(encoding="utf-8"))
        self.assertNotIn("rules", fleet["personal_data_ratchet"])
        self.assertNotIn("exclude", fleet["personal_data_ratchet"])


class RealRepoRatchet(unittest.TestCase):
    def test_no_personal_data_count_rises_beyond_the_baseline(self) -> None:
        assert_ratchet_passes(self, SCRIPT)


if __name__ == "__main__":
    unittest.main()

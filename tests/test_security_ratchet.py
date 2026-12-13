"""The verification run's security-ratchet stage (stdlib unittest, no deps).

Run:  python -m unittest discover -s tests -v

`scripts/security_ratchet.py` runs ruff's bandit codes, Semgrep and pip-audit (semgrep and
pip-audit are isolated tools on `PATH`). It exits 3 when a listed scanner is missing or does
not answer, which `test_structure_ratchet.assert_ratchet_passes` fails as NOT CONFIRMED.
"""

from __future__ import annotations

import tomllib
import unittest

from test_structure_ratchet import REPO_ROOT, assert_ratchet_passes

SCRIPT = REPO_ROOT / "scripts" / "security_ratchet.py"
DEFAULT_BASELINE = ".ratchets/security.json"
# Semgrep and pip-audit take a minute or two and need the network; the bound only turns a
# hung scanner into NOT CONFIRMED.
RUN_TIMEOUT_S = 900


class Declaration(unittest.TestCase):
    def test_ratchet_is_declared_and_its_files_are_vendored(self) -> None:
        fleet = tomllib.loads((REPO_ROOT / ".fleet.toml").read_text(encoding="utf-8"))
        table = fleet["security_ratchet"]
        self.assertIs(table["enabled"], True)
        self.assertTrue((REPO_ROOT / table.get("baseline", DEFAULT_BASELINE)).is_file())
        for name in ("security_ratchet", "security_rules", "ratchet_baseline"):
            entry = fleet["vendored"][name]
            self.assertTrue((REPO_ROOT / entry["dest"]).is_file(), entry["dest"])


class RealRepoRatchet(unittest.TestCase):
    def test_no_new_scanner_finding_beyond_the_baseline(self) -> None:
        assert_ratchet_passes(self, SCRIPT, RUN_TIMEOUT_S)


if __name__ == "__main__":
    unittest.main()

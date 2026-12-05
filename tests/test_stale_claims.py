"""No comment or doc may justify a rule with something this repo no longer has.

Run:  python -m unittest discover -s tests -v

install.ps1 creates this checkout's `.venv`, and the hooks live in
app-launcher-lite, so a "no virtualenv" reason or a reason that points at a
hook here sends the next reader after something that is not true.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RETIRED_CLAIMS = (
    r"\b(?:keeps|has|ships|uses) no (?:virtualenv|venv)\b",
    r"\bfrom a hook\b",
    r"\bhook config above\b",
)


def scanned_files() -> list[Path]:
    files = [REPO / "install.ps1", *REPO.glob("*.md"), *REPO.glob("docs/**/*.md")]
    files += [p for p in REPO.glob("skills/**/*") if p.suffix in (".py", ".md")]
    return files


def prose(path: Path) -> str:
    """The text on one line, comment leaders dropped, so a wrapped claim still matches."""
    text = re.sub(r"(?m)^\s*#+(?:\s*---)?", " ", path.read_text(encoding="utf-8"))
    return " ".join(text.split())


class StaleClaimTests(unittest.TestCase):
    def test_the_facts_behind_the_claims_still_hold(self):
        self.assertIn("-m venv", (REPO / "install.ps1").read_text(encoding="utf-8"))
        self.assertFalse((REPO / "hooks").exists())

    def test_no_file_repeats_a_retired_claim(self):
        hits = [
            f"{path.relative_to(REPO).as_posix()}: {match.group(0)}"
            for path in scanned_files()
            for claim in RETIRED_CLAIMS
            for match in re.finditer(claim, prose(path), re.IGNORECASE)
        ]
        self.assertEqual([], sorted(hits))


if __name__ == "__main__":
    unittest.main()

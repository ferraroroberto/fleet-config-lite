"""install.ps1 writes this machine's fleet paths answer into ~/.fleet (stdlib unittest).

Run:  python -m unittest discover -s tests -v

Each case copies the installer into a temp "repo" and points USERPROFILE (and, where the case
needs it, FLEET_HOME) at temp folders, so nothing outside the temp tree is touched. Windows
only: the installer is PowerShell and the three links are NTFS junctions.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from test_install_skills import NO_WINDOW, POWERSHELL, _ps, _remove_links

REPO = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "win32" and Path(POWERSHELL).exists(), "Windows PowerShell installer")
class InstallFleetPathsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name).resolve()
        self.addCleanup(self._td.cleanup)
        self.addCleanup(_remove_links, self.root)
        self.repo = self.root / "lite"
        (self.repo / ".venv").mkdir(parents=True)
        shutil.copy2(REPO / "install.ps1", self.repo / "install.ps1")
        (self.repo / "docs").mkdir()
        shutil.copy2(REPO / "docs" / "global-instructions.md", self.repo / "docs" / "global-instructions.md")
        (self.repo / "skills").mkdir()
        self.profile = self.root / "profile"
        (self.profile / ".copilot").mkdir(parents=True)
        self.fleet = self.profile / ".fleet"

    def install(self, *extra: str, fleet_home: Path | None = None) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != "FLEET_HOME"}
        env.update(COPILOT_HOME=str(self.profile / ".copilot"), USERPROFILE=str(self.profile))
        if fleet_home is not None:
            env["FLEET_HOME"] = str(fleet_home)
        return subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(self.repo / "install.ps1"), "-SkipVenv", "-SkipChecklist", *extra],
                              capture_output=True, text=True, timeout=180, env=env, creationflags=NO_WINDOW)

    def ok_install(self, *extra: str, fleet_home: Path | None = None) -> subprocess.CompletedProcess:
        proc = self.install(*extra, fleet_home=fleet_home)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def junction(self, link: Path, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        made = _ps(f"New-Item -ItemType Junction -Path '{link}' -Target '{target}' | Out-Null")
        self.assertEqual(made.returncode, 0, made.stderr)

    def write_toml(self, kind: str, config_home: Path) -> bytes:
        """Another tree's answer, in the shape the full installer writes it."""
        self.fleet.mkdir(parents=True, exist_ok=True)
        text = (f'version = 1\nconfig_kind = "{kind}"\nconfig_home = "{str(config_home).replace(chr(92), chr(92) * 2)}"\n'
                f'fleet_root = "{str(self.root).replace(chr(92), chr(92) * 2)}"\n')
        (self.fleet / "fleet.toml").write_text(text, encoding="utf-8")
        return (self.fleet / "fleet.toml").read_bytes()

    def read_toml(self, fleet: Path | None = None) -> dict:
        return tomllib.loads(((fleet or self.fleet) / "fleet.toml").read_text(encoding="utf-8"))

    def assertLinked(self, name: str, target: Path, fleet: Path | None = None) -> None:
        link = (fleet or self.fleet) / name
        self.assertTrue(link.is_junction(), f"{name} is not a junction")
        self.assertEqual(link.resolve(), target.resolve())

    def test_a_free_home_gets_the_lite_answer_and_three_junctions(self) -> None:
        proc = self.ok_install()
        data = self.read_toml()
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["config_kind"], "fleet-config-lite")
        self.assertEqual(Path(data["config_home"]), self.repo)
        self.assertEqual(Path(data["fleet_root"]), self.root)
        self.assertTrue(data["written_by"])
        self.assertRegex(data["written_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertLinked("config", self.repo)
        self.assertLinked("venv", self.repo / ".venv")
        self.assertLinked("root", self.root)
        self.assertIn("[ok] fleet paths written (fleet-config-lite)", proc.stdout)

    def test_a_rerun_keeps_the_links_and_says_so(self) -> None:
        self.ok_install()
        proc = self.ok_install()
        for name in ("config", "venv", "root"):
            self.assertIn(f"[ok] fleet link {name} already points here", proc.stdout)
        self.assertLinked("root", self.root)

    def test_fleet_home_redirects_the_whole_answer(self) -> None:
        elsewhere = self.root / "scratch-fleet"
        self.ok_install(fleet_home=elsewhere)
        self.assertEqual(self.read_toml(elsewhere)["config_kind"], "fleet-config-lite")
        self.assertLinked("config", self.repo, elsewhere)
        self.assertFalse(self.fleet.exists())

    def test_fleet_root_names_the_folder_holding_the_repos(self) -> None:
        repos = self.root / "repos"
        repos.mkdir()
        self.ok_install("-FleetRoot", str(repos))
        self.assertEqual(Path(self.read_toml()["fleet_root"]), repos)
        self.assertLinked("root", repos)

    def test_a_fleet_root_that_does_not_exist_stops_before_anything_is_written(self) -> None:
        proc = self.install("-FleetRoot", str(self.root / "nowhere"))
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(self.fleet.exists())
        self.assertFalse((self.profile / ".copilot" / "copilot-instructions.md").exists())

    def test_a_home_owned_by_the_full_config_is_left_untouched_and_reported(self) -> None:
        full = self.root / "full-config"
        full.mkdir()
        before = self.write_toml("fleet-config", full)
        proc = self.ok_install()
        self.assertEqual((self.fleet / "fleet.toml").read_bytes(), before)
        self.assertEqual(sorted(p.name for p in self.fleet.iterdir()), ["fleet.toml"])
        self.assertIn("[skip] fleet paths left untouched", proc.stdout)
        self.assertIn("owned by another config tree (fleet-config ->", proc.stdout)

    def test_a_home_owned_by_another_clone_that_still_exists_is_left_untouched(self) -> None:
        other = self.root / "other-lite"
        other.mkdir()
        before = self.write_toml("fleet-config-lite", other)
        proc = self.ok_install()
        self.assertEqual((self.fleet / "fleet.toml").read_bytes(), before)
        self.assertIn("owned by another config tree (fleet-config-lite ->", proc.stdout)

    def test_a_home_whose_lite_owner_moved_away_is_taken_over(self) -> None:
        self.write_toml("fleet-config-lite", self.root / "old-place-that-is-gone")
        proc = self.ok_install()
        self.assertEqual(Path(self.read_toml()["config_home"]), self.repo)
        self.assertIn("taking over from a moved checkout", proc.stdout)
        self.assertLinked("config", self.repo)

    def test_a_vanished_full_config_is_not_taken_over(self) -> None:
        before = self.write_toml("fleet-config", self.root / "full-config-that-is-gone")
        self.ok_install()
        self.assertEqual((self.fleet / "fleet.toml").read_bytes(), before)

    def test_a_folder_with_files_and_no_answer_is_left_untouched(self) -> None:
        self.fleet.mkdir()
        (self.fleet / "notes.txt").write_text("not ours", encoding="utf-8")
        proc = self.ok_install()
        self.assertFalse((self.fleet / "fleet.toml").exists())
        self.assertIn("holds files but no fleet.toml", proc.stdout)

    def test_an_empty_folder_is_filled(self) -> None:
        self.fleet.mkdir()
        self.ok_install()
        self.assertEqual(self.read_toml()["config_kind"], "fleet-config-lite")

    def test_a_home_that_is_a_link_into_another_tree_is_never_written_through(self) -> None:
        other = self.root / "full-fleet-home"
        self.junction(self.fleet, other)
        proc = self.ok_install()
        self.assertEqual(list(other.iterdir()), [])
        self.assertIn("is a link into another tree", proc.stdout)

    def test_a_shared_machine_writes_no_answer(self) -> None:
        self.junction(self.profile / ".agents" / "skills", self.root / "full-fleet" / "skills")
        proc = self.ok_install()
        self.assertFalse(self.fleet.exists())
        self.assertIn("[skip] fleet paths not written on a shared machine", proc.stdout)

    def test_a_missing_venv_is_reported_and_the_other_links_are_still_made(self) -> None:
        (self.repo / ".venv").rmdir()
        proc = self.ok_install()
        self.assertIn("[missing] fleet link venv not made", proc.stdout)
        self.assertFalse((self.fleet / "venv").exists())
        self.assertLinked("config", self.repo)
        self.assertLinked("root", self.root)

    def test_a_real_folder_under_a_link_name_is_never_replaced(self) -> None:
        self.write_toml("fleet-config-lite", self.repo)
        (self.fleet / "root").mkdir()
        (self.fleet / "root" / "keep.txt").write_text("keep", encoding="utf-8")
        proc = self.ok_install()
        self.assertIn("[skip] fleet link root exists and is not a junction", proc.stdout)
        self.assertEqual((self.fleet / "root" / "keep.txt").read_text(encoding="utf-8"), "keep")

    def test_a_link_pointing_elsewhere_is_repointed(self) -> None:
        self.junction(self.fleet / "root", self.root / "stale-root")
        self.write_toml("fleet-config-lite", self.repo)
        self.ok_install()
        self.assertLinked("root", self.root)

    def test_a_checkout_path_with_a_quote_and_backslashes_round_trips(self) -> None:
        odd = self.root / "o'brien clone"
        shutil.move(str(self.repo), str(odd))
        self.repo = odd
        self.ok_install()
        self.assertEqual(Path(self.read_toml()["config_home"]), odd)


if __name__ == "__main__":
    unittest.main()

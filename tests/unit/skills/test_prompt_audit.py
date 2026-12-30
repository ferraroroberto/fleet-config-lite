"""Hermetic tests for skills/prompt-audit/audit.py (stdlib unittest).

Run:  python -m unittest discover -s tests -v

No network and no gh/glab: the one subprocess seam (`_run`) is stubbed wherever a
CLI would be spawned. The private-tool tests run the fleet-config checkout beside
this repo in a second interpreter. They skip only where no such checkout exists; a
checkout whose functions cannot be loaded fails them. A vendored rule-set that differs from
that checkout's is reported as a warning and fails nothing.
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import warnings
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = REPO_ROOT / "skills" / "prompt-audit"
# Looked up beside this repo (a worktree of it sits there too), so no machine path is named.
PRIVATE_CHECKOUT = REPO_ROOT.parent / "fleet-config"

# Runs in its own interpreter: the private tool imports flat modules (git_run, ...) under
# names that lite's skills/_lib already holds in this process's sys.modules.
PRIVATE_PROBE = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import prompt_audit
from audit_ledger.records import has_marker, title_matches
ask = json.load(sys.stdin)
print(json.dumps({
    "ledger": prompt_audit.parse_ledger(ask["body"]),
    "marker": has_marker(ask["body"], ask["kind"]),
    "title": title_matches(ask["title"], ask["kind"]),
    "rubric_of_lite_rules": prompt_audit.rules_rubric(Path(ask["rules"]).read_bytes()),
    "own_rubric": prompt_audit.rules_rubric(),
}))
"""


class VendoredBehind(UserWarning):
    """A vendored file differs from the private checkout's: reported, never a failure."""


def _lf(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(SKILL_DIR))  # audit.py imports its sibling audit_lint.py, as it does when run by path
pa = _load("lite_prompt_audit", SKILL_DIR / "audit.py")
RULES = pa.parse_rules(pa.RULES_MD.read_text(encoding="utf-8"))
AUD = pa.load_toml()["audiences"]


def plan_line(key: str, action: str = "scan", sha: str = "aaaaaaaaaaaa") -> str:
    return f"PLAN={key}|action={action}|reason=new|sha={sha}"


class StubRunner:
    """Records every argv passed to `_run` and answers with canned output."""

    def __init__(self, stdout: str = "[]", returncode: int = 0):
        self.calls: list[list[str]] = []
        self.stdout, self.returncode = stdout, returncode

    def __call__(self, cmd, cwd=None, timeout=120):
        self.calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, self.returncode, stdout=self.stdout, stderr="")


class StubbedRunnerCase(unittest.TestCase):
    def stub(self, runner: StubRunner) -> StubRunner:
        original = pa._run
        pa._run = runner
        self.addCleanup(setattr, pa, "_run", original)
        return runner


class CapTests(unittest.TestCase):
    def _entries(self, repos: list[str]) -> list:
        return [pa.Entry(key=f"{r}/CLAUDE.md", path=Path(r), repo=r, kind="claude-md", data=b"x") for r in repos]

    def test_caps_are_the_documented_values(self):
        self.assertEqual(pa.MAX_REPOS_PER_RUN, 2)
        self.assertEqual(pa.MAX_FINDINGS_PER_FILE, 5)

    def test_auto_selection_takes_at_most_two_repos_and_defers_the_rest(self):
        entries = self._entries(["a", "b", "c", "d"])
        plan = {e.key: ("scan", "new") for e in entries}
        plan["a/CLAUDE.md"] = ("skip", "unchanged")
        chosen, deferred = pa.select_repos(entries, plan)
        self.assertEqual(chosen, ["b", "c"])
        self.assertEqual(deferred, {"d": 1})

    def test_explicit_request_over_the_cap_is_refused(self):
        entries = self._entries(["a", "b", "c"])
        plan = {e.key: ("scan", "new") for e in entries}
        with self.assertRaises(pa.CapError):
            pa.select_repos(entries, plan, requested=["a", "b", "c"])
        self.assertEqual(pa.select_repos(entries, plan, requested=["c", "c"])[0], ["c"])

    def test_digest_and_ledger_refuse_a_run_over_the_repo_cap(self):
        run = {"scan_ran": True, "plan": [plan_line(f"{r}/CLAUDE.md") for r in "abc"], "judgments": {}}
        with self.assertRaises(pa.CapError):
            pa.render_digest(run, RULES)
        with self.assertRaises(pa.CapError):
            pa.partition_run(run)

    def test_findings_per_file_capped_violations_first(self):
        findings = ([{"rule": "R-13", "verdict": "consider", "line": i} for i in range(1, 5)]
                    + [{"rule": "R-03", "verdict": "violation", "line": 40 + i} for i in range(3)]
                    + [{"rule": "R-18", "verdict": "unmeasured", "line": None}])
        kept, dropped = pa.cap_findings(findings)
        self.assertEqual(len(kept), 5)
        self.assertEqual(dropped, 2)
        self.assertEqual([f["verdict"] for f in kept[:3]], ["violation"] * 3)

        run = {"date": "2026-09-13", "scan_ran": True, "plan": [plan_line("a/CLAUDE.md")],
               "judgments": {"a/CLAUDE.md": findings}}
        parts = pa.partition_run(run)
        self.assertEqual(len(parts["findings"]), 5)
        self.assertEqual(parts["capped"], {"a/CLAUDE.md": 2})
        body, status = pa.render_digest(run, RULES)
        self.assertIn("Held back by the 5-findings-per-file cap", body)
        self.assertEqual(status, "partial")  # the unmeasured rule is never folded into complete

    def test_no_scheduler_or_notification_surface(self):
        self.assertFalse((SKILL_DIR / "run-weekly.bat").exists())
        skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("serially", skill)
        self.assertNotRegex(skill.lower(), r"telegram|slack")


class LedgerTests(unittest.TestCase):
    FILES = {"repo-a/CLAUDE.md": "0123456789ab", "home/skills/x/SKILL.md": "ba9876543210"}

    def _body(self) -> str:
        rubric = pa.rules_rubric()
        body = pa.render_ledger_body(self.FILES, rubric, "2026-09-13", pa.load_toml()["sources"])
        return pa.ensure_marker(body, pa.KIND)

    def test_render_parse_roundtrip_and_identity(self):
        body = self._body()
        self.assertEqual(pa.parse_ledger(body),
                         {"rubric": pa.rules_rubric(), "run_at": "2026-09-13", "files": self.FILES})
        self.assertTrue(body.startswith("<!-- audit-managed: kind=prompt-audit -->\n"))
        self.assertEqual(pa.pick_ledger([{"number": 8, "title": "prompt-audit ledger", "body": ""},
                                         {"number": 5, "title": "x", "body": body},
                                         {"number": 3, "title": "codebase-audit ledger", "body": ""}]), (5, [8]))

    def test_plan_skips_only_under_the_same_rubric(self):
        ledger = pa.parse_ledger(self._body())
        current = {"repo-a/CLAUDE.md": "0123456789ab", "repo-a/AGENTS.md": "ffffffffffff", "repo-a/x.md": "unmeasured"}
        plan = pa.plan_scan(current, ledger, pa.rules_rubric())
        self.assertEqual(plan["repo-a/CLAUDE.md"], ("skip", "unchanged"))
        self.assertEqual(plan["repo-a/AGENTS.md"], ("scan", "new"))
        self.assertEqual(plan["repo-a/x.md"], ("unmeasured", "unreadable"))
        self.assertEqual(pa.plan_scan(current, ledger, "other")["repo-a/CLAUDE.md"], ("scan", "rubric-changed"))


class PrivateToolTests(unittest.TestCase):
    def ask_private_tool(self) -> tuple[str, dict]:
        """(a lite-written ledger body, what the private tool makes of it)."""
        if not PRIVATE_CHECKOUT.is_dir():
            self.skipTest(f"no private fleet-config checkout found at {PRIVATE_CHECKOUT}")
        body = LedgerTests()._body()
        ask = {"body": body, "kind": pa.KIND, "title": pa.TITLE, "rules": str(pa.RULES_MD)}
        tool = PRIVATE_CHECKOUT / ".claude" / "skills" / "prompt-audit"
        # -B: a test run must not leave bytecode in the other checkout.
        done = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", PRIVATE_PROBE, str(tool)],
                              input=json.dumps(ask), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60, creationflags=pa.NO_WINDOW)
        if done.returncode != 0:
            self.fail(f"private checkout at {PRIVATE_CHECKOUT} is present but its ledger functions "
                      f"could not be run: {done.stderr.strip()[-1500:]}")
        return body, json.loads(done.stdout)

    def test_private_tool_reads_a_lite_written_ledger_unchanged(self):
        body, private = self.ask_private_tool()
        self.assertEqual(private["ledger"], pa.parse_ledger(body))
        self.assertEqual(private["ledger"]["files"], LedgerTests.FILES)
        self.assertTrue(private["marker"])
        self.assertTrue(private["title"])
        self.assertEqual(private["rubric_of_lite_rules"], pa.rules_rubric())

    # The source moves on its own schedule, so a difference is reported and the gate stays green.
    def test_vendored_rule_set_matches_the_private_one(self):
        _, private = self.ask_private_tool()
        differs = [] if private["own_rubric"] == pa.rules_rubric() else [pa.RULES_MD.name]
        theirs = PRIVATE_CHECKOUT / ".claude" / "skills" / "prompt-audit" / pa.SOURCES_TOML.name
        if _lf(theirs) != _lf(pa.SOURCES_TOML):
            differs.append(pa.SOURCES_TOML.name)
        if differs:
            warnings.warn(f"vendored {' and '.join(differs)} differ from {PRIVATE_CHECKOUT.name}'s: re-vendor "
                          "them (README, Port provenance), or update that checkout if it is the older one",
                          VendoredBehind)


class PrivateCheckoutTests(unittest.TestCase):
    """The compatibility test itself, pointed at checkouts built for each case."""

    def run_against(self, checkout: Path,
                    name: str = "test_private_tool_reads_a_lite_written_ledger_unchanged") -> unittest.TestResult:
        module = sys.modules[__name__]
        self.addCleanup(setattr, module, "PRIVATE_CHECKOUT", module.PRIVATE_CHECKOUT)
        module.PRIVATE_CHECKOUT = checkout
        result = unittest.TestResult()
        PrivateToolTests(name).run(result)
        return result

    def compare_with(self, rubric: str, sources: bytes) -> tuple[unittest.TestResult, list[str]]:
        """Run the comparison against a stand-in checkout; returns (result, behind warnings)."""
        with tempfile.TemporaryDirectory() as td:
            tool = Path(td) / ".claude" / "skills" / "prompt-audit"
            for package in ("prompt_audit", "audit_ledger"):
                (tool / package).mkdir(parents=True)
                (tool / package / "__init__.py").write_text("", encoding="utf-8")
            (tool / "prompt_audit" / "__init__.py").write_text(
                f"def parse_ledger(body): return {{}}\n"
                f"def rules_rubric(data=None): return {rubric!r}\n", encoding="utf-8")
            (tool / "audit_ledger" / "records.py").write_text(
                "def has_marker(body, kind): return True\ndef title_matches(title, kind): return True\n",
                encoding="utf-8")
            (tool / "sources.toml").write_bytes(sources)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                result = self.run_against(Path(td), "test_vendored_rule_set_matches_the_private_one")
        return result, [str(w.message) for w in caught if w.category is VendoredBehind]

    def test_a_behind_rule_set_is_a_warning_not_a_failure(self):
        result, messages = self.compare_with("0" * 64, b"other = 1\n")
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertEqual(len(messages), 1)
        self.assertIn("rules.md and sources.toml differ", messages[0])

    def test_a_matching_rule_set_warns_nothing(self):
        result, messages = self.compare_with(pa.rules_rubric(), pa.SOURCES_TOML.read_bytes())
        self.assertEqual((result.wasSuccessful(), result.testsRun, result.skipped, messages), (True, 1, [], []))

    def test_no_checkout_skips_and_says_so(self):
        with tempfile.TemporaryDirectory() as td:
            result = self.run_against(Path(td) / "fleet-config")
        self.assertEqual((len(result.skipped), result.failures, result.errors), (1, [], []))
        self.assertIn("no private fleet-config checkout found", result.skipped[0][1])

    def test_checkout_without_the_ledger_functions_fails(self):
        with tempfile.TemporaryDirectory() as td:
            package = Path(td) / ".claude" / "skills" / "prompt-audit" / "prompt_audit"
            package.mkdir(parents=True)
            (package / "__init__.py").write_text("", encoding="utf-8")
            result = self.run_against(Path(td))
        self.assertEqual((len(result.failures), result.skipped, result.errors), (1, [], []))
        self.assertIn("could not be run", result.failures[0][1])


class HostTests(StubbedRunnerCase):
    def test_detection_from_origin_urls(self):
        cases = {
            "https://github.com/o/r.git": ("github", "gh", "o/r"),
            "git@github.com:o/r.git": ("github", "gh", "o/r"),
            "https://gitlab.com/example-group/example-repo.git": ("gitlab", "glab", "example-group/example-repo"),
            "git@gitlab.example.com:grp/sub/proj.git": ("gitlab", "glab", "grp/sub/proj"),
        }
        for url, (host, cli, repo) in cases.items():
            self.assertEqual((pa.detect_host(url), pa.cli_for(pa.detect_host(url)), pa.parse_owner_repo(url)),
                             (host, cli, repo), url)

    def test_resolve_repo_reads_origin(self):
        calls: list[list[str]] = []

        def fake_git(args, *, timeout=None):
            calls.append(list(args))
            return subprocess.CompletedProcess(
                args, 0, stdout="https://gitlab.com/example-group/example-repo.git\n", stderr="")

        original = pa.run_git
        pa.run_git = fake_git
        self.addCleanup(setattr, pa, "run_git", original)
        self.assertEqual(pa.resolve_repo(Path(".")), ("gitlab", "example-group/example-repo"))
        self.assertEqual(calls[0], ["-C", ".", "remote", "get-url", "origin"])

    def test_gitlab_origin_drives_glab(self):
        runner = self.stub(StubRunner(stdout='[{"iid": 4, "title": "prompt-audit ledger", "description": "", "state": "opened"}]'))
        ledger = pa.read_ledger("gitlab", "example-group/example-repo")
        self.assertEqual(ledger["number"], 4)
        self.assertEqual(runner.calls[0][0], "glab")
        self.assertIn("--output", runner.calls[0])

        runner.calls.clear()
        runner.stdout = "https://gitlab.com/example-group/example-repo/-/issues/9"
        pa.upsert_ledger("gitlab", "example-group/example-repo", None, "body", dry_run=False)
        self.assertTrue(all(c[0] == "glab" for c in runner.calls))
        self.assertTrue(any(c[1:3] == ["issue", "create"] and "--description-file" in c for c in runner.calls))

    def test_github_origin_drives_gh(self):
        runner = self.stub(StubRunner(stdout="[]"))
        pa.read_ledger("github", "o/r")
        self.assertEqual(runner.calls[0][0], "gh")

    def test_dry_run_spawns_no_write(self):
        runner = self.stub(StubRunner(stdout="[]"))
        out = io.StringIO()
        with redirect_stdout(out):
            pa.upsert_ledger("gitlab", "example-group/example-repo", None, "body", dry_run=True)
            pa._write("gitlab", pa.comment_args("gitlab", "g/r", 4, "digest.md"), dry_run=True)
        self.assertEqual(runner.calls, [])
        argvs = [l for l in out.getvalue().splitlines() if l.startswith("ARGV=")]
        self.assertTrue(argvs and all(l.startswith("ARGV=glab ") for l in argvs), argvs)

    def test_unreadable_ledger_is_reported_not_empty_success(self):
        self.stub(StubRunner(stdout="", returncode=1))
        ledger = pa.read_ledger("gitlab", "g/r")
        self.assertIsNone(ledger["number"])
        self.assertTrue(ledger["error"])


class FreshnessAndDigestTests(unittest.TestCase):
    CFG = {"marker_kind": "none", "baseline_sha": "abc", "baseline_marker": ""}

    def test_unfetched_source_is_never_unchanged(self):
        for data in (None, b""):
            self.assertEqual(pa.diff_source(self.CFG, data)["verdict"], "not-checked")
        self.assertEqual(pa.diff_source({**self.CFG, "baseline_sha": pa.sha12(b"x")}, b"x")["verdict"], "unchanged")

    def test_not_checked_digest_says_not_checked(self):
        run = {"date": "2026-09-13", "scan_ran": True, "plan": [],
               "sources": ["VERDICT=not-checked|id=s1|sha=unmeasured|marker=unmeasured|reason=fetch failed"]}
        body, status = pa.render_digest(run, RULES)
        self.assertIn("`guides=not-checked`", body)
        self.assertIn("unchanged 0", body)
        self.assertEqual(status, "complete")

    def test_stamp_line_present_and_ascii(self):
        for scan_ran, dry, expect in ((True, False, "posted"), (True, True, "dry-run"), (False, False, "not-run")):
            run = {"date": "2026-09-13", "scan_ran": scan_ran, "dry_run": dry, "plan": [plan_line("a/CLAUDE.md")],
                   "judgments": {"a/CLAUDE.md": []},
                   "sources": ["VERDICT=changed|id=s1|sha=x|marker=none|reason=sha moved"]}
            body, status = pa.render_digest(run, RULES)
            stamp = body.splitlines()[1]
            self.assertRegex(stamp, rf"^<!-- prompt-audit-digest run=2026-09-13 status={status} scan={expect} "
                                    r"update-issue=none -->$")
            self.assertTrue(stamp.isascii())

    def test_unjudged_planned_file_is_unmeasured(self):
        run = {"date": "d", "scan_ran": True, "plan": [plan_line("a/CLAUDE.md"), plan_line("a/AGENTS.md")],
               "judgments": {"a/CLAUDE.md": []}}
        parts = pa.partition_run(run)
        self.assertEqual(parts["unmeasured"], ["a/AGENTS.md"])
        self.assertEqual(set(parts["recorded"]), {"a/CLAUDE.md"})
        self.assertEqual(pa.render_digest(run, RULES)[1], "partial")


class InventoryAndLintTests(unittest.TestCase):
    def test_siblings_exclude_worktrees_and_non_repos(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for name in ("home", "repo-a", "repo-a-wt-3", "linked"):
                (root / name).mkdir()
            for name in ("home", "repo-a", "repo-a-wt-3"):
                (root / name / ".git").mkdir()
            (root / "linked" / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
            (root / "plain").mkdir()
            self.assertEqual(sorted(pa.fleet_repos(root / "home", root)), ["home", "repo-a"])

            (root / "home" / "docs").mkdir()
            (root / "home" / "docs" / "global-instructions.md").write_text("# G\n\nKeep it small.\n", encoding="utf-8")
            (root / "home" / "skills" / "s").mkdir(parents=True)
            (root / "home" / "skills" / "s" / "SKILL.md").write_text("---\nname: s\ndescription: Does x.\n---\n", encoding="utf-8")
            (root / "repo-a" / ".github").mkdir()
            (root / "repo-a" / ".github" / "copilot-instructions.md").write_text("x\n", encoding="utf-8")
            (root / "repo-a" / "CLAUDE.md").write_text("x\n", encoding="utf-8")
            keys = [e.key for e in pa.inventory(pa.fleet_repos(root / "home", root), AUD, "home")]
            self.assertEqual(keys[0], "home/docs/global-instructions.md")
            self.assertEqual(set(keys), {"home/docs/global-instructions.md", "home/skills/s/SKILL.md",
                                         "repo-a/CLAUDE.md", "repo-a/.github/copilot-instructions.md"})

    def test_the_fleet_root_comes_from_the_resolver_not_the_home_folder(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            elsewhere = root / "elsewhere"
            for path in (root / "repos" / "repo-a", elsewhere / "home"):
                (path / ".git").mkdir(parents=True)
            fleet_home = root / "fleet-home"
            fleet_home.mkdir()
            env = {"FLEET_HOME": str(fleet_home), "FLEET_ROOT": str(root / "repos")}
            with mock.patch.dict("os.environ", env):
                self.assertEqual(sorted(pa.fleet_repos(elsewhere / "home")), ["home", "repo-a"])

    def test_an_unknown_fleet_root_audits_the_home_repo_alone(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "home" / ".git").mkdir(parents=True)
            (root / "repo-a" / ".git").mkdir(parents=True)
            env = {"FLEET_HOME": str(root / "no-fleet-home"), "FLEET_ROOT": str(root / "no-such-folder")}
            with mock.patch.dict("os.environ", env), self.assertLogs("prompt-audit", "WARNING") as logs:
                self.assertEqual(sorted(pa.fleet_repos(root / "home")), ["home"])
            self.assertIn("fleet root unknown", logs.output[0])

    def test_lint_counts_and_caps(self):
        text = "# T\n\nYou MUST run it.\nPlease double-check your work.\n```\nNEVER inside a fence\n```\n"
        entry = pa.Entry(key="r/AGENTS.md", path=Path("x"), repo="r", kind="agents-md", data=text.encode())
        res = pa.lint_entry(entry, RULES, AUD)
        self.assertEqual(res.counts().get("R-01"), 1)  # the fenced NEVER is not linted
        self.assertEqual(next(h.cap for h in res.hits if h.rule == "R-01"), "consider")
        self.assertEqual(next(h.cap for h in res.hits if h.rule == "R-03"), "violation")


class PortedRuleTests(unittest.TestCase):
    @staticmethod
    def lint(text: str, kind: str = "skill", **extra):
        entry = pa.Entry(key="r/s/SKILL.md", path=Path("x"), repo="r", kind=kind, data=text.encode(), **extra)
        return pa.lint_entry(entry, RULES, AUD)

    def test_line_detectors(self):
        res = self.lint("Show your work.\nMinimize tool calls.\nAnswer directly without deliberating.\n", "claude-md")
        self.assertEqual([(h.line, h.rule, h.count) for h in res.hits if h.rule in ("R-08", "R-30", "R-45")],
                         [(1, "R-30", 1), (2, "R-45", 1), (3, "R-08", 1)])

    def test_skill_frontmatter(self):
        bad = self.lint('---\nname: Bad_Name\ndescription: Does <thing> well.\n---\n')
        self.assertEqual([h.rule for h in bad.hits], ["R-15", "R-15"])
        folded = self.lint("---\nname: ok\ndescription: >\n  Does a thing.\n---\n")
        self.assertEqual(folded.desc_words, "unmeasured")

    def test_backslash_paths_cap_by_kind_and_skip_fences(self):
        res = self.lint("---\nname: s\ndescription: Does x.\n---\nRun `scripts\\x.py`.\n"
                        "See `E:\\<root>\\y`.\n```\nscripts\\fenced.py\n```\n")
        self.assertEqual([(h.line, h.cap) for h in res.hits if h.rule == "R-36"], [(5, "violation"), (6, "consider")])

    def test_bare_tool_name_and_long_workflow(self):
        steps = "".join(f"### {n}. Step\n" for n in range(1, 7))
        entry = pa.Entry(key="r/s/SKILL.md", path=Path("x"), repo="r", kind="skill",
                         data=f"---\nname: s\ndescription: Does x.\n---\nCall `find`.\n{steps}".encode())
        vocab = pa.mcp_vocabulary(["use mcp__srv__find here"])
        res = pa.lint_entry(entry, RULES, AUD, vocab)
        self.assertEqual({h.rule for h in res.hits}, {"R-37", "R-39"})

    def test_referenced_docs_are_inventoried_and_linted(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "home"
            skill = repo / "skills" / "s"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: s\ndescription: Does x.\n---\nRead [the guide](guide.md). Run `go.py`.\n",
                encoding="utf-8")
            (skill / "guide.md").write_text("See [more](leaf.md).\n" + "line\n" * 120, encoding="utf-8")
            (skill / "leaf.md").write_text("leaf\n", encoding="utf-8")
            (skill / "go.py").write_text("import json\nimport somepkg\n", encoding="utf-8")
            entries = {e.key: e for e in pa.inventory({"home": repo}, AUD, "home")}
            self.assertEqual(sorted(entries), ["home/skills/s/SKILL.md", "home/skills/s/guide.md"])
            guide = pa.lint_entry(entries["home/skills/s/guide.md"], RULES, AUD)
            self.assertEqual((entries["home/skills/s/guide.md"].kind, [h.rule for h in guide.hits]),
                             ("skill-ref", ["R-35"]))
            found = pa.lint_entry(entries["home/skills/s/SKILL.md"], RULES, AUD)
            self.assertEqual([h.rule for h in found.hits], ["R-34", "R-43"])

    def test_unmeasurable_rules_are_reported_never_compliant(self):
        self.assertEqual(list(pa.unmeasurable_rules(RULES)), ["R-44"])
        future = pa.parse_rules("### R-98 New lint   tags: [shared] [file: any]\nDetect: lint - x\n"
                                "### R-99 New scope   tags: [shared] [file: agent-def]\nDetect: judgment - y\n")
        self.assertEqual(list(pa.unmeasurable_rules(future)), ["R-98", "R-99"])
        run = {"date": "d", "scan_ran": True, "plan": [plan_line("a/CLAUDE.md")], "judgments": {"a/CLAUDE.md": []}}
        self.assertIn("(unmeasured, not compliant):** R-44 ", pa.render_digest(run, RULES)[0])


class ContractTests(unittest.TestCase):
    VENDOR_WORDS = re.compile(r"anthropic|openai|claude|codex|gpt|opus|sonnet|haiku|fable|mythos|astra|gemini|copilot", re.I)
    FILE_CONVENTIONS = re.compile(r"global-CLAUDE\.md|CLAUDE\.md|\.claude/|\.claude\b|claude-md|copilot-instructions\.md")

    def test_rule_set_and_sources_are_present_and_parse(self):
        # A retired number is never reused, so the gaps are listed here and nothing else may be missing.
        retired = {"R-29", "R-32", "R-33"}
        self.assertEqual(list(RULES), [r for r in (f"R-{n:02d}" for n in range(1, 49)) if r not in retired])
        # Build both variants from LF-normalised bytes: an autocrlf=true checkout already has CRLF on disk.
        lf = pa.RULES_MD.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(pa.rules_rubric(lf.replace(b"\n", b"\r\n")), pa.rules_rubric(lf))
        self.assertEqual(pa.rules_rubric(), pa.rules_rubric(lf))
        self.assertTrue(pa.load_toml()["sources"])

    def test_skill_and_helper_name_no_vendor_or_model(self):
        for name in ("SKILL.md", "audit.py", "audit_lint.py", "audit_refs.py"):
            lines = (SKILL_DIR / name).read_text(encoding="utf-8").splitlines()
            hits = [l for l in lines if self.VENDOR_WORDS.search(self.FILE_CONVENTIONS.sub("", l))]
            self.assertEqual(hits, [], name)

    def test_helper_reaches_only_the_shared_lib_modules_it_names(self):
        src = (SKILL_DIR / "audit.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"(?m)^\s*(?:from|import)\s+(?:_lib|audit_issue)\b")
        self.assertEqual(sorted(re.findall(r"(?m)^from (git_run|issue_host|no_window) import", src)),
                         ["git_run", "issue_host", "no_window"])
        self.assertEqual(re.findall(r"(?m)^[ \t]*sys\.path\.insert\(.*", src),
                         ['sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "_lib"))'])
        self.assertTrue((SKILL_DIR.parent / "_lib" / "issue_host.py").is_file())
        self.assertEqual(src.count("subprocess.run("), 1)
        self.assertIn("creationflags=NO_WINDOW", src)


if __name__ == "__main__":
    unittest.main()

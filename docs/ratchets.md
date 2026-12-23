# Ratchets

Per-ratchet specifics for the fifteen baseline-and-ratchet quality gates of the pinned `fleet-ratchets` package
listed in the root [README.md](../README.md)'s "The ratchets" table. The
mechanics shared by all fifteen — vendoring, the never-shrinks-except-by-review
baseline, exit 3 always failing as NOT CONFIRMED — are stated once there; this
page only carries what differs per ratchet.

## static

Prerequisites, both on the machine that runs the tests:

- **ruff** from `requirements-dev.txt`, importable by the interpreter that
  runs the tests (`python -m ruff`).
- **Node (`npx`)** for `jscpd`; its first run downloads the pinned release, so
  it needs network once.

No duplicate is carved out of the ratchet: the remote-URL, managed-issue marker
and gh/glab issue helpers the audit and learning-log scripts once copied live
once in `skills/_lib/issue_host.py`, per the `layout.md` rule that a second
caller moves a helper to `skills/_lib/`. `scripts/static_ratchet_gate.py` maps the script's exit codes (0
pass; 1 new finding; 2 bad config; 3 detector could not run). The ratchet
tests share one assertion, `assert_ratchet_passes` in
`tests/unit/gate/test_structure_ratchet.py`.

## structure

Shape is `skills-governance`; where new code goes:
[layout.md](layout.md).

## instruction

Configured with `skill_dirs = ["skills"]`; this repo has no `CLAUDE.md` or
`AGENTS.md` to scan. `ci_expectations`, `claude_md_max_lines = 120` and
`repeated_text_words = 12` are on, at zero. `agents_pointer` is off: it needs an
`AGENTS.md` pointing at a `CLAUDE.md`, and this repo has neither.

## doc-refs

No `port` is declared, so ports are not checked.

## dead-code

Every vendored file is declared in `.fleet.toml`'s `[vendored]` table, so its
unused API is not reported as this repo's own dead code. Skill scripts are
plain functions called by name, so no `entry_decorators` is configured and
`allow` is empty. The baseline is empty.

## conventions

The enabled rules are the `rules` key of `[conventions_ratchet]` in
`.fleet.toml`:

| Rule | Hit |
|---|---|
| `no-window` | a spawn with no `creationflags=` (skills spawn processes on Windows) |
| `logging-not-print` | `print(...)` in a library module under `skills/` (`print_paths`); command-line modules print by design |
| `no-drive-path` | a string literal starting with a drive letter: nothing here may name a machine's drive |
| `git-wrapper` | a `git` spawn outside `skills/_lib/git_run.py`, which sets `GIT_OPTIONAL_LOCKS=0` |
| `subprocess-timeout` | a `subprocess.run/call/check_call/check_output` with no `timeout=` |
| `browser-per-iteration` | a Playwright browser or context opened inside a loop |
| `path-sep` | text a regex parsed, joined onto a path with its backslashes kept; normalise it first |
| `host-identity` | a test reading the real account name or home folder, which fails on another host; set `HOME`/`USERPROFILE` to a temp folder and compare against that |
| `state-literal` | a lifecycle string (`"running"`, `"failed"`) compared with or stored in a state-named variable, attribute or key |
| `state-set-repeat` | the same set of two or more lifecycle strings spelled out in more than one module |
| `state-write` | a boolean or `None` written to a lifecycle-named attribute or key from more than one module |
| `launcher-tmp-ignored` | `.gitignore` leaving `.launcher-tmp/`, where App Launcher writes pasted files, unignored |

Test modules are held only to `no-window`, `browser-per-iteration` and
`host-identity`, and `host-identity` applies to nothing else. The three
`state-*` rules flag implicit state machines: a module declared under
`[[state_machines]]` is never reported, and none is declared here. A single
call keeps its exception with a `# <rule>-exempt: <reason>` comment, such as a
child that is meant to run unbounded or a test guarding the live install.
`secret-compare` stays off, because the repo has no secret-compare helper for
it to route through. There is no `[e2e]` router table, so the baseline file
needs no `tier` rule.

## docs

`README.md` is under the 40 KiB budget today.

## comment

Every vendored destination is excluded automatically, since the ratchet only
scans tracked, non-vendored files. `docstrings` and `history_phrases` are on, at
zero, so a docstring states the present-tense why too.

## runtime write

Vendored with its sibling `fleet_ratchets.runtime_write_resolve`, which the script
imports. The default code folders apply. The baseline is empty and no `# runtime-write-exempt` marker sits
outside the vendored scripts and the two in the guarded writer. A destination a caller names
(a deck dir, `--out-dir`) is written through
`skills/_lib/runtime_files.py`, which raises when the resolved path is under a code folder, so the
guarantee is checked at runtime instead of claimed per call.
The script's `--snapshot`/`--probe` pair is not wired: the tests are the gate
run itself, so there is no stage outside them to bracket.

## request budget

Vendored with its sibling `fleet_ratchets.request_budget_scan`, which holds the readers. This repo
serves no HTTP and carries no browser code under the default `browser_paths`, so the poll
rules (`fixed-rate-poll`, `poll-floor`), `timing-middleware` and `scan-per-request` have
nothing to read: `scan-per-request` prints OFF because no `handler_dirs` is declared, and the
scaffold's poll helper and timing middleware are not vendored. `server_paths` covers `skills/` and `scripts/`, the Python this repo ships.
The baseline is empty and no loop is declared under `[[request_budget.loops]]`. A bounded wait
that must run unwatched is declared there with its path, function, interval and reason.

## port host

Vendored with its sibling `fleet_ratchets.ratchet_baseline`, which keeps the baseline in `.ratchets/port-host.json`. This repo serves nothing and reads no port, so no `resolvers` are declared and the baseline is empty. A port or machine-local host written in the tracked scripts or code is a hit; a file that comes to own port defaults is listed under `resolvers` before the baseline is touched, and the ports are read from its config instead. A hit that must stay carries a `port-host-exempt: <reason>` marker, printed on every run.

## clean tree

Vendored with the same `fleet_ratchets.ratchet_baseline`; the baseline is `.ratchets/clean-tree.json`. This repo serves nothing, so the smoke is a command: Windows PowerShell runs `install.ps1 -SkipVenv -SkipChecklist` once, with `COPILOT_HOME` exported as the run's scratch folder and `USERPROFILE` set to the same folder inside the command. The profile is moved as well because the installer reads `~/.agents/skills` to detect a shared machine, and on a machine that also runs the full fleet that check would skip every write and leave the smoke empty. With both moved, the instructions copy and the skill junctions land in the scratch folder, so the real Copilot home is never touched, and the ratchet removes the scratch folder afterwards. The baseline is empty: the installer writes nothing under the checkout. A smoke that cannot start, times out or exits non-zero is exit 3, NOT CONFIRMED. The stage needs Windows PowerShell on the machine that runs the tests, like the installer itself.

## personal data

Vendored with the same `fleet_ratchets.ratchet_baseline`; the baseline is `.ratchets/personal-data.json`, which holds paths and counts only. This repo is public, so every rule is on and nothing is excluded; the tests fail if `[personal_data_ratchet]` gains a `rules` or `exclude` key. The term rules read the machine-local list described in the README's Tests section, so a machine without one is exit 3, NOT CONFIRMED. A finding prints as file, line and rule, never the matched text. Replace a new hit with a placeholder; one that must stay carries `<rule>-exempt: <reason>`, printed on every run.

## start here

Vendored with the same `fleet_ratchets.ratchet_baseline`; the baseline is `.ratchets/start-here.json`. It fails when `docs/start-here.md` or `docs/quick-reference.md` is missing, when the README has no Markdown link to the start page, when the start page loses a numbered step's `Check:` or `If it fails:` line or its closing `## For an agent` section, and when either page still holds template text. This repo installs by script and runs nothing, so the pages say so: the quick reference lists no port and no daemon. The baseline is empty. The ratchet reads text only; the commands on the start page were run once against a scratch profile when it was written,. Rules: [start-here-ratchet.md](ratchets/writing/start-here-ratchet.md).

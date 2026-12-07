---
name: codebase-audit
description: Audit a repo's resting-state quality against its instructions file and senior-dev standards — bugs, stale/dead code, slop, doc drift — and propose a deterministic gate check for each kind of finding, or drop it as taste; never files cleanup issues. Gated so an unchanged repo is never re-read; meant to run monthly. E.g. "/codebase-audit", "/codebase-audit src/", "audit the codebase", "find dead code and slop".
---

# codebase-audit (lite, host-agnostic)

**Goal:** read the codebase (or one subtree) the way a senior, perfectionist
developer would and turn the resting-state rot that diff-scoped reviews never
see into **rule proposals**: for each kind of finding, either a concrete
deterministic check, or "taste: drop".

**No cleanup issues.** A model-judged read finds something new every time it is
asked (week to week, the same repo's findings did not overlap at all), so its
findings never become a backlog. The audit files no per-bucket issue; `audit_gate.py upsert`
refuses to create one. The only issues a run opens are at most three
`rule-proposal` issues. Open `audit: <bucket> findings` issues from earlier runs
stay as they are for `/cleanup-fleet` to drain. Run it monthly, not weekly.

Downscaled from the private `fleet-config` skill for a limited-credit
environment: four buckets instead of seven, a hard cap on findings per run,
no security self-heal, no Slack, no schedulers. The one deterministic piece
is vendored beside this file: `audit_gate.py` (stdlib only, `gh` or `glab`
picked from the repo's `origin`), which imports the sibling `skills/_lib/`
(`issue_host.py`: remote-URL parsing, the managed-issue marker and the gh/glab
issue commands). Run it from **this skill's base directory**
with Python ≥3.11; the GitLab path follows `glab`'s documented shape but is
not live-tested.

**The gate is the point.** A repo is re-read only when organic source change
since the last audit crosses a threshold (default 1000 added+deleted lines;
docs, markdown, tests and lockfiles weigh nothing; commits that reference the
repo's own audit issues are self-fixes and weigh nothing). Below it, the
repo accumulates quietly and the run stops before reading a file. This is
what stops the audit → fix → re-audit loop that keeps re-finding marginal
things and turns the fixes into new slop.

## Arguments

- Nothing → whole repo.
- One path → scope the *read* to that subtree; the rubric is still read whole. A scoped run never reads or writes the ledger (steps 2 and 9).
- `threshold=N` → override the significance threshold for this run.
- `--dry-run` → run every step but file nothing: `propose --dry-run` prints what it would file, and the ledger is neither read nor written.

## The four buckets

They organise the reading, not the output. A bucket whose kind of finding a ratchet in the repo already fails the gate on is **gate-enforced**: it is skipped, not read (step 3).

1. **bug** — a correctness issue you would bet money on: wrong default, off-by-one, missing guard on a reachable path. Speculation goes nowhere.
2. **stale** — dead code: an orphaned module no caller references, a removed feature's scaffolding still wired in, references to things that no longer exist.
3. **slop** — volume or structure that does not earn its keep: duplicated logic, a 40-line hand-rolled version of a stdlib one-liner, an abstraction with one caller, defensive arms for inputs that cannot occur, a god-module mixing unrelated concerns.
4. **documentation** — README/docs that document a removed feature, contradict the code (port, command, config key), duplicate each other and diverge, or miss a headline user-facing surface entirely.

A violation of the project's instructions file goes in whichever bucket its subject belongs to, citing the rule. A **security** finding (injection sink, committed secret, missing authz) is never written to an issue: report it to the terminal only, `file:line` plus one sentence, and let the human handle it.

## Steps

1. **Pre-flight.** `git rev-parse --show-toplevel` (else stop: not a git repo) and `git remote get-url origin` (else stop: rule proposals are filed on it). Working tree must be on the default branch and clean for a whole-repo run.
2. **Gate** (whole-repo runs only): `python <base-dir>/audit_gate.py --repo-path <root> gate [--threshold N]`. Read the JSON `decision`. Any `SKIP*` → print the `reason`, `significance`/`threshold` when present, and **stop without reading a single file**. `SKIP_SELF_FIX` has already advanced the ledger. Only `AUDIT` continues.
3. **Gate-enforced buckets.** `python <base-dir>/audit_gate.py --repo-path <root> owned` prints `{bucket: [ratchet, ...]}` for each bucket the repo's own gate already owns (`stale` ← `dead_code_ratchet`; `slop` ← `static_ratchet` and `structure_ratchet`, both present in `scripts/`). **Skip every bucket it lists** and report it as `gate-enforced (<ratchet>)`; never report it as "no findings". `{}` claims nothing: read all four buckets. The presence of a ratchet script says the repo adopted it, not that it ran green; this skill never runs the gate.
4. **Rubric.** Read the project instructions file — first of `CLAUDE.md`, `AGENTS.md`, `copilot-instructions.md`, `.github/copilot-instructions.md` (the same order `audit_gate.py` hashes) — and the user-level instructions if present. Extract the specific, checkable rules.
5. **Inventory.** `git ls-files [<path>]`, keeping source files plus `README.md` and `docs/`. Skip generated code, lockfiles, vendored trees, assets. Above ~150 files, prioritise entry points, files touched in the last three months (`git log --since="3 months ago" --name-only`), and anything the rubric names — and say so in the report.
6. **Read and note.** Per finding: bucket, `file:line`, one sentence on what is wrong, one sentence on the fix shape. **Cap: 5 findings per bucket per run.** Apply the materiality bar to each one: would a senior developer agree this is worth a future developer's time? Hesitate → drop it. Empty buckets are the right answer for a healthy repo.
7. **Dedupe.** Fetch open issues (`gh issue list --state open` / `glab issue list`). A finding an open issue already tracks, including an older `audit: <bucket> findings` issue, is dropped and listed as `skipped: dupe of #N`.
8. **Turn findings into rule proposals.** Group the findings by **kind of defect**, not by bucket or file. Each kind gets exactly one verdict:

   - `check` — a deterministic check would catch it: say which ratchet or conventions rule it belongs in (`enforcer`), what it `matches` precisely enough to implement, and the `false_positives` to expect.
   - `taste` — no check can decide it without judgment: give the `reason`. It is dropped, a one-off bug included.

   A `check` that cannot be stated as something a script decides from the tree is `taste`. Reuse a rule name already proposed (`gh issue list --label rule-proposal --state all`) when it covers the same kind. Write `{"proposals": [{"name": "<kebab-case>", "verdict": "check|taste", "enforcer": "...", "matches": "...", "false_positives": "...", "reason": "...", "evidence": [{"file": "...", "line": 0}]}]}` to a temp file. Names, matches and false-positive text end up in a public issue on a public repo: describe the pattern, never quote private content or name a person. Then `python <base-dir>/audit_gate.py --repo-path <root> propose --proposals <file> [--dry-run]`: it files at most three new `rule-proposal` issues (one per name, never one that was proposed before, open or closed) and prints a `filed:`, `would file:` or `skipped:` line per proposal.
9. **Ledger** (whole-repo, non-dry runs only, every non-skipped run including a clean one): `python <base-dir>/audit_gate.py --repo-path <root> ledger-write`. It records the default-branch sha (never a feature-branch tip), today's date and the rubric hash. If it exits non-zero, leave the ledger alone and say so.
10. **Report** one table and stop:

    ```
    /codebase-audit — <owner/repo>  (scope: <whole repo | path>)
      bucket          findings  verdict
      bug                    1  1 taste
      stale                  -  gate-enforced (dead_code_ratchet)
      slop                   -  gate-enforced (static_ratchet, structure_ratchet)
      documentation          2  1 check, 1 taste
      rule proposals: filed <url> | would file <name> | skipped <name> (<reason>) | none
      security: none | <file:line — one sentence> (terminal only, not filed)
      skipped as duplicates: <file:line — dupe of #N> | none
      files inspected: <n> (prioritisation: <none | recent + entry points>)
    ```

    All buckets empty or gate-enforced and no proposals → `No actionable findings. Codebase passes the audit.`

## Hard rules

- Never file a cleanup issue: no bucket issue, no checklist, no hand-run `gh issue create`. The only issues a run opens are `audit_gate.py propose`'s `rule-proposal` issues, at most three, and `ledger-write`'s ledger. `audit_gate.py upsert` refuses to create a bucket issue, so a stale instruction cannot restart the old feed.
- Never edit, commit, push or restart anything.
- A `check` must be implementable; if a script cannot decide it from the tree it is `taste`. A run with no proposals is a successful run.
- Never write the ledger block yourself — `ledger-write` owns the format (shared with the private fleet tool, so a repo audited by both keeps one ledger).
- Citations or it did not happen: every finding names a real `file:line`.
- Fewer is better. Five findings per bucket is a ceiling, not a target.
- Issues already open stay as they are: this skill never ticks, edits or closes one; `/cleanup-fleet` drains them.
- Security findings stay in the terminal. No issue, no commit, no comment.

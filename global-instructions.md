# Global instructions

Canonical, agent-agnostic source of the global instructions for repos wired
up by fleet-config-lite. `install.ps1` links this file to
`%USERPROFILE%\.copilot\copilot-instructions.md` so GitHub Copilot CLI reads
it in every session. The content itself names no agent — if you also use
Claude Code, Codex, or Pi, junction or copy this same file to
`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, or `~/.pi/agent/AGENTS.md`
(fleet-config-lite doesn't auto-wire those; it only supports Copilot CLI
today). Deliberately small; grow it as real corrections accumulate.

## Working method

- Non-trivial changes start with a short plan (files to touch, approach,
  risks); one-line fixes don't.
- Ask before assuming: file/module location for new code, data shapes, error
  handling, and whether to add tests. One sharp question beats three filler ones.
- Re-read a file before modifying it. Reproduce a bug before fixing it.
- Verify with the project's actual tooling (tests, lint, byte-compile) before
  declaring done. If no checker exists, say so — never claim "tests pass"
  when there are no tests. Report failures faithfully.

## Conventions

- Read the README first — layout is documented per project, never assumed.
- Config in the project's declared config file; secrets never committed.
- Python: snake_case files/functions, PascalCase classes, UPPER_CASE
  constants; type hints on public functions; `logging`, not `print()`.
- Implement only what was asked. Three similar lines beat a premature
  abstraction.

## Showing the owner a file

To put a screenshot, chart or report in front of the owner in this session's chat view instead of only naming a path, run `skills/_lib/send_file.py` from the fleet-config-lite checkout (its `.venv` Python; the same folder is junctioned at `~/.copilot/skills/_lib/`) with the file's path and an optional `--caption "..."`. It prints exactly one line: `SENT=<id>` (it shows as a tap-to-open card), `REFUSED=<reason>: <msg>` (the launcher said no; relay it) or `UNAVAILABLE=<reason>` (nothing is known to be sent; say so, never report it as sent).

- Files only from this session's project folder or the agent temp folder the launcher allows; a path outside them comes back `REFUSED`.
- Never secrets, and never anything bound for a forge issue or merge request.
- A session with a native send-file tool uses that instead.

## Markdown for issues/PRs

- Rendered issue/MR bodies (GitHub or GitLab) are not hard-wrapped —
  paragraphs are single long lines; newlines only between paragraphs, list
  items, and inside code fences.

## Git discipline

- Never commit or push without being asked — prepare a ready-to-copy
  conventional commit message (`type: subject`, ≤72-char first line, body
  bullets explaining *why*).
- Never run a destructive git operation (`reset --hard`, force-push,
  `clean -f`) without asking first.
- One issue → one branch (`<type>/<N>-<slug>`) → one MR (`Closes #N`) →
  squash-merge → branch deleted. Never commit directly to the default branch
  — the one sanctioned exception is the `/quick` skill (below-issue-threshold
  trunk commit: explicit invocation is the authorization; its SKILL.md owns
  the size caps, mandatory verification, and escalate-to-issue rule).
- No AI attribution trailers in commit messages.

## Issue workflow

`/issue-add` (file it), `/issue-start N` (branch + context), `/issue-finish`
(gate + MR + merge), `/issue-yolo N` (end-to-end, no plan gate, gate still
mandatory) — installed from app-launcher-lite's `copilot/` folder by its
`copilot/install.ps1`, not by this repo.
Resting-state quality: `/codebase-audit` (gated; proposes a deterministic
gate check per kind of finding and files no cleanup issue), `/audit-fleet`
(siblings, capped per run, monthly), `/cleanup-fleet <bucket>` (drains
older audit issues, one repo per run) — never re-audit a repo that has not
grown.

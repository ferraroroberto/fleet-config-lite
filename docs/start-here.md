# Start here: install fleet-config-lite

This page takes fleet-config-lite from a fresh clone to its skills and global instructions linked into GitHub Copilot CLI, one step at a time. Each step has a command, a check that it worked, and what to do if it did not. There is no app to start: the repo is skills and an instructions file. How the pieces fit: [quick-reference.md](quick-reference.md).

## 1. Check the prerequisites

You need Windows, `git`, Python 3.11 or newer from a real install (the WindowsApps alias is rejected), GitHub Copilot CLI (`winget install GitHub.Copilot`, then `copilot login` once) and `glab` (`winget install GLab.GLab`) for the skills that talk to GitLab.

```powershell
git --version
py -3 --version
copilot --version
glab --version
```

- **Check:** each command prints a version, and Python is 3.11 or newer.
- **If it fails:** install the missing tool, open a new terminal and run the check again.
## 2. Clone

```powershell
git clone https://github.com/ferraroroberto/fleet-config-lite
cd fleet-config-lite
```

- **Check:** `git status` reports a clean tree on `main`.
- **If it fails:** a clone error names the cause (network, or a folder that already exists); fix it and clone again.

## 3. Install

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1
```

The installer links `docs/global-instructions.md` into Copilot's home, junctions each folder under `skills/` there, creates this checkout's `.venv` (stdlib only), raises that venv's `pip` past published advisories (needs network when the venv is new), writes this machine's fleet paths answer into `~/.fleet` and prints a checklist.

- **Check:** the run exits 0, ends with `Done.` and prints no `[missing]` line. Running it a second time changes nothing but the `written_at` stamp. `~/.fleet/fleet.toml` reads `config_kind = "fleet-config-lite"`, and `~/.fleet` holds the junctions `config`, `venv` and `root`; a `[skip] fleet paths left untouched` line means another config tree owns that folder and it was left alone.
- **If it fails:** a `[missing]` line names the tool and the command that fixes it. A `[skip]` line means the target already holds something that is not this repo's, and was left alone: move it away and run the installer again.
## 4. Sign in to the hosts (human)

The audit and learning-log skills read issues and merge requests through `gh` (GitHub) or `glab` (GitLab), whichever host the repo's `origin` points at.

```powershell
gh auth status
glab auth status --hostname <your GitLab host>
```

- **Check:** the command for the host you use reports a signed-in account.
- **If it fails:** run `gh auth login` or `glab auth login` and answer its prompts.

## 5. Check that Copilot sees the skills

```powershell
Get-ChildItem "$env:USERPROFILE\.copilot\skills" | Select-Object Name
```

- **Check:** the list holds `audit-fleet`, `cleanup-fleet`, `codebase-audit`, `learning-log`, `prompt-audit`, `slides` and `_lib`.
- **If it fails:** the installer skipped the folder, either on a machine that also runs the full fleet (it prints `[note] shared machine`) or because the skills folder is a link into another tree. Read its `[skip]` lines.

## 6. Optional: run the tests

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
& .\.venv\Scripts\python.exe -m unittest discover -s tests
```

The run needs Node (`npx`) for the duplicate-block check, and a term list for the personal-data check: see the Tests section of the README.

- **Check:** the run ends with `OK` and exits 0.
- **If it fails:** the failing test names the ratchet. Exit code 3 from a ratchet means a tool or the term list is missing, which fails the run as not confirmed.

## Next

- How the repo is wired, where state lives and what to restart: [quick-reference.md](quick-reference.md).
- To update, pull the repo and run `install.ps1` again; it is idempotent.

## For an agent

Work the steps in order and run each success check before the next step. Stop and ask the owner at step 4 (sign-in to `gh` or `glab`) and whenever the installer asks to move aside a file it did not create. Never write a token into a file, never invent a credential, and never delete a file to get past a failed step.

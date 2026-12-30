# Quick reference: how fleet-config-lite works

fleet-config-lite is a set of Copilot CLI skills and one global instructions file, for people who run the lite fleet. It is a repo of files, not an app: nothing runs between sessions. Installing it: [start-here.md](start-here.md).

## Processes

| Process | Started by | Does |
|---|---|---|
| `install.ps1` | you, once and after a move | links the instructions file and the skills into Copilot's home, creates `.venv`, writes the fleet paths answer into `~/.fleet`, prints a checklist |
| a skill's script (`audit_gate.py`, `audit.py`, `gather.py`) | a Copilot session running that skill | does the counting, hashing and issue upserts for the skill, then exits |
| the test run | you, or the gate | runs the fifteen ratchets and the unit tests, then exits |

There is no daemon, no scheduler and no server. The hooks, the chief and the issue skills belong to app-launcher-lite.

## Ports

None. The repo listens on nothing and reads no port.

## Where state lives

| State | Location | Kept across an update |
|---|---|---|
| instructions link | `copilot-instructions.md` in Copilot's home | yes, relinked by `install.ps1` |
| skill links | `skills/<name>` junctions in Copilot's home | yes, relinked by `install.ps1` |
| fleet paths answer | `fleet.toml` and the `config`, `venv` and `root` junctions in `~/.fleet` (or `FLEET_HOME`) | yes, rewritten by `install.ps1` unless another config tree owns the folder |
| ratchet baselines | `.ratchets/<name>.json`, committed | yes |
| audit and learning-log ledgers | an open issue on the host, labelled `audit-meta` | yes, outside the checkout |
| interpreter | `.venv`, stdlib only | yes, never committed |
| secrets | none stored here; `gh` and `glab` keep their own sign-in | yes |

## Restart matrix

| You changed | Restart |
|---|---|
| a skill's `SKILL.md` or script | nothing to install; start a new Copilot session to load it |
| the checkout's folder or the folder holding the repos | run `install.ps1` again (`-FleetRoot <folder>` when the repos are not beside this checkout) |
| a new, renamed or removed folder under `skills/` | run `install.ps1` again, then start a new Copilot session |
| `docs/global-instructions.md` | start a new Copilot session; run `install.ps1` again if the installer copied the file instead of linking it |
| a ratchet, `.fleet.toml` or a baseline | nothing; the next test run reads it |

Nothing serves a build, so there is no version to compare. `git rev-parse HEAD` in the checkout is the version Copilot loads, because the links point into it.

## Go deeper

- [layout.md](layout.md): where code goes.
- [ratchets.md](ratchets.md): what differs per ratchet.
- [start-here-ratchet.md](ratchets/writing/start-here-ratchet.md): what keeps these two pages honest.
- [slides-adoption.md](slides-adoption.md): moving a computer's existing decks onto the slides catalog.

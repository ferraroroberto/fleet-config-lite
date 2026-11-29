"""The file-reading half of the lint: file kinds, code fences, referenced docs and bundled scripts.

Imported by `audit.py` and `audit_lint.py` from this folder; it imports neither. Reads files, never
writes one and spawns nothing.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import List, Optional, Set, Tuple

GLOBAL_FILE = "global-instructions.md"  # neutral counterpart of fleet-config's global file


def kind_of(relpath: str) -> Optional[str]:
    """The instruction-file kind of a repo-relative path, or None for any other file."""
    name = relpath.rsplit("/", 1)[-1]
    if name == "SKILL.md":
        return "skill"
    if "/.claude/rules/" in f"/{relpath}" and name.endswith(".md"):
        return "rules"
    if name.endswith("CLAUDE.md") or name in (GLOBAL_FILE, "copilot-instructions.md"):
        return "claude-md"
    if name == "AGENTS.md":
        return "agents-md"
    return None


def read_bytes(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except OSError:
        return None


# ---- code fences ----------------------------------------------------------------

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")


def unfenced_lines(text: str) -> List[Tuple[int, str]]:
    """(1-based line number, raw text) for every line outside a code fence.

    A fence closes only on its opening character, at least as long, with nothing after it, so a
    four-backtick example can carry three-backtick lines.
    """
    out: List[Tuple[int, str]] = []
    fence: Optional[str] = None
    for n, line in enumerate(text.splitlines(), start=1):
        m = _FENCE.match(line)
        if fence is None:
            if m is not None and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = m.group(1)
            else:
                out.append((n, line))
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
            fence = None
    return out


# ---- skill references -----------------------------------------------------------

_MD_LINK = re.compile(r"\]\(([^)\s]+)")
TICKED = re.compile(r"`([^`\s]+)`")
_REF_SKIP_DIRS = {"conversations", "evals", "__pycache__"}


def _ref_target(raw: str, bases: Tuple[Path, ...], repo_dir: Path) -> Optional[Path]:
    """The existing in-repo `.md` file a link or backticked path names, else None."""
    target = raw.split("#", 1)[0]
    if (not target.endswith(".md") or "://" in target or target.startswith(("/", "~", "mailto:"))
            or re.match(r"^[A-Za-z]:", target) or any(c in target for c in "<>*$")):
        return None
    root = repo_dir.resolve()
    for base in bases:
        cand = (base / target).resolve()
        if cand.is_file() and cand.is_relative_to(root):
            rel = cand.relative_to(root)
            if _REF_SKIP_DIRS.intersection(rel.parts) or kind_of(rel.as_posix()) is not None:
                return None  # a case file, another skill's SKILL.md (delegation), or an always-on file
            return repo_dir / rel
    return None


def references(path: Path, text: str, repo_dir: Path, ticked: bool = True) -> List[Tuple[int, Path]]:
    """(line, file) for each local `.md` a file references, first mention only, fences excluded.

    A reference is a markdown link (resolved against the file's directory) or, with `ticked`, a
    backticked relative path that exists (the file's directory, then the repo root).
    """
    here = path.resolve()
    seen: dict[Path, int] = {}
    for n, line in unfenced_lines(text):
        cands = [(t, (path.parent,)) for t in _MD_LINK.findall(line)]
        if ticked:
            cands += [(t, (path.parent, repo_dir)) for t in TICKED.findall(line)]
        for raw, bases in cands:
            target = _ref_target(raw, bases, repo_dir)
            if target is not None and target.resolve() != here and target not in seen:
                seen[target] = n
    return sorted(((n, t) for t, n in seen.items()), key=lambda x: x[0])


# ---- bundled scripts ------------------------------------------------------------

# A bundled script named in SKILL.md (backticked or linked `.py`).
_SCRIPT_REF = re.compile(r"`([^`\s]+\.py)`|\]\(([^)\s]+\.py)\)")


def _imports(source: str) -> Set[str]:
    """Top-level absolute import names of a Python file (relative imports are local by definition)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    names: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def _is_local(name: str, dirs: List[Path]) -> bool:
    return any((d / f"{name}.py").is_file() or (d / name).is_dir() for d in dirs)


def unnamed_imports(skill_path: Path, text: str, repo_dir: Path) -> List[Tuple[int, str, List[str]]]:
    """(line, script, packages) per bundled script whose third-party imports SKILL.md never names."""
    root = repo_dir.resolve()
    lowered = text.lower()
    out, seen = [], set()
    for n, line in unfenced_lines(text):
        for ticked, linked in _SCRIPT_REF.findall(line):
            raw = (ticked or linked).replace("\\", "/")
            for base in (skill_path.parent, repo_dir):
                cand = (base / raw).resolve()
                if cand.is_file() and cand.is_relative_to(root):
                    break
            else:
                continue
            if cand in seen or "tests" in cand.relative_to(root).parts:
                continue  # a test file is the repo's, not a script the skill bundles
            seen.add(cand)
            data = read_bytes(cand)
            if data is None:
                continue
            local_dirs = [cand.parent, cand.parent / "_lib", skill_path.parent, skill_path.parent.parent / "_lib",
                          repo_dir, repo_dir / "skills" / "_lib"]
            missing = sorted(m for m in _imports(data.decode("utf-8", errors="replace"))
                             if m not in sys.stdlib_module_names and m != "__future__"
                             and not _is_local(m, local_dirs)
                             and not re.search(rf"\b{re.escape(m.lower())}\b", lowered))
            if missing:
                out.append((n, cand.relative_to(root).as_posix(), missing))
    return out

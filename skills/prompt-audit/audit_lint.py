"""Text layer of the prompt audit: heading sections, rule parsing and the deterministic lint.

Imported by `audit.py` from this folder. It never imports `audit.py`, so the entry point stays the
single path a `SKILL.md` invokes. No subprocess; its only file reads go through `audit_refs.py`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Dict, Iterable, List, Optional, Set, Tuple

from audit_refs import TICKED, read_bytes, references, unfenced_lines, unnamed_imports

if TYPE_CHECKING:
    from audit import Entry

NEUTRAL = "neutral"
SIZE_CAPS = {"claude-md": ("lines", 200), "rules": ("lines", 200),
             "skill": ("body-lines", 500), "agents-md": ("bytes", 32768)}
ALWAYS_ON_KINDS = {"claude-md", "agents-md", "rules"}


def clean(value: str) -> str:
    """A value safe inside a `KEY=value|...` line."""
    return re.sub(r"\s+", " ", value.replace("|", "/")).strip()


def frontmatter_field(text: str, name: str) -> Optional[str]:
    """The `<name>:` value of a `---` frontmatter block, or None."""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    block = text[3:end] if end != -1 else text[3:]
    m = re.search(rf"^{re.escape(name)}:\s*(.+)$", block, re.MULTILINE)
    return m.group(1).strip() if m else None


_QUOTED = re.compile(r"\"[^\"]+\"")


def strip_quoted(description: str) -> str:
    return _QUOTED.sub(" ", description)


def prose_words(description: str) -> int:
    """Description word count with double-quoted trigger phrases excluded."""
    return len(strip_quoted(description).split())


_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


def sections(text: str, file_audience: str, audiences: Dict[str, dict]) -> List[dict]:
    """Heading sections whose audience differs from the file's (marker-scoped)."""
    lines = text.splitlines()
    heads = []
    for i, line in unfenced_lines(text):
        m = _HEADING.match(line)
        if m:
            heads.append((i, len(m.group(1)), m.group(2).strip()))
    out = []
    for idx, (start, level, heading) in enumerate(heads):
        aud = next((n for n, c in audiences.items() if any(mk in heading for mk in c.get("markers", []))), None)
        if not aud or aud == file_audience:
            continue
        end = next((nxt - 1 for nxt, nlevel, _ in heads[idx + 1:] if nlevel <= level), len(lines))
        out.append({"start": start, "end": end, "audience": aud, "heading": heading})
    return out


def audience_at(line_no: int, file_audience: str, secs: List[dict]) -> str:
    inner = [s for s in secs if s["start"] <= line_no <= s["end"]]
    return max(inner, key=lambda s: s["start"])["audience"] if inner else file_audience


# ---- rules + lint ---------------------------------------------------------------

_RULE_HEAD = re.compile(r"^### (R-\d{2}) (.+?)\s+tags:\s*(.+)$")


def parse_rules(text: str) -> Dict[str, dict]:
    rules: Dict[str, dict] = {}
    current = None
    for line in text.splitlines():
        m = _RULE_HEAD.match(line)
        if m:
            tags = re.findall(r"\[([^\]]+)\]", m.group(3))
            plain = [t for t in tags if ":" not in t]
            kv = dict(t.split(":", 1) for t in tags if ":" in t)
            current = rules[m.group(1)] = {
                "id": m.group(1), "title": m.group(2).strip(), "vendor": plain[0].strip() if plain else "",
                "file": kv.get("file", "any").strip(), "tier": kv.get("tier", "").strip(),
                "detect": "", "consider_only": False}
        elif line.startswith("#"):
            current = None  # any other heading ends the rule
        elif current and line.startswith("Detect:"):
            body = line.split(":", 1)[1].strip()
            kind = re.match(r"[a-z]+", body)
            current["detect"] = kind.group(0) if kind else ""
            # A first-cycle noise guard: hits cap at consider until the sentence is deleted.
            current["consider_only"] = "Consider-only" in body
    return rules


def rule_applies_to_kind(rule: dict, kind: str) -> bool:
    scope = rule.get("file", "any")
    if scope == "any":
        return kind != "skill-ref"  # a skill's reference files answer only to rules scoped to them
    return kind in ALWAYS_ON_KINDS if scope == "claude-md" else scope == kind


def verdict_cap(vendor_tag: str, audience: str, audiences: Dict[str, dict]) -> Optional[str]:
    """Strongest verdict a rule can reach for a reader; None = does not apply."""
    if vendor_tag == "shared":
        return "violation"
    if vendor_tag == "conflict":
        return "violation" if audience == NEUTRAL else None
    if audience == NEUTRAL:
        return "consider"
    return "violation" if audiences.get(audience, {}).get("vendor") == vendor_tag else None


_INLINE_CODE = re.compile(r"`[^`\n]*`")
_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
PATTERNS: Dict[str, List[re.Pattern]] = {
    "R-01": [re.compile(r"\b(?:MUST|NEVER|ALWAYS|CRITICAL|IMPORTANT|REQUIRED|MANDATORY|NOT|DON'T)\b")],
    "R-02": [re.compile(r"\b(?:if|when) in doubt\b|\bdefault to (?:using|calling|running|invoking)\b", re.I)],
    "R-03": [re.compile(r"\bdouble[- ]check|\bre-?verify\b|\bverify your (?:answer|work|output|response|changes)\b"
                        r"|\bfinal verification step\b|\bsubagent to verify\b|\bre-?check your\b", re.I)],
    "R-04": [re.compile(r"\bevery\s+(?:\d+|few|couple of)\s+tool[- ]calls?\b"
                        r"|\bafter every\s+\d+\s+(?:tool[- ]calls?|steps)\b", re.I)],
    "R-05": [re.compile(r"\bhold (?:all |every |any )?(?:findings|results|updates|output)\s+"
                        r"(?:for|until)\s+(?:the\s+)?(?:final|end)\b", re.I)],
    "R-07": [re.compile(r"\bthink step[- ]by[- ]step\b|\bstep[- ]by[- ]step (?:reasoning|thinking)\b"
                        r"|\breason step[- ]by[- ]step\b", re.I),
             re.compile(r"^\s*\d+[.)]\s+(?:think|reason|reflect)\b", re.I)],
    "R-08": [re.compile(r"\b(?:do not|don't|never)\s+(?:think|reason)\b(?!\s+(?:about|of|that)\b)"
                        r"|\bwithout deliberating\b|\banswer directly without\b", re.I)],
    "R-09": [re.compile(r"\bonly report (?:high|critical)[- ]severity\b|\bbe conservative\b"
                        r"|\b(?:do not|don't) nitpick\b", re.I)],
    "R-10": [re.compile(r"\bprefill(?:ed|s|ing)?\b|\bbudget_tokens\b", re.I)],
    "R-11": [re.compile(rf"\b(?:before|after|until|since|as of|by)\s+(?:{_MONTHS})\s+\d{{4}}\b", re.I)],
    "R-12": [re.compile(r"\b(?:outline|present|share|state|write)\s+(?:a|an|your)\s+(?:upfront\s+)?plan\s+before\b"
                        r"|\bupfront plan\b|\bbegin (?:each|every) (?:response|turn) with a plan\b", re.I)],
    "R-30": [re.compile(r"\b(?:explain|show|write out) (?:your|its) reasoning in (?:the|your) (?:response|answer|reply|output)\b"
                        r"|\bwrite out (?:your|its) reasoning\b|\bshow your work\b"
                        r"|\bthink out loud in (?:the|your) (?:response|answer|reply|output)\b", re.I)],
    "R-45": [re.compile(r"\bonly use tools when strictly necessary\b|\bminimi[sz]e tool calls\b"
                        r"|\bavoid (?:using|calling) tools unless\b", re.I)],
}
LINE_PATTERNS: Dict[str, re.Pattern] = {
    "R-06": re.compile(r"\b(?:do not|don't|never|avoid|no)\s+(?:use\s+|using\s+)?"
                       r"(?:markdown|bullet(?:s| points)?|headers|headings|bold|lists|formatting)\b", re.I),
    "R-13": re.compile(r"\b(?:never|do not|don't|avoid|must not|mustn't)\b", re.I),
}
_MODAL = re.compile(r"\b(always|must not|must|never|do not|don't)\s+([a-z][a-z-]*(?:\s+[a-z][a-z-]*){0,2})", re.I)
_PERSON = re.compile(r"\bI\b(?!/)|\b(?i:me|my|we|our|you|your)\b")
# R-15 frontmatter: the name field's charset and length; no XML tags in the description.
_SKILL_NAME = re.compile(r"[a-z0-9-]{1,64}")
_XML_TAG = re.compile(r"</?[A-Za-z][\w.-]*(?:\s[^<>]*)?>")
# R-35: a contents heading near the top of a long reference file.
_CONTENTS = re.compile(r"^#{1,6}\s+(?:table of\s+)?contents\b", re.I)
REF_TOC_LINES, REF_TOC_WINDOW = 100, 40
# R-36: a drive path or a venv path is host-local (caps at consider); any other relative backslash
# path caps at violation. A segment never opens with `_`, so a markdown escape is not a path.
_DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\[^\s`'\"<>|*?()]*")
_REL_PATH = re.compile(r"(?<![\w.:\\/%-])(?:[\w.-]+\\)+[A-Za-z0-9.][\w.-]*")
_VENV_PATH = re.compile(r"(?:^|\\)\.venv\\", re.I)
# R-37: qualified tool names; the tool is what follows the last `__`.
_QUALIFIED = re.compile(r"mcp__[A-Za-z0-9_-]+")
# R-39 assist: a numbered step heading or a top-level numbered item, and a checkbox.
_STEP_HEADING = re.compile(r"^#{2,4}\s+(?:Step\s+)?\d+[a-z]?[.):]?\s", re.I)
_STEP_ITEM = re.compile(r"^\d+[.)]\s")
_CHECKBOX = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+\[[ xX]\]")
LONG_WORKFLOW_STEPS = 6

LINT_RULES = set(PATTERNS) | set(LINE_PATTERNS) | {"R-14", "R-15", "R-16", "R-17", "R-34", "R-35", "R-36", "R-37"}
_SCOPES = {"any", "claude-md", "agents-md", "rules", "skill", "skill-ref"}


def unmeasurable_rules(rules: Dict[str, dict]) -> Dict[str, str]:
    """{rule: why} for rules this tool cannot measure, so none of them can read as compliant."""
    out: Dict[str, str] = {}
    for rule_id, rule in sorted(rules.items()):
        if rule["file"] not in _SCOPES:
            out[rule_id] = f"file scope {rule['file']!r} is not inventoried here"
        elif rule["detect"] == "eval":
            out[rule_id] = "needs skill evals, which this tool does not run"
        elif rule["detect"] == "lint" and rule_id not in LINT_RULES:
            out[rule_id] = "no lint check ported for it"
        elif rule["detect"] not in ("lint", "judgment"):
            out[rule_id] = "unknown Detect kind"
    return out


def mcp_vocabulary(texts: Iterable[str]) -> Dict[str, Set[str]]:
    """Bare tool name -> its qualified spellings, from every qualified name in the skills (R-37).

    A prefix form ending in `_` (a wildcard over a server's tools) names no tool.
    """
    vocab: Dict[str, Set[str]] = {}
    for text in texts:
        for q in _QUALIFIED.findall(text):
            tool = q.rsplit("__", 1)[1] if q.count("__") >= 2 else ""
            if tool and not q.endswith("_"):
                vocab.setdefault(tool, set()).add(q)
    return vocab


def audience_terms(audience_cfg: dict) -> re.Pattern:
    terms = audience_cfg.get("terms", [])
    return re.compile("|".join(rf"\b{re.escape(t)}\b" for t in terms) if terms else r"(?!)")


@dataclass
class Hit:
    rule: str
    line: int
    count: int
    text: str
    cap: str = "violation"


@dataclass
class LintResult:
    entry: Entry
    lines: int
    hits: List[Hit] = field(default_factory=list)
    neg: Tuple[int, int] = (0, 0)
    desc_words: str = "n/a"
    size: str = ""

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for h in self.hits:
            out[h.rule] = out.get(h.rule, 0) + h.count
        return dict(sorted(out.items()))


def body_start(text: str) -> int:
    """1-based line number where a frontmatter-bearing file's body begins."""
    if not text.startswith("---"):
        return 1
    lines = text.splitlines()
    return next((i + 2 for i in range(1, len(lines)) if lines[i].rstrip() == "---"), 1)


def instruction_lines(text: str) -> List[Tuple[int, str]]:
    """(line number, text) for lintable prose: no frontmatter, fences or inline code."""
    start = body_start(text)
    return [(i, _INLINE_CODE.sub(" ", raw)) for i, raw in unfenced_lines(text) if i >= start]


def lint_entry(entry: Entry, rules: Dict[str, dict], audiences: Dict[str, dict],
               mcp_vocab: Optional[Dict[str, Set[str]]] = None) -> LintResult:
    """Lint one file. `mcp_vocab` (`mcp_vocabulary()` over the skills) feeds R-37."""
    text = entry.text
    raw_lines = text.splitlines()
    res = LintResult(entry=entry, lines=len(raw_lines))
    secs = sections(text, entry.audience, audiences)
    lines = instruction_lines(text)

    def add(rule_id: str, line_no: int, count: int, excerpt: str, cap_as: Optional[str] = None) -> None:
        rule = rules.get(rule_id)
        if rule is None or not rule_applies_to_kind(rule, entry.kind):
            return
        cap = verdict_cap(rule["vendor"], audience_at(line_no, entry.audience, secs), audiences)
        if cap is not None:
            # A rule whose Detect line states a per-hit cap (R-36) sets it wherever the rule applies.
            cap = "consider" if rule.get("consider_only") else cap_as or cap
            res.hits.append(Hit(rule_id, line_no, count, clean(excerpt)[:120], cap))

    instr = negative = 0
    for n, line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        for rule_id, pats in PATTERNS.items():
            count = sum(len(p.findall(line)) for p in pats)
            if count:
                add(rule_id, n, count, raw_lines[n - 1])
        if _HEADING.match(stripped):
            continue
        instr += 1
        negative += bool(LINE_PATTERNS["R-13"].search(line))
        for rule_id, pat in LINE_PATTERNS.items():
            if pat.search(line):
                add(rule_id, n, 1, raw_lines[n - 1])
    res.neg = (negative, instr)

    if entry.kind in SIZE_CAPS:  # a reference file has no size cap
        unit, limit = SIZE_CAPS[entry.kind]
        lengths = {"lines": len(raw_lines), "body-lines": len(raw_lines) - body_start(text) + 1}
        size = lengths.get(unit, len(entry.data or b""))
        res.size = f"{size}{'b' if unit == 'bytes' else 'l'}/{limit}"
        if size > limit:
            add("R-14", 1, 1, f"{unit} {size} over cap {limit}")
    else:
        res.size = "n/a"

    if entry.kind == "skill":
        _lint_frontmatter(text, res, add)
        _lint_skill_structure(entry, text, mcp_vocab or {}, add)

    if entry.kind == "skill-ref" and len(raw_lines) > REF_TOC_LINES:
        if not any(_CONTENTS.match(l) for n, l in unfenced_lines(text) if n <= REF_TOC_WINDOW):
            add("R-35", 1, 1, f"{len(raw_lines)} lines, no contents heading in the first {REF_TOC_WINDOW}")

    _lint_paragraph_rules(entry, lines, raw_lines, secs, audiences, add)
    res.hits.sort(key=lambda h: (h.line, h.rule))
    return res


def _lint_frontmatter(text: str, res: LintResult, add: Callable[..., None]) -> None:
    """R-15 on one SKILL.md's frontmatter; `add` is `lint_entry`'s hit recorder."""
    desc = frontmatter_field(text, "description") or ""
    if desc[:1] in ("|", ">"):
        desc = ""  # a block scalar is not read here: unmeasured, never clean
    if desc:
        res.desc_words = str(prose_words(desc))
        if len(desc) > 1024:
            add("R-15", 1, 1, f"description {len(desc)} chars over 1024")
        person = len(_PERSON.findall(strip_quoted(desc)))
        if person:
            add("R-15", 1, person, f"description: {strip_quoted(desc)}")
        tags = _XML_TAG.findall(desc)
        if tags:
            add("R-15", 1, len(tags), f"description XML tag: {' '.join(tags)}")
    else:
        res.desc_words = "unmeasured"
    name = (frontmatter_field(text, "name") or "").strip().strip("\"'")
    if not _SKILL_NAME.fullmatch(name):
        add("R-15", 1, 1, f"name {name!r} is not 1-64 chars of [a-z0-9-]")


def _lint_skill_structure(entry: Entry, text: str, mcp_vocab: Dict[str, Set[str]],
                          add: Callable[..., None]) -> None:
    """R-34, R-36, R-37 and the R-39 / R-43 assists for one SKILL.md."""
    body = body_start(text)
    root = entry.repo_dir
    if root is not None:
        # R-34: a reference that links on to a file SKILL.md never names. Onward references count
        # markdown links only: a backticked path in a reference doc is a mention.
        direct = references(entry.path, text, root)
        named = {p.resolve() for _, p in direct}
        for n, ref in direct:
            data = read_bytes(ref)
            if data is None:
                continue
            onward = references(ref, data.decode("utf-8", "replace"), root, ticked=False)
            leaves = [leaf.relative_to(root).as_posix() for _, leaf in onward if leaf.resolve() not in named]
            if leaves:
                add("R-34", n, len(leaves), f"{ref.relative_to(root).as_posix()} references "
                                            f"{', '.join(leaves)} - not referenced from SKILL.md")
        for n, script, missing in unnamed_imports(entry.path, text, root):
            add("R-43", n, len(missing), f"{script} imports {', '.join(missing)} - not named in SKILL.md")

    steps = _workflow_steps(text, body)
    if len(steps) >= LONG_WORKFLOW_STEPS and not any(_CHECKBOX.match(l) for l in text.splitlines()):
        add("R-39", steps[0], len(steps), f"{len(steps)} top-level steps, no copyable checklist")

    for n, line in unfenced_lines(text):
        if n < body:
            continue
        # Inline code is read here: it is what gets copied.
        rel_paths = _REL_PATH.findall(_DRIVE_PATH.sub(" ", line))
        host = _DRIVE_PATH.findall(line) + [p for p in rel_paths if _VENV_PATH.search(p)]
        local = [p for p in rel_paths if not _VENV_PATH.search(p)]
        if host:
            add("R-36", n, len(host), line, cap_as="consider")
        if local:
            add("R-36", n, len(local), line, cap_as="violation")
        bare = {t for t in TICKED.findall(line) if t in mcp_vocab and not any(q in line for q in mcp_vocab[t])}
        if bare:
            add("R-37", n, len(bare), line)


def _workflow_steps(text: str, body: int) -> List[int]:
    """Line numbers of the top-level steps: numbered headings, else the longest numbered list."""
    lines = [(n, l) for n, l in unfenced_lines(text) if n >= body]
    heads = [n for n, l in lines if _STEP_HEADING.match(l)]
    if heads:
        return heads
    best: List[int] = []
    run: List[int] = []
    for n, l in lines:
        if _STEP_ITEM.match(l):
            run.append(n)
        elif l.strip() and not l.startswith((" ", "\t")):
            best, run = max(best, run, key=len), []
    return max(best, run, key=len)


def _lint_paragraph_rules(entry: Entry, lines: List[Tuple[int, str]], raw_lines: List[str], secs: List[dict],
                          audiences: Dict[str, dict], add: Callable[..., None]) -> None:
    """R-16 contradictions and R-17 unmarked vendor paragraphs."""
    polarity: Dict[str, Dict[str, int]] = {}
    for n, line in lines:
        for modal, phrase in _MODAL.findall(line):
            sign = "+" if modal.lower() in ("always", "must") else "-"
            polarity.setdefault(phrase.lower(), {}).setdefault(sign, n)
    for _phrase, signs in sorted(polarity.items()):
        if len(signs) == 2:
            first = min(signs.values())
            add("R-16", first, 1, raw_lines[first - 1])

    all_markers = [mk for c in audiences.values() for mk in c.get("markers", [])]
    para: List[Tuple[int, str]] = []
    for n, line in lines + [(0, "")]:
        if line.strip():
            para.append((n, line))
            continue
        if para and audience_at(para[0][0], entry.audience, secs) == NEUTRAL:
            joined = " ".join(l for _, l in para)
            named = [a for a, c in audiences.items() if audience_terms(c).search(joined)]
            if len(named) == 1 and not any(mk in joined for mk in all_markers):
                terms = audience_terms(audiences[named[0]])
                anchor = next((m for m, l in para if terms.search(l)), para[0][0])
                add("R-17", anchor, 1, raw_lines[anchor - 1])
        para = []

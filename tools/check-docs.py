"""Checks that the docs and source comments say what is true now.

    py -3.13 tools/check-docs.py

Runs in CI. Each check prints PASS or FAIL with every offending line:

1. **Every relative markdown link resolves.** Two forms that do not exist on
   disk are allowed because the site that renders them resolves them:
   GitHub's `../../releases` from a repo-root README, and the Archipelago
   webhost's `../player-options` from a world's docs.

2. **No member carries two `<summary>` elements.** Only the first binds; a
   second one is a doc comment left behind when a member moved, and it
   describes whatever now sits underneath.

3. **No `file:line` citations in source comments.** Line numbers drift away
   from what they cite. Name the symbol or the section heading instead.

4. **Stated versions agree with the manifest.** Any "Archipelago x.y.z" in a
   doc must be the minimum version in archipelago.json.

5. **Comments describe the code, not its history.** Comment and docstring
   text in src/, apworld/alttl/ and tools/ may not carry dates, people,
   release numbers, past-tense history phrasing, or the retired rule that
   ids and names never move (see HISTORY). Consecutive comment lines are
   joined before matching, so a phrase that wraps onto the next line is
   still caught. git log holds the history; a hand-tested fact points at
   proven-requirements.json or the test that pins it. Code and string
   literals are not scanned.
"""
from __future__ import annotations

import ast
import io
import json
import pathlib
import re
import sys
import tokenize

REPO = pathlib.Path(__file__).resolve().parent.parent

#: Directories whose contents are not ours, or are build output.
SKIP_DIRS = ("Archipelago", "bin", "obj", "node_modules", "__pycache__",
             "testserver", "dist", "release-test", "release-final",
             ".git", ".pytest_cache")

#: Link targets that do not exist on disk and are still correct: GitHub
#: resolves `../../releases` from a repo-root README, and the Archipelago
#: webhost resolves `../player-options` from a world's game page.
ALLOWED_UNRESOLVED = ("../../releases", "../player-options")

LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
CITATION = re.compile(r"[\w./-]+\.(?:md|cs|py|json|yml|yaml):\d+")

#: Where check_history reads comments.
HISTORY_ROOTS = ("src", "apworld/alttl", "tools")

#: Comment text that records history instead of describing the code.
#: "be used to" / "being used to" mean "employed to" and are allowed.
HISTORY = (
    ("a date", re.compile(r"\b20\d\d-\d\d-\d\d\b")),
    ("a person", re.compile(r"\bdroha\b", re.I)),
    ("a release number",
     re.compile(r"\b(?:0\.[0-5]\.\d+|1\.\d+\.\d+)\b(?![\w.-]*\.json)")),
    ("past-tense history",
     re.compile(r"(?<!\bbe )(?<!\bbeing )\bused to\b", re.I)),
    ("a comment about a comment",
     re.compile(r"\bthis (?:comment|docstring)\b|\bcomment said\b", re.I)),
    ("the retired frozen-id rule",
     re.compile(r"MUST NEVER MOVE|\bseeds? (?:already )?in flight\b"
                r"|\bnever be (?:regenerated|rewritten)\b"
                r"|\bcannot be regenerated\b|\bFROZEN once shipped\b", re.I)),
)


def _ours(path: pathlib.Path) -> bool:
    return not any(part in SKIP_DIRS for part in path.relative_to(REPO).parts)


def _walk(pattern: str):
    return sorted(p for p in REPO.rglob(pattern) if _ours(p))


def check_links() -> list[str]:
    """Every relative markdown link must resolve to something on disk."""
    problems = []
    for doc in _walk("*.md"):
        for n, line in enumerate(
                doc.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for target in LINK.findall(line):
                if target.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                if target in ALLOWED_UNRESOLVED:
                    continue
                # A leading slash is a webhost-absolute path, e.g.
                # /games/<game>/player-options. Not ours to resolve.
                if target.startswith("/"):
                    continue
                landing = (doc.parent / target.split("#")[0]).resolve()
                if not landing.exists():
                    rel = doc.relative_to(REPO).as_posix()
                    problems.append(f"{rel}:{n}: broken link -> {target}")
    return problems


def check_summaries() -> list[str]:
    """No member may carry more than one <summary>.

    A run of contiguous /// lines documents exactly one member. Two summaries
    in that run means one of them was orphaned by a member that moved.
    """
    problems = []
    for source in _walk("*.cs"):
        lines = source.read_text(encoding="utf-8", errors="replace").splitlines()
        run: list[int] = []
        for i, line in enumerate(lines):
            if line.strip().startswith("///"):
                run.append(i)
                continue
            if run:
                count = sum(1 for j in run if "<summary>" in lines[j])
                if count > 1:
                    rel = source.relative_to(REPO).as_posix()
                    problems.append(
                        f"{rel}:{run[0] + 1}: {count} <summary> elements on one "
                        f"member ({lines[i].strip()[:60]})")
            run = []
    return problems


def check_citations() -> list[str]:
    """Comments must not cite a file by line number."""
    problems = []
    for pattern in ("*.cs", "*.py"):
        for source in _walk(pattern):
            if source.name == pathlib.Path(__file__).name:
                continue
            for n, line in enumerate(
                    source.read_text(encoding="utf-8",
                                     errors="replace").splitlines(), 1):
                stripped = line.strip()
                commentish = stripped.startswith(("//", "/", "#", "*"))
                if not (commentish or '"""' in line):
                    continue
                for hit in CITATION.findall(line):
                    rel = source.relative_to(REPO).as_posix()
                    problems.append(
                        f"{rel}:{n}: cites {hit} by line number. Name the "
                        f"symbol or the section heading instead.")
    return problems


def _cs_comments(text: str):
    """(line, text) for each line of C# comment, /* */ blocks included."""
    in_block = False
    for n, line in enumerate(text.splitlines(), 1):
        if in_block:
            yield n, line
            in_block = "*/" not in line
            continue
        for marker in ("//", "/*"):
            i = line.find(marker)
            # An odd number of quotes before the marker puts it in a string.
            if i >= 0 and line[:i].count('"') % 2 == 0:
                yield n, line[i:]
                in_block = marker == "/*" and "*/" not in line[i + 2:]
                break


def _py_comments(text: str):
    """(line, text) for each # comment and each docstring line."""
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.COMMENT:
                yield tok.start[0], tok.string
        tree = ast.parse(text)
    except (tokenize.TokenError, SyntaxError):
        return
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc is not None:
                start = node.body[0].lineno
                for k, line in enumerate(doc.splitlines()):
                    yield start + k, line


def _shell_comments(text: str):
    """(line, text) for each whole-line # comment in .sh or .ps1."""
    for n, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#") and not stripped.startswith("#!"):
            yield n, stripped


#: The comment markers stripped from each line before lines are joined.
MARKER = re.compile(r"^\s*(?:/{2,}|/\*+|\*+/?|#+)?\s*|\s*\*/\s*$")


def _comment_blocks(lines):
    """Join (line, text) pairs on consecutive lines into whole comments.

    Yields (text, starts): the comment as one string with its markers
    stripped and each line break turned into a space, and the offset in
    that string where each source line begins, as (offset, line) pairs. A
    phrase that wraps onto the next line is then one match.
    """
    text, starts, last = "", [], None
    for n, line in lines:
        if last is not None and n != last + 1:
            yield text, starts
            text, starts = "", []
        piece = " ".join(MARKER.sub("", line).split())
        if text and piece:
            text += " "
        starts.append((len(text), n))
        text += piece
        last = n
    if starts:
        yield text, starts


def history_hits(text: str, reader) -> list[tuple[int, str, str]]:
    """(line, what, excerpt) for each HISTORY match in the comments of text."""
    hits = {}
    for block, starts in _comment_blocks(reader(text)):
        for what, pattern in HISTORY:
            for match in pattern.finditer(block):
                line = max(n for at, n in starts if at <= match.start())
                hits.setdefault(line, (what, block[max(0, match.start() - 30):
                                                   match.end() + 30]))
    return [(line, what, excerpt)
            for line, (what, excerpt) in sorted(hits.items())]


def check_history() -> list[str]:
    """Comment and docstring text must not record history (HISTORY)."""
    readers = {".cs": _cs_comments, ".py": _py_comments,
               ".sh": _shell_comments, ".ps1": _shell_comments}
    problems = []
    for root in HISTORY_ROOTS:
        for source in sorted((REPO / root).rglob("*")):
            reader = readers.get(source.suffix)
            if reader is None or not source.is_file() or not _ours(source):
                continue
            rel = source.relative_to(REPO).as_posix()
            text = source.read_text(encoding="utf-8", errors="replace")
            for n, what, excerpt in history_hits(text, reader):
                problems.append(f"{rel}:{n}: comment carries {what}: {excerpt}")
    return problems


def check_declared_versions() -> list[str]:
    """Prose that spells out a version must agree with the manifest."""
    manifest = json.loads(
        (REPO / "apworld" / "alttl" / "archipelago.json").read_text(encoding="utf-8"))
    minimum = manifest["minimum_ap_version"]

    problems = []
    # Any "Archipelago <x.y.z>" in a doc must be the version we declare.
    wanted = re.compile(r"Archipelago \*{0,2}(\d+\.\d+\.\d+)")
    for doc in _walk("*.md"):
        for n, line in enumerate(
                doc.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for found in wanted.findall(line):
                if found != minimum:
                    rel = doc.relative_to(REPO).as_posix()
                    problems.append(
                        f"{rel}:{n}: says Archipelago {found}, but "
                        f"archipelago.json declares {minimum}")
    return problems


CHECKS = (
    ("markdown links resolve", check_links),
    ("one <summary> per member", check_summaries),
    ("no file:line citations", check_citations),
    ("declared versions agree", check_declared_versions),
    ("comments describe the code, not its history", check_history),
)


def main() -> int:
    failed = 0
    for name, check in CHECKS:
        problems = check()
        if problems:
            failed += len(problems)
            print(f"FAIL: {name}", flush=True)
            for problem in problems:
                print(f"  {problem}", flush=True)
        else:
            print(f"PASS: {name}", flush=True)

    if failed:
        print(f"\n{failed} documentation problem(s).", flush=True)
        return 1
    print("\nDone: the docs check out.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Fail when prose added since a base ref uses a GLOSSARY.md _Avoid_ word.

Usage: scripts/check-glossary.py [base-ref]   (default: origin/main)

Only added lines are checked (`git diff <base>...HEAD`), so older wording is
left for its own rename. Only prose is read: Markdown, comments, docstrings,
Vue template text and string literals with a space in them. Code names such
as `account` or `ScoreBoard` pass. An _Avoid_ entry with a qualifier, such as
"Round (alone)", needs judgement and is left to review. Add `glossary-ok` to a
line that must keep the word.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GLOSSARY = ROOT / "GLOSSARY.md"
SKIP_FILES = {"GLOSSARY.md", "scripts/check-glossary.py"}
CODE_SUFFIXES = (".py", ".ts", ".js", ".vue", ".sh")
STRING = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)""")


def read_glossary() -> tuple[list[str], dict[str, str]]:
    """The glossary terms, and each unqualified _Avoid_ word mapped to its term."""
    terms: list[str] = []
    avoid: dict[str, str] = {}
    for line in GLOSSARY.read_text().splitlines():
        heading = re.match(r"\*\*(.+?)\*\*:", line)
        if heading:
            terms.append(heading.group(1))
        elif line.startswith("_Avoid_:") and terms:
            for word in line.removeprefix("_Avoid_:").split(","):
                word = word.strip()
                if word and "(" not in word:
                    avoid[word.lower()] = terms[-1]
    return terms, avoid


def word_pattern(word: str) -> re.Pattern[str]:
    # Lower case or a leading capital, never mixed case, so code names pass
    forms = {word, word[:1].upper() + word[1:]}
    # A word in a path such as /account is a route, not prose
    return re.compile(r"(?<![\w/-])(" + "|".join(map(re.escape, sorted(forms))) + r")(?![\w/-])")


def spaced_strings(code: str) -> str:
    return " ".join(s for s in STRING.findall(code) if " " in s)


def prose_lines(path: str, lines: list[str]) -> dict[int, str]:
    """The prose on each line of a file, by 1-based line number."""
    if path.endswith(".md"):
        return {i: line for i, line in enumerate(lines, 1)}
    if not path.endswith(CODE_SUFFIXES):
        return {}
    prose: dict[int, str] = {}
    section = "script" if not path.endswith(".vue") else None
    in_block = False  # inside /* */, <!-- --> or a Python docstring
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if path.endswith(".vue"):
            if re.match(r"<(script|style|template)\b", stripped) and not line.startswith(" "):
                section = re.match(r"<(\w+)", stripped).group(1)
            if section == "style":
                continue
        if in_block:
            prose[i] = line
            if any(end in line for end in ("*/", "-->", '"""')):
                in_block = False
            continue
        if path.endswith(".py") and stripped.count('"""') == 1:
            prose[i], in_block = line, True
            continue
        if stripped.startswith(("/*", "<!--")) and not any(end in line for end in ("*/", "-->")):
            prose[i], in_block = line, True
            continue
        if path.endswith(".vue") and section == "template":
            text = re.sub(r"\{\{.*?\}\}", " ", line)
            prose[i] = re.sub(r"<[^>]*>", " ", text)
            continue
        code, comment = line, ""
        marker = "#" if path.endswith((".py", ".sh")) else "//"
        bare = STRING.sub(lambda m: "x" * len(m.group(0)), line)
        if marker in bare:
            at = bare.index(marker)
            code, comment = line[:at], line[at:]
        if stripped.startswith(("*", "/*")):
            code, comment = "", line
        prose[i] = comment + " " + spaced_strings(code)
    return prose


def added_lines(base: str) -> dict[str, list[int]]:
    diff = subprocess.run(
        ["git", "diff", "--unified=0", "--no-color", f"{base}...HEAD"],
        cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout
    added: dict[str, list[int]] = {}
    path = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@") and path:
            start, _, count = re.search(r"\+(\d+)(,(\d+))?", line).groups()
            added.setdefault(path, []).extend(range(int(start), int(start) + int(count or 1)))
    return added


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "origin/main"
    terms, avoid = read_glossary()
    # Longest terms first so multi-word terms ("Lane Queue") match ahead of prefixes ("Lane")
    term_pattern = re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, sorted(terms, key=len, reverse=True))) + r")(?![\w-])", re.I)
    checks = [(word_pattern(word), term) for word, term in avoid.items()]
    found = 0
    for path, numbers in added_lines(base).items():
        if path in SKIP_FILES:
            continue
        lines = subprocess.run(["git", "show", f"HEAD:{path}"], cwd=ROOT, capture_output=True, text=True).stdout
        lines = lines.splitlines()
        prose = prose_lines(path, lines)
        for n in numbers:
            if n not in prose or "glossary-ok" in lines[n - 1]:
                continue
            text = prose[n]
            # "Queue" inside the term "Lane Queue" is the term, not the _Avoid_ word
            term_spans = [m.span() for m in term_pattern.finditer(text)]
            for regex, term in checks:
                match = next((m for m in regex.finditer(text) if not any(
                    s <= m.start() and m.end() <= e and e - s > m.end() - m.start() for s, e in term_spans
                )), None)
                if match:
                    found += 1
                    print(f"{path}:{n}: \"{match.group(1)}\" is an _Avoid_ word; use {term} (GLOSSARY.md)")
    if found:
        print(f"\n{found} glossary issue(s). Reword, or add `glossary-ok` to a line that must keep the word.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())

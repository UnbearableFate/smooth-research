"""The commands the role cards, the guides, the skills and the host notes tell agents to run exist (design 12-01, G4): each single-line
`rl ...` command is read by this version's parser, so its subcommand, its options and its choices are known. A command
that is written as a pattern (T-x|D-y, <commit>, [--optional ..]) is read with the first alternative, the placeholder
as a word and the brackets taken off; a command that leaves out a required argument on purpose (a fragment) is
fine, an option or a subcommand the CLI does not have is not. The shell layer's `rl setup` is for bin/rl, not the CLI."""

from __future__ import annotations

import io
import re
import shlex
from contextlib import redirect_stderr
from pathlib import Path


from smooth_research import cards, guides
from smooth_research.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
SPAN = re.compile(r"`(?:\{\{rl\}\}|rl) ([^`]+)`")
LINE = re.compile(r"^\s*(?:[$>]\s*)?(?:\{\{rl\}\}|rl) (.+)$", re.MULTILINE)
SKIP = ("setup", "--help", "-h")  # setup is the launcher's, and --help ends in argparse's own exit


def sources() -> list[tuple[str, str]]:
    out = [(f"cards.{name}", getattr(cards, name)) for name in dir(cards)
           if name.isupper() and isinstance(getattr(cards, name), str)]
    out += [(f"guides.{g.topic}", "\n".join([g.text, *g.host.values()])) for g in guides.GUIDES]
    for path in sorted([*(ROOT / "plugin" / "skills").rglob("*.md"), *(ROOT / "hosts").rglob("*.md")]):
        out.append((str(path.relative_to(ROOT)), path.read_text(encoding="utf-8")))
    return out


def argv_of(text: str) -> list[str] | None:
    """The words of a command written in prose or as a pattern, or None when it cannot be read as one."""
    text = re.sub(r"\[([^\[\]]*)\]", lambda m: m.group(1) if m.group(1).lstrip().startswith("-") else "", text)  # [--opt ..]
    text = re.sub(r"<[^<>\n]*>", "X", text)  # <commit|D-x>
    text = re.sub(r"(?<=\w)\|[\w.#-]+", "", text)  # T-x|D-y, pass|fail: the first
    text = text.split(" | ")[0].split(" # ")[0].split("  (")[0]  # a pipe, a comment, a remark after the command
    try:
        words = shlex.split(text.replace("…", ".."))
    except ValueError:
        return None
    return [w for w in words if w not in ("..", "...", "--help", "-h")]  # `rl task test --help`: the command must exist


def commands() -> list[tuple[str, str, list[str]]]:
    found = []
    for where, text in sources():
        for pattern in (SPAN, LINE):
            for m in pattern.finditer(text):
                if re.search(r"[a-z)]\. [A-Z]", m.group(1)):  # a span that runs on into the next sentence is prose
                    continue
                words = argv_of(m.group(1))
                if words and words[0] not in SKIP and not words[0].startswith(("=", "(")):
                    found.append((where, m.group(0).strip()[:100], words))
    return found


def check(words: list[str]) -> str | None:
    """None when the parser knows the command; else what it does not know."""
    parser = build_parser()
    err = io.StringIO()
    try:
        with redirect_stderr(err):
            _, extra = parser.parse_known_args(words)
    except SystemExit:
        message = err.getvalue()
        if "the following arguments are required" in message or "expected one argument" in message:
            return None  # a fragment: the rest of the command is left to the reader
        if re.search(r"invalid (int|float) value: '[NX]'", message) or "invalid choice: 'X'" in message:
            return None  # a placeholder (N, <command>) where the parser wants a number or a name
        return message.strip().splitlines()[-1] if message.strip() else "not parsed"
    unknown = [x for x in extra if x.startswith("-")]
    return f"unknown option {unknown[0]}" if unknown else None


def test_there_are_commands_to_check():
    found = commands()
    assert len(found) > 100 and {w[0] for _, _, w in found} >= {"review", "task", "run", "tree", "pack", "inbox"}


def test_every_command_the_cards_skills_and_host_notes_tell_to_run_is_known_to_the_parser():
    bad = []
    for where, shown, words in commands():
        problem = check(words)
        if problem:
            bad.append(f"{where}: `{shown}` -> {problem}")
    assert not bad, "\n".join(bad)


def test_the_check_notices_a_command_that_does_not_exist():
    assert check(["review", "request", "T-x", "--no-such-option", "y"]) is not None
    assert check(["no-such-command"]) is not None
    assert check(["task", "no-such-action", "T-x"]) is not None
    assert check(["task", "deliver", "T-x", "--conclusion", "c"]) is None  # a fragment is fine

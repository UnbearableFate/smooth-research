"""How many commands each role runs to get its current work (design 2026-12-07, 4.3): the whole hypothesis flow of
tests/flow.py is driven through the CLI, and for each role we count

  pack        one `rl pack` at the start of each session of the role (one per role here),
  inbox_item  one `rl inbox --item N` for each distinct handoff the role receives in the flow (read from the inbox after
              every command), and
  help        one `--help` for each distinct command the role runs with an option its card does not spell out (the options
              of a command are read from the flow's own calls; a command the card does not show at all counts too).

It is run against the cards of a commit (the default: the working tree's) so the numbers before and after a change of the
cards can be compared:

    uv run python tests/measure_commands.py            # the cards as they are now
    uv run python tests/measure_commands.py a61000f    # the cards of that commit

The output is JSON on stdout; nothing is asserted here (test_cards.py asserts the cards' lengths)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))

import flow  # noqa: E402
import measure_handoffs as m  # noqa: E402

from smooth_research import inbox  # noqa: E402

ROLES = {"coordinator": "coordinator", "scientist-H1": "scientist", "researcher-T-0002": "researcher",
         "reviewer-RV-0001": "reviewer", "reviewer-RV-0002": "reviewer"}
# commands left off the cards on purpose (design 2026-12-07, 4.1): the project-level phase; flow.py uses it only to put its task
# in one. They are listed, not counted.
LEFT_OFF = ("phase",)
GROUPS_WITH_ACTIONS = {"task", "review", "run", "tree", "hypothesis", "experiment", "request", "phase", "advise",
                       "agent", "session", "compute", "evidence", "paper"}


def cards_of(commit: str | None) -> types.ModuleType:
    """The cards module of a commit, or of the working tree."""
    if not commit:
        from smooth_research import cards
        return cards
    source = subprocess.run(["git", "show", f"{commit}:src/smooth_research/cards.py"], cwd=ROOT, check=True,
                            capture_output=True, text=True).stdout
    module = types.ModuleType("old_cards")
    exec(compile(source, f"cards@{commit}", "exec"), module.__dict__)
    return module


def card_text(cards: types.ModuleType, role: str) -> str:
    return " ".join(cards.card(role).split())


def covered(text: str, group: str, action: str | None, options: set[str]) -> bool:
    """Whether the card shows the command with each of these options (in one `rl group action ..` span)."""
    head = f"rl {group}" + (f" {action}" if action else "")
    spans = re.findall(r"`" + re.escape(head) + r"((?:[^`]|\n)*)`", text)
    shown = {o for span in spans for o in re.findall(r"--[a-z][a-z-]*", span)}
    return bool(spans) and options <= shown


def commands_in(output: str) -> set[str]:
    """The `rl ..` commands a command's output names as next steps (design 2026-12-08, 2.6): the `next:` lines of its text,
    or the `next` list of its JSON; each from `rl` to the next ; ( ) or the end of the line."""
    try:
        data = json.loads(output)
        lines = [f"next: {x}" for x in data.get("next") or []] if isinstance(data, dict) else []
    except ValueError:
        lines = output.splitlines()
    found = set()
    for line in lines:
        if line.startswith("next: "):
            found.update(m.strip() for m in re.findall(r"\brl [a-z][^;()\n]*", line))
    return found


def pack_commands(pack: str) -> set[str]:
    """The commands the "Next" block of a pack and its schedule line name (what a session that reads its pack is shown)."""
    found, in_next = set(), False
    for line in pack.splitlines():
        if line.startswith("## "):
            in_next = line == "## Next"
        if in_next or line.startswith("to schedule one:"):
            found.update(m.strip() for m in re.findall(r"\brl [a-z][^;()\n]*", line))
    return found


def drive(store, run) -> tuple[list[tuple[str | None, list[str]]], dict[str, set], dict[str, list]]:
    """The whole hypothesis flow of tests/flow.py through `run` (a rl runner: (args, who=) -> (code, out, err)), with every
    call kept, the handoffs each role is seen to have after each one, and the commands each role was shown, each with the
    number of calls made when it was shown (so that tally credits a command only with what came before it):
      - the `next:` lines a command printed to the role that ran it (what a session reads in its own output);
      - the `cmd` of an item the role has in its inbox (a card need not spell out what `rl inbox --item N` prints:
        design 2026-12-07, advisor and direct tree edits, 6.1);
      - the commands in the pack's "Next" block and schedule line, of the role's first pack that has any: one `rl pack`
        at the start of its session. Later packs are not read: what comes after is in the outputs of its own commands."""
    calls: list[tuple[str | None, list[str]]] = []
    seen: dict[str, set] = {who: set() for who in ROLES}
    named: dict[str, list] = {who: [] for who in ROLES}
    packed: set[str] = set()

    def rl(*args, who=None):
        calls.append((who, [str(a) for a in args]))
        out = run(*args, who=who)
        stamp = len(calls)  # what is shown from here on is known to the calls after this one
        if who in named:  # what the command printed as next steps is shown to the role that ran it
            named[who] += [(stamp, c) for c in sorted(commands_in(out[1]))]
        flow.gitops.new_epoch()
        flow.gitops.warm(store)
        with store.read() as tx:
            for name in ROLES:
                for item in inbox.for_recipient(tx, store.project.config, name):
                    seen[name].add((item.type, item.subject))
                    named[name].append((stamp, item.cmd))
        for name in ROLES:
            if name in packed:
                continue
            code, text, _ = run("pack", who=name)
            shown = pack_commands(text) if code == 0 else set()
            if shown:  # its first pack with a next step: the one it reads at the start of its session
                packed.add(name)
                named[name] += [(stamp, c) for c in sorted(shown)]
        return out
    flow.concluded(store, rl)
    return calls, seen, named


def tally(calls, seen, cards: types.ModuleType, named: dict[str, list] | None = None) -> dict:
    """The counts of a driven flow against the cards: per role and in all. A command is covered when, at the call that
    runs it, the card spells it out with those options or the role had been shown it before (drive: `named`)."""
    out: dict[str, dict] = {}
    for who, role in ROLES.items():
        card = card_text(cards, role)
        commands: dict[tuple[str, str | None], set[str]] = {}
        every: set[str] = set()
        for index, (caller, args) in enumerate(calls):
            if caller != who:
                continue
            words = [a for a in args if a != "--json"]
            if not words or words[0] in ("pack", "inbox"):
                continue
            action = words[1] if words[0] in GROUPS_WITH_ACTIONS and len(words) > 1 and not words[1].startswith("-") \
                else None
            options = {a for a in words if a.startswith("--")}
            commands.setdefault((words[0], action), set()).update(options)
            shown = " ".join(f"`{c}`" for c in sorted({c for stamp, c in (named or {}).get(who, ()) if stamp <= index and c}))
            if not covered(card + " " + shown, words[0], action, options):
                every.add(f"rl {words[0]}{' ' + action if action else ''}")
        uncovered = [c for c in sorted(every) if c.split()[1] not in LEFT_OFF]
        out[who] = {"pack": 1, "inbox_item": len(seen[who]), "help": len(uncovered), "commands": len(commands),
                    "uncovered": uncovered, "left_off_the_card": [c for c in sorted(every) if c not in uncovered]}
    out["total"] = {k: sum(v[k] for v in out.values() if k in v) for k in ("pack", "inbox_item", "help", "commands")}
    return out


def measure(commit: str | None = None) -> dict:
    cards = cards_of(commit)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for key in ("SMOOTH_RESEARCH_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            os.environ[key] = str(base / key.lower())
        for key in ("HERDR_ENV", "HERDR_PANE_ID", "HERDR_TAB_ID", "HERDR_WORKSPACE_ID", "SMOOTH_RESEARCH_SESSION",
                    "SMOOTH_RESEARCH_SESSION_INSTANCE"):
            os.environ.pop(key, None)
        for key, value in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.org"),
                           ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.org")):
            os.environ[key] = value
        store = m._project(base / "flow")
        calls, seen, named = drive(store, m._rl(m._capture()))
    return tally(calls, seen, cards, named)


if __name__ == "__main__":
    print(json.dumps(measure(sys.argv[1] if len(sys.argv) > 1 else None), indent=1))

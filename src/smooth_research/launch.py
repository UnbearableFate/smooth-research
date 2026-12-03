"""Starting a session's agent in a herdr tab, and the dialogs on its screen.

The agent runs in its own tab, with the environment that names its project, session and checkout, and with the
command line its entry and role call for. A host's question whether to trust the folder rl opened the session
in is answered by rl; any other dialog is recorded as the session needing a decision, which the coordinator
answers (rl agent answer), or the user for the coordinator's own session.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from . import adapters, herdr, switch, usage
from .project import ENV_CHECKOUT, ENV_PROJECT, agent_args
from .roles import ENV_SESSION_INSTANCE, ENV_SESSION
from .store import Store
from .util import RLError, digest_bytes, short

# The folder trust question of each host: the text that marks it and the option that trusts the folder. rl answers
# it only for the folder it opened the session in: the session's worktree, or the project root, which the user
# trusted when starting the coordinator there.
TRUST_QUESTIONS = {"claude": ("Quick safety check", "Yes, I trust this folder"),
                   "codex": ("Trust this folder?", "Trust and continue")}
SELECTED = ("❯", "›", "▶", ">")
# What a host shows while it still starts (Codex: its MCP servers) though herdr already sees it ready: a prompt typed
# then only waits in its queue, and shows no working state herdr could confirm
STARTING = {"codex": "Waiting for startup"}
# The question a host asks after /new in a git checkout before it starts the new conversation, and the option that
# keeps the folder rl opened the session in. herdr sees the agent idle there: a prompt typed then only answers the
# question, and is lost
NEW_CONVERSATION = {"codex": ("Where should the new conversation run?", "Use current Git worktree")}
# Dialogs a host shows that herdr does not recognize (it sees the agent idle, and what is typed then goes to the
# dialog), by the text that marks them: Codex's review of new or changed hooks, and its question after /new
UNSEEN = {"codex": ("Hooks need review", NEW_CONVERSATION["codex"][0])}
# The footer a host shows under its prompt box when it takes prompts: no dialog is open then, whatever the
# transcript above quotes (an agent that read another's dialog shows its text).
TAKES_PROMPTS = {"codex": "? for shortcuts"}


# The command that shows a host's session id on its screen without calling its model, and the line that holds it:
# for a Codex session herdr reports no id for (without herdr's Codex integration, or before the first turn of a
# conversation, when the integration's hook reports it)
STATUS = {"codex": ("/status", re.compile(r"^\s*Session:\s+([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\s*$", re.MULTILINE))}
# Lines of Codex's /status that name the signed-in user: not quoted from a screen into notes and records
PRIVATE = re.compile(r"^(\s*(?:Account|ChatGPT workspace):).*$", re.MULTILINE)


def status_id(name: str, host: str, wait: float = 10.0, every: float = 2.0) -> str | None:
    """The session id the host's status command shows (Codex: /status), typed into an agent that is ready and at no
    dialog; None for a host without one, or when it showed none within wait seconds. A Codex that herdr already
    sees ready may not have set up its session yet: its status then shows no id, and is asked again every few
    seconds."""
    command, pattern = STATUS.get(host, (None, None))
    if not command:
        return None
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        before = len(pattern.findall(herdr.read(name)))  # an earlier status on the screen does not count
        if herdr.prompt(name, command):
            return None
        again = min(deadline, time.monotonic() + every)
        while time.monotonic() < again:
            found = pattern.findall(herdr.read(name))
            if len(found) > before:
                return found[-1]
            time.sleep(0.25)
    return None


def redact(screen: str) -> str:
    """A screen without the lines that name the signed-in user."""
    return PRIVATE.sub(r"\1 (not quoted)", screen)


# A host stopped by its usage limit says so at the bottom of its pane (design 2026-11-30 bugfix 010-012, 5.1). The
# texts are the hosts' own (Claude Code 2.1: "You've hit your limit", "... session limit", "... weekly limit", the
# monthly spend limit, older "usage limit reached"; Codex 0.17: "You've hit your usage limit"); the recovered text is
# what Claude Code types itself when the limit resets.
LIMITED = {"claude": re.compile(r"You[’']ve hit your (?:[\w-]+ )*limit|usage limit reached|limit reached\s*[·∙|]",
                                re.IGNORECASE),
           "codex": re.compile(r"You[’']ve hit your usage limit", re.IGNORECASE)}
RECOVERED = re.compile(r"usage limit has reset|limit has reset", re.IGNORECASE)
LIMIT_LINES = 12  # how far up from the bottom of the pane a limit's text counts


def limited(host: str | None, screen: str) -> str | None:
    """The limit text at the bottom of the pane when the host shows it and no recovery below it; else None."""
    pattern = LIMITED.get(host or "")
    lines = [x for x in screen.splitlines() if x.strip()][-LIMIT_LINES:]
    if pattern is None or not lines:
        return None
    hit = max((n for n, x in enumerate(lines) if pattern.search(x)), default=None)
    if hit is None or any(RECOVERED.search(x) for x in lines[hit:]):
        return None
    return " ".join(lines[hit].split())[:300]


def unseen(host: str | None, screen: str) -> str | None:
    """The dialog at the bottom of the screen that herdr does not recognize as one, if any: never while the host
    shows its prompt box, and not text quoted higher up in the transcript (Codex trial, 11-25)."""
    lines = [x for x in screen.splitlines() if x.strip()]
    footer = TAKES_PROMPTS.get(host or "")
    if footer and any(footer in x for x in lines[-3:]):
        return None
    bottom = "\n".join(lines[-15:])
    return next((d for d in UNSEEN.get(host or "", ()) if d in bottom), None)


# -- which rl the project uses (design 2026-11-30, 4.2) -----------------------------------------------------------
# research/state/rl holds one line: the bin/rl of the plugin the project chose. Every bin/rl forwards to it before
# doing anything (plugin/bin/rl); rl start and rl upgrade --use-this write it, and the first command that writes
# records writes it when it is missing or unusable. A state file, not a record: no schema.
PIN = "rl"
ENV_RL = "SMOOTH_RESEARCH_RL"  # set by bin/rl to itself
ENV_ARRIVED = "SMOOTH_RESEARCH_ARRIVED_FROM"  # set by bin/rl to the bin/rl that forwarded to it, read once
ARRIVED_FROM: str | None = None  # the bin/rl that forwarded this command here (cli.main takes it from the env)


def take_arrived() -> None:
    """Read and remove the forwarding source from the environment, so no child process inherits it."""
    global ARRIVED_FROM
    ARRIVED_FROM = os.environ.pop(ENV_ARRIVED, None) or None


def own_rl() -> str | None:
    """The bin/rl that started this process, when a plugin's bin/rl did."""
    return os.environ.get(ENV_RL) or None


def pin_path(project) -> Path:
    return project.state_dir / PIN


def rl_build(rl: str) -> str:
    """The build id of the plugin a bin/rl belongs to (its .build-id; 'dev' in a source checkout)."""
    try:
        return (Path(rl).resolve().parent.parent / ".build-id").read_text().strip() or "dev"
    except OSError:
        return "dev"


def unusable(rl: str) -> str | None:
    """Why rl is not a plugin's bin/rl (None when it is): executable, and its package found by the wrapper's own
    rule (the directory above bin/ holds pyproject.toml, else the one above that: a source checkout's plugin/)."""
    path = Path(rl)
    if not path.is_file() or not os.access(path, os.X_OK):
        return f"{rl} is not an executable file"
    root = path.resolve().parent.parent
    package = root if (root / "pyproject.toml").is_file() else root.parent
    if not (package / "src" / "smooth_research" / "cli.py").is_file():
        return f"{rl} is not the bin/rl of a smooth-research plugin (no src/smooth_research/cli.py beside it)"
    return None


def pin_format(rl: str) -> int:
    """The storage format of the records the bin/rl at rl writes: its records_format= line near the top; a launcher
    without one (0.7.0 and before) writes format 1."""
    try:
        with open(rl, encoding="utf-8", errors="replace") as source:
            for _, line in zip(range(80), source):
                found = re.match(r"records_format=(\d+)\b", line)
                if found:
                    return int(found.group(1))
    except OSError:
        pass
    return 1


def read_pin(project) -> tuple[str | None, str | None]:
    """(the rl the project chose, None) when usable; (None, why not) when the file is there but unusable; (None,
    None) when there is none. A pin that writes an older storage format than the project's records (research/state/
    rl-format) cannot open them: it is unusable (design 2026-12-01, 2.2, rule 4)."""
    try:
        rl = pin_path(project).read_text().splitlines()[0].strip()
    except (OSError, IndexError):
        return None, None
    if not rl:
        return None, None
    why = unusable(rl)
    if not why and (mine := pin_format(rl)) < (theirs := switch.read_format(project)):
        why = (f"{rl} writes records in format {mine} and cannot open this project's, which are in format {theirs} "
               "(LatticeDB 0.18)")
    return (None, why) if why else (rl, None)


def write_pin(project, rl: str) -> None:
    from .util import atomic_write
    atomic_write(pin_path(project), (rl + "\n").encode())


def _earlier(project) -> bytes | None:
    try:
        return pin_path(project).read_bytes()
    except OSError:
        return None


def _identity(project) -> tuple[int, int] | None:
    """Which file the pin is, not what it holds: two commands that write the same line write two files."""
    try:
        st = pin_path(project).stat()
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns


def put_back(project, earlier: bytes | None, wrote: tuple[int, int] | None) -> None:
    """The pin as it was (no file if there was none), after a transaction that should have recorded its change failed:
    only while the pin is still the very file this call wrote. A call that never wrote it (the store stayed busy), or one
    whose pin another command replaced meanwhile (even with the same line), puts nothing back."""
    from .util import atomic_write
    if wrote is None or _identity(project) != wrote:
        return
    if earlier is None:
        pin_path(project).unlink(missing_ok=True)
    else:
        atomic_write(pin_path(project), earlier)


def choose(store, rl: str, because: str, only_unusable: bool = False) -> str | None:
    """The project runs on rl from now on: the pin and a project.rl event in one write transaction, so a pin
    change is always recorded, and put back when the transaction fails. Only an error (an Exception) puts it back: an
    interrupt (Ctrl-C) may have come after the commit, when the choice is recorded and standing: then the pin stays as
    written (at worst an event is missing, which is a record lacking, not a pin that contradicts the record).
    only_unusable: only when there is no usable choice (read again under the lock). Returns what the event said, None
    when nothing was changed."""
    project = store.project
    wrote: list[tuple[int, int] | None] = []
    earlier = _earlier(project)
    try:
        with store.write() as tx:
            earlier = _earlier(project)  # as it is under the lock: what a failure puts back
            before, why = read_pin(project)
            if only_unusable and before:
                return None
            note = (f"the project runs on {rl} (build {rl_build(rl)}), {because}"
                    + (f"; before: {before}" if before and before != rl else "")
                    + (f"; its earlier choice was not usable: {why}" if why else ""))
            write_pin(project, rl)
            wrote.append(_identity(project))
            tx.event("project.rl", None, note)
    except Exception:
        if wrote:
            put_back(project, earlier, wrote[0])
        raise
    return note


def ensure_pin(store) -> str | None:
    """A command that wrote records: when the project has no usable choice yet, this rl becomes it. Read first
    without the lock (nearly always the answer); a choice that exists but cannot be used (too old for the records'
    format, or gone) is replaced under the records' write lock and recorded (project.rl); none at all is simply
    written, as before. Raises what went wrong: the caller says it as a warning and the next command that writes
    tries again."""
    project = store.project
    rl = own_rl()
    if rl is None or unusable(rl) or read_pin(project)[0]:
        return None
    if not pin_path(project).exists():
        with store._lock(exclusive=True):  # as every pin writer: the records' write lock
            if not read_pin(project)[0] and not pin_path(project).exists():
                write_pin(project, rl)
                return rl
        return None
    return rl if choose(store, rl, "the project's earlier choice could not be used", only_unusable=True) else None


def differs(rl_a: str, build_a: str, rl_b: str, build_b: str) -> bool:
    """Whether two bin/rl run different code, by the forwarding rule of bin/rl: the same file differs only when
    rebuilt in place (its build id changed); two files differ unless they are builds of one source (the Claude and
    Codex builds of one tree), and two source checkouts (both 'dev') always differ."""
    from .upgrade import same_source
    try:
        same = Path(rl_a).resolve() == Path(rl_b).resolve()
    except OSError:
        same = rl_a == rl_b
    if same:
        return build_a != build_b
    if build_a == "dev" and build_b == "dev":
        return True
    return not same_source(build_a, build_b)


def pin_changed_at(project) -> float:
    """When what the project's rl choice points at last changed: the choice itself, or the chosen plugin's build."""
    rl, _ = read_pin(project)
    times = []
    for path in [pin_path(project)] + ([Path(rl).resolve().parent.parent / ".build-id"] if rl else []):
        try:
            times.append(path.stat().st_mtime)
        except OSError:
            pass
    return max(times, default=0.0)


def rl_command(project=None) -> str:
    """How sessions call rl: the rl the project chose (research/state/rl) when it is usable, else the plugin's
    bin/rl when the plugin started this process, else rl on PATH."""
    if project is not None:
        rl, _ = read_pin(project)
        if rl:
            return rl
    return own_rl() or "rl"


def decide(name: str) -> str:
    """How the coordinator decides a dialog in a session."""
    return (f"decide it: `rl agent dialog {name}` shows it, `rl agent answer {name} \"<option>\" --reason ..` "
            "answers it (only what only the user can decide goes to the user)")


def launch_args(store: Store, entry: adapters.Entry, kind: str, name: str, host_session: str | None,
                resume: bool = False) -> list[str]:
    """The agent's own command-line arguments: model, effort, session id and name (resume: go on with the host's
    conversation host_session instead of starting one, design 2026-11-27 3.2); tools by role (reviewers do not get
    file edit tools, Codex advisors and the tree builder get web search); the subscription usage (usage.py): Claude Code reports it
    through rl's status line, and Codex does not offer a cheaper model in a dialog when it runs low; then
    agents.args.<host> from the configuration."""
    if entry.entry == "claude":
        args = ["--model", entry.model, "--resume" if resume else "--session-id", host_session, "-n", name]
        args += ["--effort", entry.effort] if entry.effort else []
        args += ["--disallowedTools", "Edit,Write,NotebookEdit"] if kind == "reviewer" else []
        args += ["--settings", json.dumps({"statusLine": usage.statusline_setting(rl_command(store.project))})]
    elif entry.entry == "codex":
        args = (["resume", host_session] if resume and host_session else []) + ["-m", entry.model]
        args += ["-c", f'model_reasoning_effort="{entry.effort}"'] if entry.effort else []
        args += ["-c", "notice.hide_rate_limit_model_nudge=true"]
        args += ["--search"] if kind in ("advisor", "tree") else []  # the tree builder judges novelty
    else:
        args = ["--model", entry.model, "--session" if resume else "--session-id", host_session, "--name", name]
        args += ["--thinking", entry.effort] if entry.effort else []
    return args + agent_args(store.project.config, entry.entry)


def herdr_name(store: Store, name: str) -> str:
    """The herdr agent name (and tab label) of a session: herdr takes [a-z][a-z0-9_-]{0,31}, unique on its server,
    so the session name is lowercased behind a tag of the project (four letters of its folder and eight hex digits
    of a digest of its path), and two projects with the same record ids keep apart. Other characters become "_"
    (scientist-H1.1, the scientist of a sub-hypothesis: herdr refuses the dot); a name too long to fit ends in a
    digest of the whole name, so two long siblings do not meet at the cut."""
    root = str(store.project.root.resolve())
    slug = re.sub(r"[^a-z0-9]", "", store.project.root.name.lower())[:4]
    slug = slug if slug[:1].isalpha() else "p" + slug[:3]
    tag = hashlib.blake2b(root.encode(), digest_size=4).hexdigest()
    full = f"{slug}{tag}-{re.sub(r'[^a-z0-9_-]', '_', name.lower())}"
    if len(full) <= 32:
        return full
    return full[:26] + hashlib.blake2b(name.encode(), digest_size=3).hexdigest()


def bound(store: Store, s: dict) -> tuple[str | None, dict | None]:
    """The session's pane and its live agent, when the agent there is still the session's own: herdr reuses pane
    and tab ids after a restart, so an id alone may name another project's agent. (None, None) when the pane holds
    no agent or another one; such a binding is stale, and nothing is done to whatever lives there."""
    pane = s.get("herdr_pane")
    if not pane:
        return None, None
    info = herdr.agent(pane)
    if info is None or (info.get("name") or "") != herdr_name(store, s["name"]):
        return None, None
    return pane, info


def own_tab(store: Store, s: dict) -> str | None:
    """The session's tab when it is still the one rl made for it (by its label), else None. A lookup herdr could not
    answer (a timeout, say) raises: it does not show the tab is gone, so nothing is closed or rebound on it."""
    tab = s.get("herdr_tab")
    if not tab:
        return None
    found = herdr.get("tab", tab)  # None when herdr says it is closed
    mine = herdr_name(store, s["name"])
    if not found or found.get("label") != mine:
        return None
    # and nothing else lives there: every agent in the tab is the session's own (a user's shell may stay)
    panes = herdr.call("pane", "list", "--workspace", found.get("workspace_id") or tab.split(":")[0],
                       timeout=15).get("panes") or []
    for pane in panes:
        if pane.get("tab_id") == tab and pane.get("agent"):
            info = herdr.agent(pane["pane_id"])
            if info is not None and (info.get("name") or "") != mine:
                return None
    return tab


def new_tab(store: Store, s: dict) -> dict:
    """A herdr tab for a session, in its folder, with the environment that names its project, session and checkout."""
    env = {ENV_PROJECT: str(store.project.root), ENV_RL: rl_command(store.project), ENV_SESSION: s["name"], ENV_SESSION_INSTANCE: s["id"],
           **({ENV_CHECKOUT: s["cwd"]} if s.get("cwd") and Path(s["cwd"]) != store.project.root else {})}
    return herdr.new_tab("--cwd", s["cwd"], "--label", herdr_name(store, s["name"]), "--no-focus",
                         *[a for k, v in env.items() for a in ("--env", f"{k}={v}")])


def start_agent(store: Store, s: dict, timeout: int = 90, tab: str | None = None, pane: str | None = None,
                resume: str | None = None) -> dict:
    """Start the session's agent: in the pane given (of the tab given), else in a new tab; in a new conversation,
    or going on with the host's conversation resume (the session's earlier one); answer the host's question
    whether to trust the session's folder. Returns the tab, the pane, the host session id, and why the agent still
    waits when it is not ready (a dialog someone decides): `waiting`, the line that tells a human, and `dialog`, the
    screen the dialog is on ('' when none is: the identity of a dialog is taken from that screen, never from the
    line, design 2026-12-01, B2). When the agent does not start, a tab made here is closed and the error raised."""
    name, entry = s["name"], adapters.Entry.parse(s["entry"])
    agent_name = herdr_name(store, name)
    made = not pane
    if made:
        created = new_tab(store, s)
        tab, pane = created["tab"]["tab_id"], created["root_pane"]["pane_id"]
    host_session = resume or (str(uuid.uuid4()) if entry.entry in ("claude", "pi") else None)
    waiting, shown = None, ""
    try:
        herdr.call("agent", "start", agent_name, "--kind", entry.entry, "--pane", pane, "--timeout", str(timeout * 1000),
                   "--", *launch_args(store, entry, s["role"], name, host_session, resume=bool(resume)),
                   timeout=timeout + 30)
    except RLError as exc:
        if exc.details.get("herdr_code") != "agent_not_ready":
            if made:
                herdr.call("tab", "close", tab, timeout=30)
            raise
        waiting, shown = answer_trust(pane, entry.entry, Path(s["cwd"]), timeout, label=name)
        if not waiting:
            from .sessions import settle  # after the agent started: noting it never makes the opening fail (2.3)

            def trusted(tx):
                tx.event("session.trusted", name, f"answered {entry.entry}'s folder trust question for {s['cwd']}")
            settle(store, trusted)
    if not waiting:
        screen = _until_started(pane, entry.entry, timeout)
        if unseen(entry.entry, screen):
            waiting, shown = f"{name} waits at a dialog herdr does not see ({excerpt(screen)})", screen
    host_session = herdr.session_id(pane) or host_session
    if not host_session and not waiting:
        host_session = status_id(pane, entry.entry)
    return {"tab": tab, "pane": pane, "host_session": host_session, "waiting": waiting, "dialog": shown}


def _until_started(name: str, host: str, timeout: int) -> str:
    """Wait, at most timeout seconds, while the host shows that it still starts, so the first prompt starts a turn.
    The screen then ('' for a host whose screen rl need not read)."""
    marker, deadline = STARTING.get(host), time.monotonic() + timeout
    screen = herdr.read(name) if marker or host in UNSEEN else ""
    while marker and marker in screen and time.monotonic() < deadline:
        time.sleep(0.5)
        screen = herdr.read(name)
    return screen


def answer_trust(name: str, host: str, folder: Path, timeout: int, label: str | None = None) -> tuple[str | None, str]:
    """Answer the host's question whether to trust the folder rl opened the session in, as the coordinator's
    choice. (None, '') once the agent is ready; otherwise (why it still waits, the screen it waits at: '' when it
    shows none, an agent that exited, say): any other dialog is the coordinator's to decide. name: the pane to act on;
    label: the session it is, for the messages."""
    ask = decide(label or name)
    pane, name = name, label or name
    question, accept = TRUST_QUESTIONS.get(host, (None, None))
    screen = ""
    try:
        screen = herdr.read(pane)
        if not question or question not in screen:
            return f"{name} waits at a dialog ({excerpt(screen)}): {ask}", screen
        if not _names(screen, folder):
            return f"{name} waits at a folder trust question that does not name {folder}: {ask}", screen
        problem = select(pane, accept, screen, lambda now: question in now)
        if problem:
            return f"{name} waits at the folder trust question for {folder}; {problem}: {ask}", screen
        herdr.keys(pane, "enter")
        deadline, other = time.monotonic() + timeout, 0
        while time.monotonic() < deadline:
            state = herdr.status(pane)
            if state in ("idle", "done"):
                return None, ""
            if state == "gone":
                return f"{name} exited at the folder trust question; rl session open {name} opens it again", ""
            # blocked on something else for a few looks in a row (not the moment the trust dialog goes away)
            screen = herdr.read(pane) if state == "blocked" else screen
            other = other + 1 if state == "blocked" and question not in screen else 0
            if other >= 6:
                return f"{name} trusted {folder} and now waits at another dialog: {ask}", screen
            time.sleep(0.5)
        return f"{name} trusted {folder} but was not ready within {timeout}s: {ask}", ""
    except RLError as exc:
        return f"{name} waits at a dialog ({exc.message}): {ask}", screen


def _names(screen: str, folder: Path) -> bool:
    """Does the dialog name exactly this folder (absolute or under ~), not a longer path that starts with it?"""
    home = str(Path.home())
    names = [str(folder)] + (["~" + str(folder)[len(home):]] if str(folder).startswith(home + os.sep) else [])
    ends = r"(?=$|[\s,;:)'\"]|\.(?:\s|$))"
    return any(re.search(re.escape(n) + ends, line) for n in names for line in screen.splitlines())


def option_line(screen: str, option: str) -> str | None:
    """The line of a dialog's option: given as its number, or as the start of its text (else any line holding it).
    The lowest such line: the dialog sits at the bottom of the screen, under the conversation, whose text can have
    lines like it (a numbered list, a line that starts with the option's word)."""
    lines = screen.splitlines()[::-1]
    if option.strip().isdigit():
        pattern = re.compile(rf"^\s*(?:[{''.join(SELECTED)}]\s*)?{option.strip()}[.)]\s")
        return next((x for x in lines if pattern.match(x)), None)
    want = " ".join(option.split()).casefold()
    bare = [(x, re.sub(rf"^\s*(?:[{''.join(SELECTED)}]\s*)?(?:\d+[.)]\s*)?", "", x).casefold()) for x in lines]
    return next((x for x, b in bare if b.startswith(want)), None) or next((x for x, b in bare if want in b), None)


def select(target: str, option: str, screen: str, present: Callable[[str], bool]) -> str | None:
    """Move a dialog's selection to the option (down, then up); None once it is selected, else why not. After every
    key the screen is read until the selection has moved: a key shows a moment after it is sent, and deciding on the
    screen from before would press one key too many (Claude Code's two trust options wrap around). present(screen)
    says whether the dialog is still there: once it is gone (answered meanwhile, or closed by its host), no key is
    pressed, since in the input box an arrow key brings back an earlier prompt that the next notice would join."""
    if option_line(screen, option) is None:
        return f"no option '{option}' on the screen of {target}"
    for key in ["down"] * 6 + ["up"] * 12:
        if (option_line(screen, option) or "").lstrip().startswith(SELECTED):
            return None
        if not present(screen):
            return f"the dialog is no longer on the screen of {target}, so nothing more was pressed"
        herdr.keys(target, key)
        screen = _moved(target, screen)
    return f"rl could not select '{option}'"


def _moved(target: str, before: str, wait: float = 2.0) -> str:
    """The screen once its selected line is not the one before the key, or as it is after wait (a key at the end of
    a list that does not wrap around moves nothing). The lowest marked line: the conversation above the dialog
    marks earlier prompts the same way."""
    def selected(screen: str) -> str | None:
        return next((x for x in reversed(screen.splitlines()) if x.lstrip().startswith(SELECTED)), None)
    deadline = time.monotonic() + wait
    while selected(screen := herdr.read(target)) == selected(before) and time.monotonic() < deadline:
        time.sleep(0.1)
    return screen


_OPTION = re.compile(r"^(?:[" + "".join(SELECTED) + r"]\s*)?(\d+)[.)]\s*(.*)$")
_FRAME = re.compile("[\u2500-\u259f]")  # box drawing and block elements: a host draws its dialogs in a frame
DIALOG_LINES = 40  # how many lines of a screen, from the bottom, the identity of its dialog is read from


def _plain(line: str) -> str:
    """A screen line without the characters of a dialog's frame, its spaces collapsed."""
    return " ".join(_FRAME.sub(" ", line).split())


# What the host draws as a status line, whose timer and spinner change while a dialog stays up: its own words, or a spinner
_SPINNERS = "⠀-⣿✻✶✳✢·⏺◐◓◑◒"
_STATUS = re.compile(rf"esc to interrupt|ctrl\+\w|\btokens?\b|[{_SPINNERS}]", re.I)
_TIMER = re.compile(r"\(\s*\d+(?:\.\d+)?\s*[smh]\b[^)]*\)")  # (12s) (1m 3s) (12s · esc to interrupt)
_FOOTER = re.compile(r"\b(?:esc|enter|tab|ctrl|shift|press|navigate|cancel|confirm)\b|[↑↓⏎]", re.I)


def _steady(text: str) -> str:
    """The text of a line without what changes while the same dialog stays up: on a line the host draws as status (its own
    words, a spinner) a timer in parentheses and the spinner. Any other line is kept as it is (review point 2): a duration
    in a command, a path or a name, the case of a name, an argument is what the dialog asks about, and another one of them
    is another dialog."""
    if _STATUS.search(text):
        text = _TIMER.sub("", text)
        text = re.sub(f"[{_SPINNERS}]", "", text)
    return " ".join(text.split())


def _label(lines: list[str], i: int, stop: int, last: bool) -> str:
    """An option's label as the screen shows it: its line, and the lines that continue it (a narrow pane wraps a label)
    up to the next option; after the last one, up to the first line that is the host's footer (the keys to press)."""
    out = [_OPTION.match(lines[i]).group(2)]
    for x in lines[i + 1:stop]:
        if last and _FOOTER.search(x):
            break
        out.append(x)
    return " ".join(y for y in (_steady(x) for x in out) if y)


def dialog_signature(screen: str) -> str | None:
    """What identifies the dialog a screen shows (design 2026-12-01, B2), taken from the screen itself: every line above
    the dialog's numbered options (the question and what it is about, a command, a path) and the options' labels, which
    option is selected, the frame, the timer and the spinner of a status line left out, and what the host prints under
    the options (its keys to press) too. A label that a narrow pane wrapped is the whole of it. The same dialog redrawn has the same signature; another question over the same options has
    another. One short digest of that text; None when no options can be told (a dialog this does not recognize: it is
    judged the same as the one before, never a new one for every redraw)."""
    lines = [x for x in (_plain(x) for x in redact(screen).splitlines()) if x][-DIALOG_LINES:]
    options = [i for i, x in enumerate(lines) if _OPTION.match(x)]
    if not options:
        return None
    first, number = options[-1], int(_OPTION.match(lines[options[-1]]).group(1))
    for i in reversed(options[:-1]):  # the last numbered list: its numbers run down by one from the lowest option
        if int(_OPTION.match(lines[i]).group(1)) == number - 1:
            first, number = i, number - 1
    group = [i for i in options if i >= first]
    labels = [_label(lines, i, group[k + 1] if k + 1 < len(group) else min(len(lines), i + 5), k + 1 == len(group))
              for k, i in enumerate(group)]
    text = "\n".join([*(y for y in (_steady(x) for x in lines[:first]) if y), "--", *labels])
    return short(digest_bytes(text.encode("utf-8")), 20)


def same_dialog(before: str | None, now: str | None) -> bool:
    """Whether a screen shows the dialog that was recorded, by their signatures: the same question over the same
    options; a change of timer, spinner or selection is the same dialog, and so is any dialog of which no options can
    be told (no signature)."""
    return before is None or now is None or before == now


def excerpt(screen: str, chars: int = 600) -> str:
    """The bottom of a screen, where a dialog sits, as one line (without the lines that name the signed-in user)."""
    shown = " / ".join(" ".join(x.split()) for x in redact(screen).splitlines() if x.strip())
    return ("…" + shown[-chars:]) if len(shown) > chars else shown or "an empty screen"

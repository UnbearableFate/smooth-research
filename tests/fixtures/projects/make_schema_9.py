"""Make tests/fixtures/projects/schema-9 (README.md there says what it shows and when it may be made again): the frozen
schema 8 project with a delivery waiting, upgraded in place by this code, then written to by the writers of the schema 9
fields (a second delivery, a new attempt, a session at a dialog), and exported. Run it with `uv run python` from anywhere;
it works in a temporary directory and replaces the sample there (README.md stays)."""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

from smooth_research import gitops, snapshot
from smooth_research.cli import main
from smooth_research.project import find_project
from smooth_research.store import Store

REPO = Path(__file__).resolve().parents[3]
work = Path(tempfile.mkdtemp(prefix="schema9-"))
for key, value in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.org"), ("GIT_COMMITTER_NAME", "t"),
                   ("GIT_COMMITTER_EMAIL", "t@example.org")):
    os.environ[key] = value
os.environ["SMOOTH_RESEARCH_HOME"] = str(work / "home")
for k in ("HERDR_ENV", "HERDR_PANE_ID", "SMOOTH_RESEARCH_SESSION"):
    os.environ.pop(k, None)

def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

def rl(*args, who=None):
    argv = (["--as", who] if who else []) + [str(a) for a in args]
    code = main(argv)
    assert code == 0, argv
    return code

target = work / "repo"
out = snapshot.restore(str(REPO / "tests/fixtures/projects/schema-8-delivered"), str(target))
assert not out["problems"], out["problems"]
os.chdir(target)
git(target, "init", "-q", "-b", "main")
(target / ".gitignore").write_text("research/state/\n")
git(target, "add", "-A")
git(target, "commit", "-qm", "restored")
project = find_project()
store = Store(project, "gen")
branch, wt = gitops.make_worktree(project, "T-0002")
(wt / "research" / "work" / "T-0002").mkdir(parents=True, exist_ok=True)
(wt / "research" / "work" / "T-0002" / "redo.json").write_text('{"redone": true}\n')
git(wt, "add", "-A")
git(wt, "commit", "-qm", "redo")
R = "researcher-T-0002"
rl("task", "deliver", "T-0002", "--conclusion", "mean3 lowers the error on two seeds (EV-0001)", "--limitations",
   "two seeds; 300 draws", "--outputs", "research/work/T-0002/redo.json", "--reusable", "the redone arms", "--note",
   "redelivered after the upgrade", who=R)  # the second delivery: the first is backfilled from the schema 8 fields
# a new attempt: it carries its project's id as its namespace
rl("run", "register", "--task", "T-0002", "--request-id", "after-upgrade", "--trial", "--minutes", "5", who=R)
# a session standing at a dialog, as the observer notes it: the Session record the opening writes, then the dialog
# the way sessions.dialog_changes / note_dialog write it (the instance is the session.dialog event)
from smooth_research import launch, sessions
screen = "Export figure A?\n 1. PDF\n 2. PNG\nEnter to confirm"
with store.write() as tx:
    sid = tx.next_id("Session")
    s = tx.create("Session", {"id": sid, "name": R, "role": "researcher", "subject": "T-0002", "host": "codex",
                              "entry": "codex", "status": "open", "cwd": str(wt), "conversations": 1})
    changes, new = sessions.dialog_changes(s, launch.excerpt(screen, 300), launch.dialog_signature(screen))
    assert new
    changes["needs_decision_id"] = sessions.note_dialog(tx, s, launch.excerpt(screen, 300))
    tx.update(sid, changes)
dest = REPO / "tests/fixtures/projects/schema-9"
readme = (dest / "README.md").read_text()
if dest.exists():
    shutil.rmtree(dest)
rl("export", "--out", str(dest))
(dest / "README.md").write_text(readme)
print("exported", dest)
data = json.loads((dest / "snapshot.json").read_text())
print({k: len(v) for k, v in data["nodes"].items() if v})
t = next(t for t in data["nodes"]["Task"] if t["id"] == "T-0002")
print("deliveries:", len(json.loads(t["deliveries"])) if isinstance(t.get("deliveries"), str) else t.get("deliveries"))
print("meta:", {k: data["meta"].get(k) for k in ("schema_version", "project_id", "branch_prefix")})
print("attempts with namespace:", [(a["id"], a.get("namespace")) for a in data["nodes"]["Attempt"]])
print("sessions:", [(s["name"], s.get("needs_decision_id")) for s in data["nodes"]["Session"]])

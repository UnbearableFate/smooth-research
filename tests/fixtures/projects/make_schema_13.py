"""Make tests/fixtures/projects/schema-13 (the README there says what it shows and when it may be made again): a project
driven through the flow with this code's writers (a route whose execute task is accepted into the route's branch, then
the route accepted into the mainline), and exported. Run it with `uv run python` from anywhere; it works in a temporary
directory and replaces the sample there. It uses the flow helpers of the tests (tests/flow.py)."""
import contextlib, io, os, shutil, subprocess, sys, tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
work = Path(tempfile.mkdtemp(prefix="schema13-"))
for key, value in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.org"), ("GIT_COMMITTER_NAME", "t"),
                   ("GIT_COMMITTER_EMAIL", "t@example.org")):
    os.environ[key] = value
os.environ["SMOOTH_RESEARCH_HOME"] = str(work / "home")
for k in ("HERDR_ENV", "HERDR_PANE_ID", "SMOOTH_RESEARCH_SESSION"):
    os.environ.pop(k, None)

import flow  # noqa: E402
from conftest import PLAN  # noqa: E402

from smooth_research import research  # noqa: E402
from smooth_research.cli import main  # noqa: E402
from smooth_research.project import find_project  # noqa: E402
from smooth_research.store import Store  # noqa: E402


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def rl(*args, who=None):
    argv = (["--as", who] if who else []) + [str(a) for a in args]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


root = work / "proj"
root.mkdir()
os.chdir(root)
git(root, "init", "-q", "-b", "main")
(root / "plan.md").write_text(PLAN, encoding="utf-8")
research.init_project(root, "plan.md", "toy")
git(root, "add", "-A")
git(root, "commit", "-qm", "init")
store = Store(find_project(), "gen")

cleaning = flow.ARMS + ("cleanup:\n  command: python -m avg.clean --run \"$SR_RUN_DIR\"\n  keep: the final checkpoint\n"
                        "  release: python -m avg.clean --run \"$SR_RUN_DIR\" --all\n")
flow.concluded(store, rl, arms=cleaning)  # T-0002 accepted into the route's branch (T-0001's), the route delivered
for n, how in enumerate(("", "rm -rf out/single")):  # a cleanup run as the manifest says, and one run another way
    flow.ok(rl("run", "cleanup", f"ATT-000{n + 1}-1", "--record", "--exit", "0", *(["--ran", how] if how else []),
               who="researcher-T-0002"))
flow.ok(rl("task", "accept", "T-0001", who="coordinator"))  # the route into the mainline
dest = REPO / "tests/fixtures/projects/schema-13"
if dest.exists():
    shutil.rmtree(dest)
flow.ok(rl("export", "--out", str(dest)))
(dest / "README.md").write_text("""# Frozen project, record format 13

Made by this version's writers (make_schema_13.py): a route (T-0001) whose execute task (T-0002) is accepted into the
route's branch (`Task.merge_into`, and `target_tip` in its test records), and the route then accepted into the mainline
(no `merge_into`); the experiment's manifest has a `cleanup`, and the attempts of T-0002 carry `Attempt.cleanups` (one
run as the manifest says, one run another way: `ran`).
""")
print("exported", dest)

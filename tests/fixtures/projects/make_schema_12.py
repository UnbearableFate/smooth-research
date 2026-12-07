"""Make tests/fixtures/projects/schema-12 (the README there says what it shows and when it may be made again): the frozen
schema 11 project, upgraded in place by this code, then written to by the writers of the schema 12 fields (a consultation
that names its routes, a plan review of a draft route decision), and exported. Run it with `uv run python` from anywhere;
it works in a temporary directory and replaces the sample there."""
import json, os, shutil, subprocess, tempfile
from pathlib import Path

from smooth_research import snapshot
from smooth_research.cli import main

REPO = Path(__file__).resolve().parents[3]
work = Path(tempfile.mkdtemp(prefix="schema12-"))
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
out = snapshot.restore(str(REPO / "tests/fixtures/projects/schema-11"), str(target))
assert not out["problems"], out["problems"]
os.chdir(target)
git(target, "init", "-q", "-b", "main")
(target / ".gitignore").write_text("research/state/\n")
git(target, "add", "-A")
git(target, "commit", "-qm", "restored")
rl("upgrade")
S, C = "scientist-H1", "coordinator"
# a consultation that names its routes (the coordinator asks about the first route)
rl("advise", "ask", "--question", "why does averaging help on two seeds?", "--routes", "H1", who=C)
# a plan review: the scientist drafts a route decision with its analysis, the review passes it
(target / "research" / "work" / "T-0001").mkdir(parents=True, exist_ok=True)
analysis = target / "research" / "work" / "T-0001" / "analysis.md"
analysis.write_text("# Taking stock\n\nTwo seeds pass (EV-0001). Proposed stage: five seeds.\n")
rl("decide", "--kind", "route", "--draft", "--targets", "H-0001", "--rationale-file", str(analysis), "--based-on", "EV-0001",
   who=S)
rl("review", "request", "D-0004", who=S)
rl("review", "answer", "RV-0002", "--verdict", "pass", "--at", "D-0004", who="reviewer-RV-0002")
dest = REPO / "tests/fixtures/projects/schema-12"
if dest.exists():
    shutil.rmtree(dest)
rl("export", "--out", str(dest))
(dest / "README.md").write_text("""# Frozen project, record format 12

Restored from the format-11 fixture, upgraded in place, then written to by the format 12 writers: a consultation that
names its routes (AD-0001, about H-0001), and a plan review (RV-0002) that passed the scientist's draft route decision
D-0004, whose analysis is a document of the project.
""")
print("exported", dest)
data = json.loads((dest / "snapshot.json").read_text())
print({k: len(v) for k, v in data["nodes"].items() if v})
print("meta:", {k: data["meta"].get(k) for k in ("schema_version", "project_id")})
print("tickets:", [(t["id"], t.get("kind"), t.get("review_kind"), t.get("routes")) for t in data["nodes"]["Ticket"]])

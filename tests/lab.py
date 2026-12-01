"""A laboratory for the launcher plugin/bin/rl: copies of it (plugins), a research project, stand-ins for the Python
environments (a script in the place bin/rl runs, which prints what it was started with, so nothing is built), and a
fake uv that logs what it is asked and makes or breaks the project's environment as a test says.

Shared by test_pin.py (which rl a project runs on) and test_launcher.py (which environment, the build locks)."""

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LAUNCHER = REPO / "plugin" / "bin" / "rl"
ENGINE = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["dependencies"]

FAKE_ENV = """#!{python}
import json, os, subprocess, sys
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
argv = sys.argv[1:]
src = None
if argv[:1] == ["-I"] and len(argv) > 3:  # a python called with the CLI's boot code (-I -c <code> <src> args): a source
    src, argv = argv[3], argv[4:]  # checkout's environment or a project's (-I -c <import check> is the build's own)
elif argv[:1] == ["-I"]:
    sys.exit(0)
print(json.dumps({{"rl": os.environ.get("SMOOTH_RESEARCH_RL"), "build": os.environ.get("SMOOTH_RESEARCH_BUILD"),
                  "args": argv, "fwd": os.environ.get("SMOOTH_RESEARCH_FORWARDED_FROM"),
                  "arrived": os.environ.get("SMOOTH_RESEARCH_ARRIVED_FROM"), "stdin": stdin, "env": "{label}",
                  "src": src}}), flush=True)
child = os.environ.pop("FAKE_CHILD", None)
if child:  # a command this process starts, after the project chose another rl meanwhile
    open(os.environ["FAKE_PIN_FILE"], "w").write(os.environ["FAKE_NEW_PIN"] + "\\n")
    subprocess.run([child, "status"], env=os.environ)
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
"""

FAKE_UV = """#!{python}
import json, os, pathlib, sys, time
args = sys.argv[1:]
if os.environ.get("FAKE_UV_LOG"):
    with open(os.environ["FAKE_UV_LOG"], "a") as log:
        log.write(json.dumps(args) + "\\n")
cmd = args[0] if args else ""
if os.environ.get("FAKE_UV_SLEEP") and cmd == os.environ.get("FAKE_UV_SLEEP_ON", "add"):
    time.sleep(float(os.environ["FAKE_UV_SLEEP"]))
if os.environ.get("FAKE_UV_FAIL") == cmd:
    print("error: simulated failure of uv " + cmd, file=sys.stderr)
    sys.exit(1)
env_script = {env_script!r}
if cmd == "add":  # the project's environment, holding the version of the records library asked for (or FAKE_UV_ENGINE)
    project = pathlib.Path(args[args.index("--project") + 1])
    wanted = next((a.split("==")[1] for a in args if a.startswith("latticedb==")), "0.0.0")
    version = os.environ.get("FAKE_UV_ENGINE", wanted)
    venv = project / ".venv"
    (venv / "bin").mkdir(parents=True, exist_ok=True)
    (venv / "bin" / "python").write_text(env_script.replace("__LABEL__", "project"))
    (venv / "bin" / "python").chmod(0o755)
    site = venv / "lib" / "python3.13" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for old in site.glob("latticedb-*.dist-info"):
        old.rmdir()
    (site / f"latticedb-{{version}}.dist-info").mkdir()
elif cmd == "sync":  # a plugin's environment: its rl (a build), or a python (a source checkout: dependencies only)
    env = pathlib.Path(os.environ["UV_PROJECT_ENVIRONMENT"])
    (env / "bin").mkdir(parents=True, exist_ok=True)
    runner = "python" if "--no-install-project" in args else "rl"
    (env / "bin" / runner).write_text(env_script.replace("__LABEL__", "plugin"))
    (env / "bin" / runner).chmod(0o755)
elif cmd == "init":
    pass
"""


class Lab:
    """Plugins (copies of bin/rl with a stand-in environment each) and a project, in tmp_path."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home = tmp / "home"
        self.project = tmp / "proj"
        (self.project / "research" / "state").mkdir(parents=True)
        (self.project / "smooth-research.yaml").write_text("{}\n")
        self.env = {"PATH": os.environ["PATH"], "HOME": str(tmp), "SMOOTH_RESEARCH_HOME": str(self.home),
                    "CLAUDE_CONFIG_DIR": str(tmp / "no-claude"), "CODEX_HOME": str(tmp / "no-codex")}

    def plugin(self, name: str, build: str | None = None) -> str:
        root = self.tmp / name
        (root / "bin").mkdir(parents=True)
        (root / "src" / "smooth_research").mkdir(parents=True)
        (root / "src" / "smooth_research" / "cli.py").write_text("")
        shutil.copy(LAUNCHER, root / "bin" / "rl")
        shutil.copy(REPO / "pyproject.toml", root / "pyproject.toml")
        if build:
            (root / ".build-id").write_text(build + "\n")
            env_dir, runner = self.home / f"env-{build}", "rl"
        else:  # a source checkout: its environment holds the dependencies of its lock file, named by their checksum
            (root / "uv.lock").write_text(f"# the lock of {name}\n")
            sums = subprocess.run(["cksum"], input=(root / "uv.lock").read_bytes(), capture_output=True).stdout
            env_dir, runner = self.home / f"env-dev-{sums.split()[0].decode()}", "python"
            env_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy(root / "uv.lock", env_dir / "uv.lock")
        if not (env_dir / ".ready").exists():
            (env_dir / "bin").mkdir(parents=True, exist_ok=True)
            (env_dir / "bin" / runner).write_text(FAKE_ENV.format(python=sys.executable, label="plugin"))
            (env_dir / "bin" / runner).chmod(0o755)
            (env_dir / ".ready").write_text("")
        return str(root / "bin" / "rl")

    def pin(self, rl: str) -> None:
        (self.project / "research" / "state" / "rl").write_text(rl + "\n")

    def pinned(self) -> str:
        return (self.project / "research" / "state" / "rl").read_text().strip()

    def run(self, rl: str, *args, cwd=None, stdin="", **env):
        done = subprocess.run([rl, *map(str, args)], cwd=cwd or self.project, capture_output=True, text=True,
                              input=stdin, env={**self.env, **env}, timeout=60)
        lines = [json.loads(x) for x in done.stdout.splitlines() if x.startswith("{") and '"env"' in x]
        return done, lines

    # -- the project's own environment, its records and the storage-format marker --------------------------------

    def records(self, marker: int | None = None, project: Path | None = None) -> None:
        """The project has records (a database file; the shell only asks whether it exists) and, with marker, the
        storage format they are in."""
        project = project or self.project
        (project / "research" / "state").mkdir(parents=True, exist_ok=True)
        (project / "research" / "state" / "research.lattice").write_bytes(b"x")
        if marker is not None:
            (project / "research" / "state" / "rl-format").write_text(f"{marker}\n")

    def own_env(self, engine: str | None = None, stamped: bool = True, project: Path | None = None) -> None:
        """The project is a uv project whose .venv holds rl's dependencies and a records library of the given version
        (the version this build locks by default)."""
        project = project or self.project
        locked = next(d for d in ENGINE if d.startswith("latticedb=="))
        (project / "pyproject.toml").write_text(f'[project]\nname = "p"\nversion = "0"\ndependencies = ["{locked}"]\n')
        venv = project / ".venv"
        (venv / "bin").mkdir(parents=True, exist_ok=True)
        (venv / "bin" / "python").write_text(FAKE_ENV.format(python=sys.executable, label="project"))
        (venv / "bin" / "python").chmod(0o755)
        site = venv / "lib" / "python3.13" / "site-packages" / f"latticedb-{engine or locked.split('==')[1]}.dist-info"
        site.mkdir(parents=True, exist_ok=True)
        if stamped:
            (venv / ".smooth-research-deps").write_text("\n".join(ENGINE))

    def fake_uv(self) -> Path:
        """A uv on PATH that logs its calls to the returned file and builds the stand-in environments."""
        bin_dir = self.tmp / "fakebin"
        bin_dir.mkdir(exist_ok=True)
        env_script = FAKE_ENV.format(python=sys.executable, label="__LABEL__")
        (bin_dir / "uv").write_text(FAKE_UV.format(python=sys.executable, env_script=env_script))
        (bin_dir / "uv").chmod(0o755)
        self.env["PATH"] = f"{bin_dir}:{self.env['PATH']}"
        self.env["FAKE_UV_LOG"] = str(self.tmp / "uv.log")
        return self.tmp / "uv.log"

    def uv_calls(self) -> list[list[str]]:
        log = self.tmp / "uv.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

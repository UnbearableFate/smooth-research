"""bin/rl runs rl on the research project's own Python environment. rl init makes it (uv init --python <version>
--no-workspace, then uv add of rl's dependencies, which creates .venv) and writes the default configuration; rl
start then creates the records on it; later commands run there too. These tests drive the real launcher with uv."""

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not on PATH")

REPO = Path(__file__).resolve().parents[1]
LAUNCHER = REPO / "plugin" / "bin" / "rl"
DEPS = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]["dependencies"]


@pytest.fixture(autouse=True)
def plain_env(monkeypatch):
    monkeypatch.delenv("SMOOTH_RESEARCH_PROJECT", raising=False)
    for key, value in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@example.org"),
                       ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@example.org")):
        monkeypatch.setenv(key, value)


def rl(cwd, *args, env=None):
    return subprocess.run([str(LAUNCHER), *map(str, args)], cwd=cwd, capture_output=True, text=True, timeout=600,
                          stdin=subprocess.DEVNULL, env=env)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def init(root, *extra):
    """rl init, then rl start (outside herdr and not at a terminal: it prints the coordinator's command)."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "plan.md").write_text("# Plan\nA question.\n", encoding="utf-8")
    made = rl(root, "init", *extra)
    if made.returncode != 0:
        return made
    started = rl(root, "start", "--plan", "plan.md")
    return subprocess.CompletedProcess(made.args, started.returncode, made.stdout + started.stdout,
                                       made.stderr + started.stderr)


def dependencies(root):
    return tomllib.loads((root / "pyproject.toml").read_text())["project"]["dependencies"]


def test_init_makes_the_environment_and_the_configuration_and_start_the_records(tmp_path):
    root = tmp_path / "noise-study"
    root.mkdir()
    (root / "plan.md").write_text("# Plan\nA question.\n", encoding="utf-8")
    made = rl(root, "init")
    assert made.returncode == 0, made.stderr
    assert (root / "smooth-research.yaml").is_file() and not (root / "research").exists()
    assert "coordinator: claude:" in made.stdout and "tree: claude:" in made.stdout
    assert "rl start --plan <plan.md>" in made.stdout
    early = rl(root, "status")
    assert early.returncode == 1 and "rl start --plan" in early.stderr
    nothing = rl(root, "start")
    assert nothing.returncode == 1 and "a new project starts from its plan" in nothing.stderr
    done = rl(root, "start", "--plan", "plan.md")
    assert done.returncode == 0, done.stderr
    assert "committed the working tree" in done.stdout and git(root, "status", "--porcelain") == ""
    assert "SMOOTH_RESEARCH_SESSION=coordinator" in done.stdout  # not at a terminal: the command, not an exec
    done = subprocess.CompletedProcess(done.args, 0, made.stdout + done.stdout, made.stderr + done.stderr)
    meta = tomllib.loads((root / "pyproject.toml").read_text())["project"]
    assert meta["name"] == "noise-study" and meta["requires-python"] == ">=3.13"
    assert set(DEPS) <= set(dependencies(root)) and (root / "uv.lock").is_file()
    assert (root / ".python-version").read_text().strip() == "3.13"
    assert (root / "src/noise_study/__init__.py").is_file() and (root / "research/state/research.lattice").is_file()
    assert (root / ".venv/.smooth-research-deps").read_text() == "\n".join(DEPS)
    assert (root / ".git").is_dir() and ".venv" in (root / ".gitignore").read_text().split()
    assert "made " in done.stderr and "(uv add, in pyproject.toml and uv.lock)" in done.stderr
    assert "commit pyproject.toml" not in done.stderr  # rl start commits them
    assert "environment: Python 3.13" in done.stdout and "on the project's .venv" in done.stdout

    for cwd in (root, root / "src"):  # later commands, also from below the root, run on the same environment
        later = rl(cwd, "upgrade")
        assert later.returncode == 0 and "on the project's .venv" in later.stdout, later.stderr
        assert later.stderr == ""  # nothing to build
    again = rl(root, "init")
    assert again.returncode == 0 and "configuration kept" in again.stdout and again.stderr == ""
    again = rl(root, "start", "--plan", "plan.md")
    assert again.returncode == 0 and "already started" in again.stdout, again.stderr

    # a role writes records on the same environment
    made = rl(root, "--as", "coordinator", "hypothesis", "add", "--title", "Noise hurts", "--statement",
              "more noise, more error", "--purpose", "whether noise matters")
    assert made.returncode == 0 and "H-0001" in made.stdout, made.stderr


def test_a_project_inside_another_uv_project_gets_its_own_environment(tmp_path):
    parent = tmp_path / "tool"
    parent.mkdir()
    (parent / "pyproject.toml").write_text('[project]\nname = "tool"\nversion = "0.1.0"\n', encoding="utf-8")
    git(parent, "init", "-q")
    before = (parent / "pyproject.toml").read_text()
    root = parent / "demos" / "demo-1"
    done = init(root)
    assert done.returncode == 0, done.stderr
    assert (parent / "pyproject.toml").read_text() == before  # not made a member of the outer workspace
    assert (root / ".venv/bin/python").exists() and not (parent / ".venv").exists()
    # uv runs no git init inside a repository and writes no .gitignore there: rl writes uv's
    assert not (root / ".git").exists() and ".venv" in (root / ".gitignore").read_text().split()


def test_an_existing_pyproject_and_gitignore_are_kept_and_extended(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname = "mine"\nversion = "1.0"\nrequires-python = ">=3.13"\n'
                                         'dependencies = []\n', encoding="utf-8")
    git(root, "init", "-q")
    (root / ".gitignore").write_text("data/", encoding="utf-8")
    done = init(root)
    assert done.returncode == 0, done.stderr
    assert tomllib.loads((root / "pyproject.toml").read_text())["project"]["name"] == "mine"
    assert set(DEPS) <= set(dependencies(root)) and "made " not in done.stderr
    assert (root / ".gitignore").read_text().splitlines() == ["data/", "# uv environment", ".venv"]


def test_a_python_older_than_rl_needs_is_refused(tmp_path):
    done = init(tmp_path / "p", "--python", "3.12")
    assert done.returncode == 2 and "rl needs Python 3.13 or newer" in done.stderr
    assert not (tmp_path / "p/pyproject.toml").exists() and not (tmp_path / "p/research").exists()


def test_new_dependencies_after_a_plugin_update_are_added_on_first_use(tmp_path):
    root = tmp_path / "p"
    assert init(root).returncode == 0
    stamp = root / ".venv/.smooth-research-deps"
    stamp.write_text("latticedb==0.14.0", encoding="utf-8")  # what an older plugin needed
    status = rl(root, "usage", "statusline", "--json")  # the status line never waits for a build
    assert status.returncode == 0 and status.stdout == "" and stamp.read_text() == "latticedb==0.14.0"
    done = rl(root, "status")
    assert done.returncode == 0, done.stderr
    assert "commit pyproject.toml and uv.lock" in done.stderr and stamp.read_text() == "\n".join(DEPS)


def test_a_researcher_worktree_runs_on_the_main_checkouts_environment(tmp_path):
    root = tmp_path / "p"
    assert init(root).returncode == 0  # rl start committed the working tree
    wt = tmp_path / "p-worktrees" / "researcher-1"
    git(root, "worktree", "add", "-q", "-b", "sr/researcher-1/T-0001", str(wt))
    done = rl(wt / "src", "upgrade")
    assert done.returncode == 0, done.stderr
    assert "on the project's .venv" in done.stdout and done.stderr == ""
    assert not (wt / ".venv").exists()


def test_a_project_made_before_its_own_environment_runs_on_the_plugins_until_rl_init(tmp_path):
    from smooth_research import research
    root = tmp_path / "old"
    root.mkdir()
    (root / "plan.md").write_text("# Plan\n", encoding="utf-8")
    research.init_project(root, str(root / "plan.md"), "t")  # an older plugin: no pyproject.toml, no .venv
    done = rl(root, "upgrade")
    assert done.returncode == 0, done.stderr
    assert "not the project's own: rl init in the project root makes one" in done.stdout
    # the plugin's, built once: a source checkout's holds the dependencies of its lock file (named by its checksum)
    assert list(Path(os.environ["SMOOTH_RESEARCH_HOME"]).glob("env-dev-*/.ready"))
    done = rl(root, "init")
    assert done.returncode == 0 and "configuration kept" in done.stdout, done.stderr
    assert (root / ".venv/bin/python").exists() and set(DEPS) <= set(dependencies(root))
    assert "on the project's .venv" in rl(root, "upgrade").stdout


def test_setup_link_writes_an_rl_that_finds_the_installed_plugin(tmp_path):
    bin_dir, claude = tmp_path / "bin", tmp_path / "claude"
    plugin = tmp_path / "cache" / "smooth-research" / "smooth-research" / "9.9.9"
    (plugin / "bin").mkdir(parents=True)
    (plugin / "bin" / "rl").write_text("#!/bin/sh\necho installed \"$@\"\n", encoding="utf-8")
    (plugin / "bin" / "rl").chmod(0o755)
    (claude / "plugins").mkdir(parents=True)
    (claude / "plugins" / "installed_plugins.json").write_text(
        '{\n  "plugins": {\n    "smooth-research@smooth-research": [\n      {\n        "installPath": "%s"\n      }\n'
        '    ]\n  }\n}\n' % plugin, encoding="utf-8")
    env = {**os.environ, "SMOOTH_RESEARCH_BIN": str(bin_dir), "CLAUDE_CONFIG_DIR": str(claude),
           "CODEX_HOME": str(tmp_path / "no-codex")}
    done = rl(tmp_path, "setup", "--link", env=env)
    assert done.returncode == 0 and "wrote " in done.stdout, done.stderr
    ran = subprocess.run([str(bin_dir / "rl"), "status"], capture_output=True, text=True, env=env)
    assert ran.stdout.strip() == "installed status", ran.stderr
    # without an installed plugin, the rl that wrote the link
    env["CLAUDE_CONFIG_DIR"] = str(tmp_path / "no-claude")
    ran = subprocess.run([str(bin_dir / "rl"), "--help"], capture_output=True, text=True, env=env)
    assert ran.returncode == 0 and "usage: rl" in ran.stdout, ran.stderr
    again = rl(tmp_path, "setup", "--link", env=env)  # its own link is rewritten
    assert again.returncode == 0
    (bin_dir / "rl").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")  # someone else's is left alone
    refused = rl(tmp_path, "setup", "--link", env=env)
    assert refused.returncode == 1 and "left as it is" in refused.stderr
    assert (bin_dir / "rl").read_text() == "#!/bin/sh\necho mine\n"


def test_setup_help_writes_and_builds_nothing(tmp_path):
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    env = {**os.environ, "SMOOTH_RESEARCH_BIN": str(bin_dir), "SMOOTH_RESEARCH_HOME": str(home)}
    for args in (("setup", "--help"), ("setup", "--link", "-h"), ("setup", "--read-only", "--help")):
        done = rl(tmp_path, *args, env=env)
        assert done.returncode == 0 and "usage: rl setup" in done.stdout and "--link" in done.stdout, done.stderr
    assert not bin_dir.exists() and not home.exists()


def test_init_help_makes_nothing(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    done = rl(root, "init", "--help")
    assert done.returncode == 0 and "--python" in done.stdout, done.stderr
    assert list(root.iterdir()) == []


def test_read_only_neither_updates_nor_makes_the_project_environment(tmp_path):
    root = tmp_path / "p"
    assert init(root).returncode == 0
    stamp = root / ".venv/.smooth-research-deps"
    stamp.write_text("latticedb==0.14.0", encoding="utf-8")  # what an older plugin needed
    kept = {name: (root / name).read_bytes() for name in ("pyproject.toml", "uv.lock")}
    done = rl(root, "--read-only", "status")
    assert done.returncode == 0, done.stderr
    assert "--read-only: " in done.stderr and "is not updated for this plugin version" in done.stderr
    assert stamp.read_text() == "latticedb==0.14.0"
    assert {name: (root / name).read_bytes() for name in kept} == kept
    for args in (("init", "--dir", "elsewhere", "--plan", "p/plan.md", "--read-only"), ("setup", "--read-only")):
        refused = rl(tmp_path, *args)
        assert refused.returncode == 2 and "--read-only changes nothing" in refused.stderr
    assert not (tmp_path / "elsewhere").exists()

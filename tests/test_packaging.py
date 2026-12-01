"""The build assembles both hosts from one shared core with host-specific placeholders filled."""

import importlib.util
import json
import re
import shutil
import zipfile
from pathlib import Path

import pytest

from smooth_research import literature
from smooth_research.util import RLError

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_plugins", REPO / "scripts/build_plugins.py")
build_plugins = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_plugins)


def copy_sources(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in build_plugins.PACKAGE_FILES:
        if (REPO / name).is_file():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, repo / name)
    for name in (".claude-plugin", ".agents", "src", "plugin", "hosts"):
        shutil.copytree(REPO / name, repo / name, ignore=shutil.ignore_patterns("__pycache__"))
    return repo


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("dist")
    return out, {r["target"]: r for r in build_plugins.build(["claude", "codex"], out)}


def test_both_hosts_share_the_core_and_differ_only_in_adapters(built):
    out, records = built
    claude, codex = (set(records[t]["files"]) for t in ("claude", "codex"))
    shared = {f for f in claude & codex if records["claude"]["files"][f] == records["codex"]["files"][f]}
    assert {"bin/rl", "src/smooth_research/cli.py", "src/smooth_research/store.py", "pyproject.toml"} <= shared
    assert ".claude-plugin/plugin.json" in claude - codex and not any(f.startswith("agents/") for f in claude)
    assert ".codex-plugin/plugin.json" in codex - claude
    for target in ("claude", "codex"):
        digests = records[target]["files"].values()
        assert all(d.startswith("blake2b:") for d in digests)


def test_the_claude_and_codex_builds_of_one_tree_share_the_source_part_of_their_id(built, tmp_path):
    out, records = built
    claude, codex = (records[t]["build_id"].split("-") for t in ("claude", "codex"))
    assert claude[0] == codex[0] and claude[1] != codex[1]  # rl reads a project both use as unchanged
    assert (out / "codex/plugins/smooth-research/.build-id").read_text().strip() == records["codex"]["build_id"]
    repo = copy_sources(tmp_path)  # a copy of the sources, to change one file at a time
    host = repo / "hosts/claude/skills/smooth-research/references/host.md"
    host.write_text(host.read_text() + "\nOne more host note.\n")
    again = {r["target"]: r["build_id"] for r in build_plugins.build(["claude", "codex"], tmp_path / "dist", repo)}
    assert again["codex"] == records["codex"]["build_id"]  # a host adapter changes its own build part only
    assert again["claude"].split("-")[0] == claude[0] and again["claude"] != records["claude"]["build_id"]
    (repo / "src/smooth_research/store.py").write_text((repo / "src/smooth_research/store.py").read_text() + "\n")
    shared = {r["target"]: r["build_id"].split("-")[0] for r in build_plugins.build(["claude", "codex"], tmp_path / "dist", repo)}
    assert shared["claude"] == shared["codex"] != claude[0]  # a shared change is a new source for both


def test_placeholders_are_filled_per_host(built):
    out, _ = built
    claude = (out / "claude/plugins/smooth-research/skills/smooth-research/SKILL.md").read_text()
    codex = (out / "codex/plugins/smooth-research/skills/smooth-research/SKILL.md").read_text()
    assert "${CLAUDE_PLUGIN_ROOT}/bin/rl resume" in claude and "${CLAUDE_PLUGIN_ROOT}/bin/rl pack" in claude
    assert "`rl resume`" in codex and "CLAUDE_PLUGIN_ROOT" not in codex and "not on PATH" in codex
    for root in (out / "claude", out / "codex"):
        for md in root.rglob("*.md"):
            assert not re.search(r"\{\{[a-z_]+\}\}", md.read_text()), md
    hooks = json.loads((out / "codex/plugins/smooth-research/hooks/hooks.json").read_text())
    assert "${PLUGIN_ROOT}/bin/rl" in hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    catalog = json.loads((out / "claude/.claude-plugin/marketplace.json").read_text())
    assert catalog["plugins"][0]["source"] == "./plugins/smooth-research"


def test_skill_entry_points_stay_short(built):
    out, _ = built
    for name in ("smooth-research", "research-review", "research-advise"):
        lines = (out / f"claude/plugins/smooth-research/skills/{name}/SKILL.md").read_text().splitlines()
        assert len(lines) <= 150, name


def test_the_build_refuses_to_overwrite_sources(tmp_path):
    with pytest.raises(ValueError):
        build_plugins.build(["claude"], REPO / "src")


def test_identifier_normalization():
    assert literature.normalize("arXiv:2106.09685v2") == {"arxiv_id": "2106.09685", "arxiv_version": "v2"}
    assert literature.normalize("https://arxiv.org/abs/2106.09685") == {"arxiv_id": "2106.09685", "arxiv_version": None}
    assert literature.normalize("https://doi.org/10.1000/XYZ.1.") == {"doi": "10.1000/xyz.1"}
    with pytest.raises(RLError):
        literature.normalize("not an id")


def tree_digest(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_every_build_has_a_directory_of_its_own_that_later_builds_leave_alone(tmp_path):
    """Design 2026-12-01, H10: dist/<host> links to the current build, which never changes once made, so a project's
    pin names the build itself, and an older build stays where a project, a rollback or a printed script may use it."""
    repo, out = copy_sources(tmp_path), tmp_path / "dist"
    first = {r["target"]: r for r in build_plugins.build(["claude", "codex"], out, repo)}
    link = out / "claude"
    assert link.is_symlink() and (link / "BUILD.json").is_file()
    first_dir = link.resolve()
    assert first_dir == out / ".builds" / f"claude-{first['claude']['build_id']}"
    before = tree_digest(first_dir)
    rl = first_dir / "plugins/smooth-research/bin/rl"
    assert rl.is_file() and (link / "plugins/smooth-research/bin/rl").resolve() == rl  # the link path reaches it
    (repo / "src/smooth_research/store.py").write_text((repo / "src/smooth_research/store.py").read_text() + "\n")
    second = {r["target"]: r for r in build_plugins.build(["claude", "codex"], out, repo)}
    assert second["claude"]["build_id"] != first["claude"]["build_id"]
    assert link.resolve() == out / ".builds" / f"claude-{second['claude']['build_id']}"  # the link moved on
    assert tree_digest(first_dir) == before and rl.is_file()  # the first build is as it was, usable by its pin
    assert sorted(p.name for p in (out / ".builds").iterdir()) == sorted(
        f"{t}-{r['build_id']}" for r in (*first.values(), *second.values()) for t in [r["target"]])
    again = {r["target"]: r for r in build_plugins.build(["claude", "codex"], out, repo)}  # the same sources
    assert again["claude"]["build_id"] == second["claude"]["build_id"]
    assert len(list((out / ".builds").iterdir())) == 4  # no new directory for an equal build
    assert not any(p.name.startswith((".build-", ".claude.link", ".codex.link")) for p in out.iterdir())


def test_a_dist_directory_of_the_earlier_layout_becomes_a_build_of_its_own(tmp_path):
    repo, out = copy_sources(tmp_path), tmp_path / "dist"
    [old] = build_plugins.build(["claude"], out, repo)
    # the earlier layout: the build itself is dist/claude
    kept = out / ".builds" / f"claude-{old['build_id']}"
    (out / "claude").unlink()
    kept.rename(out / "claude")
    (out / ".builds").rmdir()
    before = tree_digest(out / "claude")
    (repo / "src/smooth_research/store.py").write_text((repo / "src/smooth_research/store.py").read_text() + "\n")
    [new] = build_plugins.build(["claude"], out, repo)
    assert (out / "claude").is_symlink() and (out / "claude").resolve().name == f"claude-{new['build_id']}"
    assert tree_digest(out / ".builds" / f"claude-{old['build_id']}") == before  # the old one was kept, not changed


def test_the_entry_of_the_earlier_layout_keeps_working_if_taking_it_over_stops_midway(tmp_path, monkeypatch):
    """What a pin names (dist/<host>/plugins/smooth-research/bin/rl) is executable at every moment of the first
    build with the new script: the earlier directory stays in place until a link takes its place in one step."""
    repo, out = copy_sources(tmp_path), tmp_path / "dist"
    [old] = build_plugins.build(["claude"], out, repo)
    kept = out / ".builds" / f"claude-{old['build_id']}"
    (out / "claude").unlink()
    kept.rename(out / "claude")  # the earlier layout
    (out / ".builds").rmdir()
    entry = out / "claude/plugins/smooth-research/bin/rl"
    (repo / "src/smooth_research/store.py").write_text((repo / "src/smooth_research/store.py").read_text() + "\n")

    def stops(*args, **kwargs):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(build_plugins, "_link", stops)  # after the copy under .builds, before the entry changes
    with pytest.raises(OSError):
        build_plugins.build(["claude"], out, repo)
    assert entry.is_file() and not (out / "claude").is_symlink()  # the pin's path still runs
    assert (out / ".builds" / f"claude-{old['build_id']}").is_dir()
    monkeypatch.undo()
    [new] = build_plugins.build(["claude"], out, repo)  # the next build finishes it
    assert (out / "claude").is_symlink() and entry.is_file()
    assert (out / "claude").resolve().name == f"claude-{new['build_id']}"
    assert not [p for p in out.iterdir() if p.name.startswith(".claude")]  # no leftover of the swap


def test_a_failed_build_leaves_the_current_link_alone(tmp_path):
    repo, out = copy_sources(tmp_path), tmp_path / "dist"
    [good] = build_plugins.build(["claude"], out, repo)
    (repo / "hosts/claude/skills/smooth-research/SKILL.md").write_text("{{no_such_placeholder}}\n")
    with pytest.raises(ValueError):
        build_plugins.build(["claude"], out, repo)
    assert (out / "claude").resolve().name == f"claude-{good['build_id']}"
    assert not any(p.name.startswith(".build-") for p in out.iterdir())


def test_a_failure_to_swap_that_is_not_about_support_keeps_the_earlier_directory(tmp_path, monkeypatch):
    """Review 1 round 2: only ENOSYS, EINVAL and ENOTSUP mean the swap is unavailable; a full disk is raised with the earlier
    directory untouched, and the fallback moves it aside and puts it back if the link cannot be made."""
    import errno
    repo, out = copy_sources(tmp_path), tmp_path / "dist"
    [old] = build_plugins.build(["claude"], out, repo)
    kept = out / ".builds" / f"claude-{old['build_id']}"
    (out / "claude").unlink()
    kept.rename(out / "claude")
    (out / ".builds").rmdir()
    entry = out / "claude/plugins/smooth-research/bin/rl"
    (repo / "src/smooth_research/store.py").write_text((repo / "src/smooth_research/store.py").read_text() + "\n")

    def full_disk(a, b):
        raise OSError(errno.ENOSPC, "No space left on device", str(b))
    monkeypatch.setattr(build_plugins, "_exchange", full_disk)
    with pytest.raises(OSError):
        build_plugins.build(["claude"], out, repo)
    assert entry.is_file() and not (out / "claude").is_symlink()  # the earlier directory was not removed
    # no swap here (ENOSYS): the directory is moved aside, and put back when the link cannot be put in place
    monkeypatch.setattr(build_plugins, "_exchange", lambda a, b: False)
    real_replace = build_plugins.os.replace

    def replace_fails(src, dst):
        if str(dst).endswith("/claude"):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_replace(src, dst)
    monkeypatch.setattr(build_plugins.os, "replace", replace_fails)
    with pytest.raises(OSError):
        build_plugins.build(["claude"], out, repo)
    assert entry.is_file() and not [p for p in out.iterdir() if p.name.startswith(".claude")]
    monkeypatch.undo()
    [new] = build_plugins.build(["claude"], out, repo)
    assert (out / "claude").resolve().name == f"claude-{new['build_id']}" and entry.is_file()


def test_the_package_holds_the_configuration_reference_its_readme_and_its_upgrade_note_point_to(built):
    out, results = built
    for target in ("claude", "codex"):
        plugin = out / target / "plugins" / "smooth-research"
        assert (plugin / "docs" / "configuration.md").is_file()  # the README's link, and the steps of a return, are there
        readme = (plugin / "README.md").read_text(encoding="utf-8")
        assert "docs/configuration.md" in readme
    with zipfile.ZipFile(next(out.glob("smooth-research-claude-*.zip"))) as bundle:
        assert any(n.endswith("/docs/configuration.md") for n in bundle.namelist())  # and in the archive that is installed


def test_the_directory_of_the_earlier_layout_is_moved_not_copied_so_a_process_in_it_goes_on_working(tmp_path):
    """Review point 5: a shell whose working directory is the old plugin's folder (an installer, a user) still has it, and
    its files, after the next build puts a link where it was."""
    import os
    import subprocess
    repo, out = copy_sources(tmp_path), tmp_path / "dist"
    [old] = build_plugins.build(["claude"], out, repo)
    kept = out / ".builds" / f"claude-{old['build_id']}"
    (out / "claude").unlink()
    kept.rename(out / "claude")  # the earlier layout
    (out / ".builds").rmdir()
    plugin = out / "claude" / "plugins" / "smooth-research"
    inode = (out / "claude").stat().st_ino
    holder = subprocess.Popen(["sh", "-c", "echo ready; read line; ls bin/rl; test -d ."], cwd=plugin,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "ready"
    (repo / "src/smooth_research/store.py").write_text((repo / "src/smooth_research/store.py").read_text() + "\n")
    build_plugins.build(["claude"], out, repo)
    assert (out / "claude").is_symlink()
    kept_old = out / ".builds" / f"claude-{old['build_id']}"
    assert kept_old.stat().st_ino == inode  # the directory itself, not a copy
    if Path("/proc/self/cwd").exists():  # where the process is now: in the directory, under its new name
        assert os.readlink(f"/proc/{holder.pid}/cwd") == str(kept_old / "plugins" / "smooth-research")
    out_text, _ = holder.communicate("go\n", timeout=30)
    assert holder.returncode == 0 and out_text.strip() == "bin/rl", out_text  # its working directory and its files were there

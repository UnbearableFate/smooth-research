#!/usr/bin/env python3
"""Assemble an installable marketplace per host from the shared core and that host's thin adapter.

    python3 scripts/build_plugins.py [--target claude|codex|all] [--output dist]

Shared sources: the Python package (pyproject.toml, uv.lock, src/smooth_research) and plugin/ (bin/rl and
the skills). Host adapters: hosts/<host>/ (manifest, hooks, host notes, substitutions.json). Placeholders such
as {{rl}} in skills and agents are filled per host. Only the standard library is used; digests are blake2b.

Every build lives in a directory of its own, dist/.builds/<host>-<build id>/, that is never changed once made, and
dist/<host> is a symbolic link to the current one, replaced atomically: a project's pin (research/state/rl) names
the build itself, not a path whose content changes under it. Old builds are not deleted (a project may still use
one, a rollback may need it, a printed job script may name it); the directory of the earlier layout is moved there
itself, not copied, so that whoever has it open or as a working directory goes on working.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import tempfile
import tomllib
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NAME = "smooth-research"
HOSTS = {"claude": ".claude-plugin/plugin.json", "codex": ".codex-plugin/plugin.json"}
CATALOGS = {"claude": ".claude-plugin/marketplace.json", "codex": ".agents/plugins/marketplace.json"}
PACKAGE_FILES = ("pyproject.toml", "uv.lock", ".python-version", "README.md", "docs/configuration.md")
IGNORED = {"__pycache__", ".venv", ".DS_Store", ".pytest_cache"}
PLACEHOLDER = re.compile(r"\{\{[a-z_]+\}\}")


def blake(data: bytes) -> str:
    return "blake2b:" + hashlib.blake2b(data, digest_size=32).hexdigest()


def files_under(root: Path):
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in IGNORED for part in rel.parts) or path.suffix in (".pyc", ".pyo"):
            continue
        if path.is_symlink():
            raise ValueError(f"symlinks are not supported in plugin sources: {path}")
        if path.is_file():
            yield rel, path


def sources(target: str, repo: Path) -> list[tuple[str, Path]]:
    """(destination, source) pairs; a host adapter may add files but never shadow a shared one."""
    pairs: dict[str, Path] = {}

    def add(dest: str, src: Path) -> None:
        if dest in pairs:
            raise ValueError(f"{target}: {dest} comes from both {pairs[dest]} and {src}; keep one source")
        pairs[dest] = src

    for name in PACKAGE_FILES:
        if (repo / name).is_file():
            add(name, repo / name)
    for rel, path in files_under(repo / "src" / "smooth_research"):
        add(f"src/smooth_research/{rel}", path)
    for rel, path in files_under(repo / "plugin"):
        add(str(rel), path)
    for rel, path in files_under(repo / "hosts" / target):
        if str(rel) != "substitutions.json":
            add(str(rel), path)
    return sorted(pairs.items())


def render(dest: str, data: bytes, subs: dict) -> bytes:
    """Fill host placeholders in skills and agents: SKILL.md and agents get the 'skill' map, other docs 'reference'."""
    if not dest.endswith(".md") or not dest.startswith(("skills/", "agents/")):
        return data
    table = subs["skill"] if dest.endswith("SKILL.md") or dest.startswith("agents/") else subs["reference"]
    text = data.decode("utf-8")
    for key, value in table.items():
        text = text.replace(key, value)
    left = PLACEHOLDER.findall(text)
    if left:
        raise ValueError(f"unfilled placeholders {sorted(set(left))} in {dest}")
    return text.encode("utf-8")


def check_versions(repo: Path) -> str:
    version = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    init = (repo / "src/smooth_research/__init__.py").read_text(encoding="utf-8")
    if f'__version__ = "{version}"' not in init:
        raise ValueError(f"src/smooth_research/__init__.py __version__ differs from pyproject {version}")
    for target, manifest in HOSTS.items():
        data = json.loads((repo / "hosts" / target / manifest).read_text(encoding="utf-8"))
        if data.get("name") != NAME or data.get("version") != version:
            raise ValueError(f"hosts/{target}/{manifest}: name/version must be {NAME} {version}")
    return version


def short(digests: dict, size: int) -> str:
    return hashlib.blake2b(json.dumps(digests, sort_keys=True).encode(), digest_size=size).hexdigest()


def assemble(target: str, destination: Path, repo: Path, version: str) -> dict:
    """The build id is <source>-<build>: source digests the shared sources as written (before the host
    placeholders are filled), so the Claude and Codex builds of one source tree share it and a project used
    by both sees no plugin change (upgrade.same_source); build digests every file of this host's build."""
    subs = json.loads((repo / "hosts" / target / "substitutions.json").read_text(encoding="utf-8"))
    plugin = destination / "plugins" / NAME
    adapter = (repo / "hosts" / target).resolve()
    digests, shared = {}, {}
    for dest, src in sources(target, repo):
        raw = src.read_bytes()
        data = render(dest, raw, subs)
        out = plugin / dest
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        out.chmod(0o755 if src.stat().st_mode & 0o111 else 0o644)
        digests[dest] = blake(data)
        if adapter not in src.resolve().parents:
            shared[dest] = blake(raw)
    for required in ("bin/rl", "skills/smooth-research/SKILL.md", "skills/research-review/SKILL.md",
                     "skills/research-advise/SKILL.md", "skills/smooth-research/references/host.md",
                     "skills/smooth-research/references/workflow.md", "skills/smooth-research/references/team.md",
                     HOSTS[target], "hooks/hooks.json",
                     "pyproject.toml", "uv.lock", "src/smooth_research/cli.py"):
        if required not in digests:
            raise ValueError(f"{target} build is missing {required}")
    build_id = f"{short(shared, 8)}-{short(digests, 4)}"
    (plugin / ".build-id").write_text(build_id + "\n", encoding="utf-8")
    catalog = json.loads((repo / CATALOGS[target]).read_text(encoding="utf-8"))
    entry = next(p for p in catalog["plugins"] if p["name"] == NAME)
    entry["source"] = (f"./plugins/{NAME}" if target == "claude" else {"source": "local", "path": f"./plugins/{NAME}"})
    catalog["plugins"] = [entry]
    out = destination / CATALOGS[target]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    record = {"target": target, "name": NAME, "version": version, "build_id": build_id,
              "files": dict(sorted(digests.items()))}
    (destination / "BUILD.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return record


def archive(source: Path, output: Path, prefix: str) -> None:
    """Stable order, timestamps and modes: equal inputs give equal archives."""
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for rel, path in files_under(source):
            info = zipfile.ZipInfo(f"{prefix}/{rel}", date_time=(2020, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (0o100000 | (path.stat().st_mode & 0o777)) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(info, path.read_bytes())


BUILDS = ".builds"


def _exchange(a: Path, b: Path) -> bool:
    """Swap two paths in one step (renameat2 with RENAME_EXCHANGE). False only where the system has no such call or the
    file system does not do it (ENOSYS, EINVAL, ENOTSUP); any other failure (a full disk, a permission) is raised: the
    earlier directory is not touched then."""
    import ctypes
    import errno
    try:
        fn = ctypes.CDLL(None, use_errno=True).renameat2
    except (OSError, AttributeError):
        return False
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    if fn(-100, os.fsencode(a), -100, os.fsencode(b), 2) == 0:  # AT_FDCWD, RENAME_EXCHANGE
        return True
    code = ctypes.get_errno()
    if code in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP):
        return False
    raise OSError(code, os.strerror(code), str(b))


def _link(output: Path, target: str, build_dir: Path) -> None:
    """dist/<target> as a relative symbolic link to build_dir, put in place by renaming a new link over the old
    one, so a reader sees the old build or the new one. Where the earlier layout left a directory there, the link
    and the directory are swapped in one step (it is kept under .builds first: _adopt), so the entry a pin names never
    stops existing; without that call the directory is moved aside, the link renamed in, and the directory put back if
    that fails."""
    link = output / target
    temp = output / f".{target}.link-{os.getpid()}"
    temp.unlink(missing_ok=True)
    temp.symlink_to(os.path.relpath(build_dir, output))
    try:
        if link.exists() and not link.is_symlink():  # the earlier layout
            kept = _kept_name(output, target, link)  # (read while it is still the entry)
            if _exchange(temp, link):
                _keep(temp, kept)  # the earlier directory, now at the temporary name
                return
            aside = output / f".{target}.earlier-{os.getpid()}"
            os.rename(link, aside)
            try:
                os.replace(temp, link)
            except OSError:
                os.rename(aside, link)  # the entry is back as it was
                raise
            _keep(aside, kept)
            return
        os.replace(temp, link)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _kept_name(output: Path, target: str, old: Path) -> Path | None:
    """The build directory the earlier layout's directory is, by the build id its BUILD.json holds."""
    try:
        return output / BUILDS / f"{target}-{json.loads((old / 'BUILD.json').read_text(encoding='utf-8'))['build_id']}"
    except (OSError, ValueError, KeyError):
        return None


def _keep(old: Path, kept: Path | None) -> None:
    """The earlier directory itself, not a copy of it, becomes the build directory it is: whoever has it open or as its
    working directory (an installer, a shell in the plugin's folder) goes on working, and its files are what they
    were. The copy that was made of it before (_adopt) is replaced by it. Without a name for it, or when that cannot
    be done, it is removed, as a copy of it is kept."""
    if kept is None:
        shutil.rmtree(old, ignore_errors=True)
        return
    copy = None
    try:
        if kept.exists():
            copy = kept.with_name(f".{kept.name}.copy-{os.getpid()}")
            os.rename(kept, copy)
        os.rename(old, kept)
    except OSError:
        if copy is not None and not kept.exists():
            os.rename(copy, kept)  # the copy is back where it was
            copy = None
        shutil.rmtree(old, ignore_errors=True)
    if copy is not None:
        shutil.rmtree(copy, ignore_errors=True)


def _adopt(output: Path, target: str) -> None:
    """The earlier layout kept the build itself at dist/<target>. A copy of it becomes a build directory of its own,
    named by the build id its BUILD.json holds, so that a link can take its place; the original stays where it is,
    usable by what names it, until the link replaces it (_link)."""
    old = output / target
    if old.is_symlink() or not old.exists():
        return
    record = json.loads((old / "BUILD.json").read_text(encoding="utf-8"))
    kept = output / BUILDS / f"{target}-{record['build_id']}"
    if kept.exists():  # the same build was kept already
        return
    kept.parent.mkdir(parents=True, exist_ok=True)
    partial = kept.with_name(f".{kept.name}.copy-{os.getpid()}")
    shutil.rmtree(partial, ignore_errors=True)
    shutil.copytree(old, partial, symlinks=True)
    partial.rename(kept)


def build(targets: list[str], output: Path, repo: Path = REPO) -> list[dict]:
    output, repo = output.resolve(), repo.resolve()
    protected = [repo / d for d in ("src", "plugin", "hosts", "scripts", "tests", "design")]
    if output == repo or any(output == p or p in output.parents or output in p.parents for p in protected):
        raise ValueError(f"output {output} overlaps the sources")
    version = check_versions(repo)
    output.mkdir(parents=True, exist_ok=True)
    for target in targets:
        old = output / target
        if old.is_symlink():
            if BUILDS not in Path(os.readlink(old)).parts:
                raise ValueError(f"refusing to replace a link that is not to a build: {old}")
        elif old.exists() and not (old / "BUILD.json").is_file():
            raise ValueError(f"refusing to replace a directory that is not a build: {old}")
    results = []
    with tempfile.TemporaryDirectory(prefix=".build-", dir=output) as work:
        staging = Path(work)
        for target in targets:  # assemble and validate every target before replacing any output
            record = assemble(target, staging / target, repo, version)
            name = f"{NAME}-{target}-{version}.zip"
            archive(staging / target, staging / name, f"{NAME}-{target}")
            results.append({**record, "archive": str(output / name)})
        for record in results:
            target = record["target"]
            _adopt(output, target)
            kept = output / BUILDS / f"{target}-{record['build_id']}"
            kept.parent.mkdir(parents=True, exist_ok=True)
            if not kept.exists():  # a build that exists is that build: equal sources give an equal id, and it is kept as it is
                (staging / target).rename(kept)
            _link(output, target, kept)
            name = Path(record["archive"]).name
            (staging / name).replace(output / name)
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", choices=[*HOSTS, "all"], default="all")
    parser.add_argument("--output", type=Path, default=REPO / "dist")
    args = parser.parse_args()
    try:
        results = build(list(HOSTS) if args.target == "all" else [args.target], args.output)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(2, f"build failed: {exc}\n")
    for r in results:
        print(f"{r['target']}: {len(r['files'])} files, build {r['build_id']} -> "
              f"{(args.output / r['target']).resolve() / 'plugins' / NAME}  (dist/{r['target']} links to it; {r['archive']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

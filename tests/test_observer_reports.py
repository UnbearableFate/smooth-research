"""What the observer reports and nothing else does: a session stopped by its usage limit, this machine's disks, and
an accepted task's worktree that nothing needs (design 2026-11-30 bugfix 010-012, 5)."""

from __future__ import annotations

import json
import shutil
from collections import namedtuple

import flow
import pytest
from flow import ok

from smooth_research import herdr, observe, usage, watch
from test_watch import S, fake, opened  # noqa: F401  (the fake herdr fixture)

LIMIT = "  ⎿  You've hit your session limit · resets 3pm (Asia/Tokyo)\n\n> "


@pytest.fixture
def screen(monkeypatch):
    shown = {"text": "› ready"}
    monkeypatch.setattr(herdr, "read", lambda target: shown["text"])
    return shown


def _question(project, rl) -> None:
    ok(rl("question", "--to", S, "--on", "T-0001", "--text", "which arm first?", who="coordinator"))


def mine(fake, project) -> list[str]:
    pane = opened(project)[S]["herdr_pane"]
    return [t for p, t in fake.prompts if p == pane]


def test_a_session_stopped_by_its_limit_is_reported_typed_nothing_and_reminded_once_after(project, rl, fake,
                                                                                         screen):
    flow.approved(project, rl)
    screen["text"] = LIMIT
    watch.beat(project)
    assert S in json.loads((project.project.state_dir / observe.LIMITS).read_text())
    n = len(mine(fake, project))
    _question(project, rl)  # a command types it (its notice is a pointer); the observer adds nothing while stopped
    typed = len(mine(fake, project))
    watch.beat(project)
    assert len(mine(fake, project)) == typed
    status = ok(rl("status"))
    assert "stopped by a usage limit" in status and S in status
    screen["text"] = LIMIT + "\nYour claude.ai usage limit has reset. Continue the task"
    out = watch.beat(project)["actions"]
    assert any("reminded of" in o for o in out) and "usage limit has passed" in mine(fake, project)[-1]
    assert len(mine(fake, project)) == typed + 1 > n
    watch.beat(project)
    assert len(mine(fake, project)) == typed + 1  # once per episode
    assert "stopped by a usage limit" not in ok(rl("status"))
    with project.read() as tx:
        assert not [e for e in tx.all("Event", type="notice") if "not taken up" in (e.get("summary") or "")]


def test_a_session_working_again_ends_its_episode_without_a_reminder(project, rl, fake, screen):
    flow.approved(project, rl)
    screen["text"] = LIMIT
    watch.beat(project)
    _question(project, rl)
    typed = len(mine(fake, project))
    fake.set(opened(project)[S]["herdr_pane"], "working")
    assert any("working again" in o for o in watch.beat(project)["actions"])
    assert len(mine(fake, project)) == typed
    assert set(json.loads((project.project.state_dir / observe.LIMITS).read_text())) <= {observe.RECOVERED}


def test_a_passed_reset_with_the_text_still_shown_waits_for_a_reading_with_room(project, rl, fake, screen,
                                                                               monkeypatch):
    flow.approved(project, rl)
    readings = {"claude": {"at": "2026-11-30T00:00:00+00:00", "windows": [
        {"name": "5h", "used": 100.0, "resets_at": 1.0}]}}
    monkeypatch.setattr(usage, "reading", lambda host: readings.get(host))
    screen["text"] = LIMIT
    watch.beat(project)
    _question(project, rl)
    typed = len(mine(fake, project))
    watch.beat(project)  # its estimated reset (from the reading) has passed, the pane still says it: wait
    assert len(mine(fake, project)) == typed
    readings["claude"] = {"at": "2099-01-01T00:00:00+00:00", "windows": [
        {"name": "5h", "used": 3.0, "resets_at": 99999999999.0}]}
    watch.beat(project)
    assert len(mine(fake, project)) == typed + 1


def test_a_disk_entering_a_lower_band_is_reported_and_told_once(project, rl, fake, screen, monkeypatch):
    flow.approved(project, rl)
    usage_t = namedtuple("usage", "total used free")
    free = {"gb": 500.0}
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage_t(1000e9, 1000e9 - free["gb"] * 1e9,
                                                                free["gb"] * 1e9))
    watch._open_failed.clear()
    from test_watch import _live_coordinator
    _live_coordinator(project, fake)
    ok(rl("session", "open", "coordinator", "--print"))
    watch.beat(project)
    assert "disk ok" in ok(rl("status"))
    free["gb"] = 8.0  # 0.8%: below the share and below the space
    (project.project.state_dir / observe.HEALTH).write_text(json.dumps({**json.loads(
        (project.project.state_dir / observe.HEALTH).read_text()), "at": "2000-01-01T00:00:00+00:00"}))
    out = watch.beat(project)["actions"]
    assert any(o.startswith("low disk:") for o in out)
    assert "low: " in ok(rl("status"))
    health = json.loads((project.project.state_dir / observe.HEALTH).read_text())
    assert set(health["bands"].values()) == {3}
    again = watch.beat(project)["actions"]  # sampled again only after health_minutes; the band stands
    assert not any(o.startswith("low disk:") for o in again)


def test_a_large_disk_low_only_by_its_share_is_in_the_first_band():
    assert observe._band(free_gb=400, percent=4, min_gb=20, min_percent=5) == 1
    assert observe._band(free_gb=4, percent=40, min_gb=20, min_percent=5) == 3
    assert observe._band(free_gb=400, percent=40, min_gb=20, min_percent=5) == 0


def test_an_old_sample_is_shown_as_unknown(project):
    (project.project.state_dir / observe.HEALTH).write_text(json.dumps({"at": "2000-01-01T00:00:00+00:00",
                                                                        "disks": [], "bands": {}}))
    assert "unknown" in observe.health_line(project)


def test_an_accepted_tasks_worktree_nothing_needs_is_reported_to_the_coordinator_until_it_is_gone(project, rl):
    flow.concluded(project, rl)  # T-0002 accepted; its acceptor's session is not open here
    [item] = [i for i in flow.items(project, "coordinator", reports=True) if i.type == "cleanup-worktree"]
    assert item.subject == "T-0002" and "git worktree remove" in item.note
    assert "cleanup-worktree" not in flow.types(project, "coordinator")  # a report, not work
    path = flow.worktree(project, "T-0002")
    shutil.rmtree(path)
    assert "cleanup-worktree" not in flow.types(project, "coordinator", reports=True)


def test_a_worktree_a_result_was_read_from_gets_no_report(project, rl, monkeypatch):
    from smooth_research import tasks
    flow.concluded(project, rl)
    monkeypatch.setattr(tasks, "_results_in", lambda tx, p, t, path, *more: (["out.json abc (RES-0001)"], []))
    assert "cleanup-worktree" not in flow.types(project, "coordinator", reports=True)


# -- design 2026-12-01, C5, C6 ---------------------------------------------------------------------------------------------


def test_the_limit_state_of_a_session_closed_while_it_was_limited_does_not_stay(project, rl, fake, screen):
    flow.approved(project, rl)
    screen["text"] = LIMIT
    watch.beat(project)
    path = project.project.state_dir / observe.LIMITS
    assert S in json.loads(path.read_text())
    ok(rl("session", "close", S, "--force"))  # closed while limited
    watch.beat(project)
    assert S not in json.loads(path.read_text())  # nothing left to turn into "unknown" when it goes stale
    assert "stopped by a usage limit" not in ok(rl("status"))


def _disks(monkeypatch, free_gb: float, total_gb: float = 1000.0):
    usage_t = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage_t(total_gb * 1e9, (total_gb - free_gb) * 1e9, free_gb * 1e9))


def _sample_again(project):
    path = project.project.state_dir / observe.HEALTH
    path.write_text(json.dumps({**json.loads(path.read_text()), "at": "2000-01-01T00:00:00+00:00"}))


def test_a_disk_that_moves_across_the_line_is_told_once_until_it_is_clearly_back_over_it(project, rl, fake, screen,
                                                                                         monkeypatch):
    """min 20 GB and 5%: below that is band 1. A device that crosses it and back by a little is not told at each step; it is
    told again after the space is more than 10% above the line (and the share too)."""
    from test_watch import _live_coordinator
    flow.approved(project, rl)
    _live_coordinator(project, fake)
    ok(rl("session", "open", "coordinator", "--print"))

    def told() -> bool:
        return any(o.startswith("low disk:") for o in watch.beat(project)["actions"])
    _disks(monkeypatch, 500.0)
    watch.beat(project)  # a first sample: fine
    _disks(monkeypatch, 19.0, total_gb=1000.0)  # 1.9%: below both
    _sample_again(project)
    assert told()
    for free in (21.0, 19.5, 21.5, 19.0):  # up and down across the line, never clearly over it
        _disks(monkeypatch, free, total_gb=100.0 if free > 20 else 1000.0)
        _sample_again(project)
        assert not told(), free
    _disks(monkeypatch, 40.0, total_gb=100.0)  # 40 GB and 40%: clearly over: the memory of the reminder goes
    _sample_again(project)
    assert not told()
    health = json.loads((project.project.state_dir / observe.HEALTH).read_text())
    assert not health["reminded"]
    _disks(monkeypatch, 19.0, total_gb=1000.0)
    _sample_again(project)
    assert told()  # and a new fall is told again

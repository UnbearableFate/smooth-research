"""Plugin updates never stop a project: the frozen projects of earlier record formats restore and keep working
with every command, an older store is upgraded in place with a copy of its database, a project written by a
newer plugin stays readable, and a project from before the 2026-11 redesign is refused with what to do."""

import json
from pathlib import Path

import pytest

from smooth_research import schema, snapshot, store as store_mod, upgrade
from smooth_research.project import find_project
from smooth_research.store import Store
from smooth_research.upgrade import Migration

FROZEN = Path(__file__).parent / "fixtures" / "projects"

READS = [("status",), ("tree",), ("history",), ("doctor",), ("upgrade",), ("task", "list"), ("hypothesis", "list"),
         ("run", "show"), ("inbox", "--for", "coordinator"), ("inbox", "--for", "user"), ("pack", "--for", "coordinator"),
         ("pack", "--for", "scientist-T-0002"), ("view",)]


@pytest.fixture(autouse=True)
def no_plugin_build(monkeypatch):
    monkeypatch.delenv("SMOOTH_RESEARCH_BUILD", raising=False)


def restored(frozen: str, tmp_path, monkeypatch) -> tuple[Path, dict]:
    target = tmp_path / "project"
    out = snapshot.restore(str(FROZEN / frozen), str(target))
    assert out["problems"] == [], out["problems"]
    monkeypatch.chdir(target)
    return target, json.loads((FROZEN / frozen / "snapshot.json").read_text())


@pytest.mark.parametrize("frozen", sorted(p.name for p in FROZEN.iterdir() if p.is_dir()))
def test_frozen_projects_of_earlier_formats_keep_working(frozen, tmp_path, rl, monkeypatch):
    _, data = restored(frozen, tmp_path, monkeypatch)
    ids = [rec["id"] for label, rows in data["nodes"].items() if label not in ("Event", "Request", "Meta")
           for rec in rows]
    for args in [*READS, *[("show", i) for i in ids]]:
        code, _, err = rl(*args)
        assert code == 0, (args, err)
    writes = [(("hypothesis", "add", "--title", "Another", "--statement", "s", "--purpose", "p"), "coordinator"),
              (("phase", "create", "--title", "Phase 2"), "coordinator")]
    if "MSG-0001" in ids:
        writes.append((("question", "--close", "MSG-0001"), "coordinator"))
    for args, who in writes:
        code, _, err = rl(*args, who=who)
        assert code == 0, (args, err)


def _set_version(root: Path, version: int) -> None:
    with Store(find_project(str(root)), "test").write() as tx:
        tx.set_meta(schema_version=version)


LATEST = f"schema-{schema.SCHEMA_VERSION}"


def test_the_latest_format_has_a_frozen_project():
    assert (FROZEN / LATEST / "snapshot.json").is_file()


def test_dispatch_wait_survives_restore_and_older_tasks_keep_no_wait(tmp_path, rl, monkeypatch):
    from smooth_research import inbox

    old = tmp_path / "old"
    with monkeypatch.context() as older:
        for module in (schema, snapshot, store_mod, upgrade):
            older.setattr(module, "SCHEMA_VERSION", 9)
        snapshot.restore(str(FROZEN / "schema-9"), str(old))
    code, out, err = rl("--project", old, "upgrade")
    assert code == 0 and f"from format 9 to {schema.SCHEMA_VERSION} in place" in out, err
    with Store(find_project(str(old)), "test").read() as tx:
        assert tx.meta()["schema_version"] == schema.SCHEMA_VERSION
        assert not any(t.get("dispatch_wait_on") for t in tx.all("Task"))
        assert len(tx.events("project.upgrade")) == 2
    assert len(list((old / "research/state/backups").glob("schema-9-*"))) == 1

    new = tmp_path / "new"
    snapshot.restore(str(FROZEN / "schema-10"), str(new))
    restored = Store(find_project(str(new)), "test")
    with restored.read() as tx:
        task = tx.require("T-0001")
        assert task["state"] == "active" and task["holder"] == "scientist-H1"
        assert task["dispatch_wait_on"]["target"] == "RQ-0002"
        items = inbox.for_recipient(tx, restored.project.config, "scientist-H1")
        assert any(i.type == "dispatch-wait" for i in items)
        assert not any(i.type == "hypothesis-task" for i in items)
    code, _, err = rl("--project", new, "request", "answer", "RQ-0002", "--by", "user", "--text", "yes",
                      who="coordinator")
    assert code == 0, err
    with restored.read() as tx:
        items = inbox.for_recipient(tx, restored.project.config, "scientist-H1")
        assert not any(i.type == "dispatch-wait" for i in items)
        assert any(i.type == "hypothesis-task" and "RQ-0002" in i.note for i in items)


def test_format_12_upgrades_a_format_11_project_and_leaves_its_consultations_and_reviews_as_they_were(tmp_path, rl,
                                                                                                    monkeypatch):
    root = tmp_path / "old"
    with monkeypatch.context() as older:  # restored as the format 11 plugin does: the project stays in format 11
        for module in (schema, snapshot, store_mod, upgrade):
            older.setattr(module, "SCHEMA_VERSION", 11)
        snapshot.restore(str(FROZEN / "schema-11"), str(root))
    data = json.loads((FROZEN / "schema-11" / "snapshot.json").read_text())
    monkeypatch.chdir(root)
    code, out, err = rl("upgrade")
    assert code == 0 and f"from format 11 to {schema.SCHEMA_VERSION} in place" in out, err
    assert len(list((root / "research/state/backups").glob("schema-11-*"))) == 1
    with Store(find_project(str(root)), "test").read() as tx:
        assert tx.meta()["schema_version"] == schema.SCHEMA_VERSION
        old = tx.require("RV-0001")
        assert old["review_kind"] == "design" and old.get("routes") is None  # what was there is unchanged
        assert len(tx.all("Ticket")) == len(data["nodes"]["Ticket"])
    code, out, err = rl("advise", "ask", "--question", "why?", "--routes", "H1", who="coordinator")  # the new writers work
    assert code == 0 and "AD-0001 waits for an advisor, about H-0001" in out, err


def test_a_guide_prints_in_a_project_of_the_older_format_without_upgrading_it(tmp_path, rl, monkeypatch):
    root = tmp_path / "old"
    with monkeypatch.context() as older:  # restored in format 11, as the format 11 plugin leaves it
        for module in (schema, snapshot, store_mod, upgrade):
            older.setattr(module, "SCHEMA_VERSION", 11)
        snapshot.restore(str(FROZEN / "schema-11"), str(root))
    monkeypatch.chdir(root)
    code, out, err = rl("guide", "subagents", who="scientist-H1")  # a guide with lines for each host
    assert code == 0 and "Claude Code:" in out and "Codex:" in out, err  # the session's host is not read: both print
    code, out, err = rl("guide", "extend-route", who="scientist-H1")
    assert code == 0 and "plan review" in out, err
    assert not list((root / "research/state/backups").glob("schema-*"))  # nothing was upgraded or copied
    code, out, err = rl("upgrade")
    assert code == 0 and f"from format 11 to {schema.SCHEMA_VERSION} in place" in out, err  # it was still in format 11


def test_the_frozen_format_12_project_holds_a_consultation_on_routes_and_a_plan_review(tmp_path, monkeypatch):
    _, data = restored("schema-12", tmp_path, monkeypatch)
    tickets = {t["id"]: t for t in data["nodes"]["Ticket"]}
    assert json.loads(tickets["AD-0001"]["routes"]) == ["H-0001"]
    assert tickets["RV-0002"]["review_kind"] == "plan" and tickets["RV-0002"]["status"] == "passed"
    assert tickets["RV-0001"].get("routes") is None  # the format 11 records are as they were


def test_the_frozen_format_13_project_holds_a_task_accepted_into_its_routes_branch(tmp_path, monkeypatch):
    _, data = restored("schema-13", tmp_path, monkeypatch)
    tasks = {t["id"]: t for t in data["nodes"]["Task"]}
    assert tasks["T-0002"]["merge_into"] == tasks["T-0001"]["branch"] and tasks["T-0002"]["state"] == "accepted"
    assert tasks["T-0001"]["state"] == "accepted" and tasks["T-0001"].get("merge_into") is None  # into the mainline
    assert [t["target_tip"] for t in json.loads(tasks["T-0002"]["tests"])]  # the test records name the target's tip
    attempts = {a["id"]: json.loads(a["cleanups"]) for a in data["nodes"]["Attempt"] if a.get("cleanups")}
    assert [c["for"] for c in attempts["ATT-0001-1"]] == ["command"] and "ran" not in attempts["ATT-0001-1"][0]
    assert attempts["ATT-0002-1"][0]["ran"] == "rm -rf out/single" and attempts["ATT-0002-1"][0]["exit"] == 0
    experiments = {e["id"]: e for e in data["nodes"]["Experiment"]}
    assert "cleanup" in json.loads(experiments["E-0001"]["manifest"])  # the manifest the records sealed
    run = json.loads(next(r for r in data["nodes"]["Run"] if r["id"] == "RUN-0001")["cleanup"])  # what the run was designed with
    assert run["design"] == experiments["E-0001"]["manifest_digest"] and run["cleanup"]["keep"] == "the final checkpoint"


def test_format_13_upgrades_a_format_12_project_and_reads_its_accepted_tasks_as_merged_into_the_mainline(tmp_path, rl,
                                                                                                         monkeypatch):
    from smooth_research import tasks
    root = tmp_path / "old"
    with monkeypatch.context() as older:  # restored as the format 12 plugin does
        for module in (schema, snapshot, store_mod, upgrade):
            older.setattr(module, "SCHEMA_VERSION", 12)
        snapshot.restore(str(FROZEN / "schema-12"), str(root))
    monkeypatch.chdir(root)
    code, out, err = rl("upgrade")
    assert code == 0 and "from format 12 to 13 in place" in out, err
    assert len(list((root / "research/state/backups").glob("schema-12-*"))) == 1
    with Store(find_project(str(root)), "test").write() as tx:
        tx.update("T-0002", {"state": "accepted", "merge_state": "merged", "merge_commit": "a" * 40})  # as an old acceptance
        assert tx.require("T-0002").get("merge_into") is None
        assert tasks.merge_target(tx, tx.require("T-0002")) is None  # the mainline, as every older record
        assert tasks.target_label(None) == "the mainline"


def test_a_project_from_before_the_redesign_is_refused_with_what_to_do(tmp_path, rl, monkeypatch):
    root, _ = restored("schema-5", tmp_path, monkeypatch)
    _set_version(root, 4)
    code, _, err = rl("status")
    assert code == 1 and "before the 2026-11 redesign" in err and "rl start --plan" in err


def test_a_project_written_by_a_newer_plugin_is_read_but_not_written(tmp_path, rl, monkeypatch):
    root, _ = restored(LATEST, tmp_path, monkeypatch)
    _set_version(root, schema.SCHEMA_VERSION + 1)
    assert rl("status")[0] == 0 and rl("tree")[0] == 0
    code, _, err = rl("phase", "create", "--title", "x", who="coordinator")
    assert code == 1 and "newer smooth-research" in err and "nothing was written" in err


def test_a_later_format_upgrades_the_frozen_project_in_place_with_a_copy(tmp_path, rl, monkeypatch):
    """A stand-in for the next record format: its migration runs once, under the lock, with a backup."""
    root, data = restored(LATEST, tmp_path, monkeypatch)
    nxt = schema.SCHEMA_VERSION + 1
    for module in (schema, store_mod, upgrade, snapshot):
        monkeypatch.setattr(module, "SCHEMA_VERSION", nxt, raising=False)

    def fill(tx) -> list[str]:
        hyps = tx.all("Hypothesis")
        return [f"{len(hyps)} hypothesis(es) looked at"]
    monkeypatch.setattr(upgrade, "MIGRATIONS", [*upgrade.MIGRATIONS, Migration(nxt, "a test migration", fill)])
    code, out, err = rl("upgrade")
    assert code == 0, err
    assert f"schema {nxt}" in out and "project.upgrade" in out
    backups = list((root / "research/state/backups").iterdir())
    assert [b.name.split("-")[1] for b in backups] == [str(nxt - 1)]
    with Store(find_project(), "test").read() as tx:
        assert tx.meta()["schema_version"] == nxt
        events = [e["summary"] for e in tx.all("Event")
                  if e["type"] == "project.upgrade" and f"schema {nxt - 1} -> {nxt}" in e["summary"]]
    assert len(events) == 1 and f"{len(data['nodes']['Hypothesis'])} hypothesis(es) looked at" in events[0]
    assert rl("upgrade")[0] == 0  # nothing more to do the second time
    with Store(find_project(), "test").read() as tx:
        assert len([e for e in tx.all("Event") if e["type"] == "project.upgrade"
                    and f"schema {nxt - 1} -> {nxt}" in e["summary"]]) == 1


def test_schema_7_fences_a_task_merging_under_the_old_rules(tmp_path, rl, monkeypatch):
    """llm-opt bugfix design 8.2, 1.5: a schema 6 task left merging gets its revision raised (an old acceptance
    process still running fails its revision check) and is its acceptor's to-do."""
    root, _ = restored("schema-6", tmp_path, monkeypatch)
    with Store(find_project(str(root)), "test").write() as tx:
        t = next(t for t in tx.all("Task") if t["state"] == "accepted" and t["kind"] == "execute")
        tx.update(t["id"], {"state": "delivered", "merge_state": "merging", "merge_commit": None})
        tx.set_meta(schema_version=6)
        tid, rev = t["id"], t["revision"]
    code, out, err = rl("upgrade")
    assert code == 0, err
    with Store(find_project(str(root)), "test").read() as tx:
        assert tx.meta()["schema_version"] == schema.SCHEMA_VERSION
        assert tx.require(tid)["revision"] == rev + 1
        assert [e for e in tx.all("Event", entity_id=tid) if e["type"] == "task.upgrade"]
    from smooth_research import inbox
    store = Store(find_project(str(root)), "test")
    with store.read() as tx:
        todo = [i for i in inbox.all_items(tx, store.project.config) if i.subject == tid]
    assert [i.type for i in todo] == ["acceptance-unfinished"], [(i.type, i.to) for i in todo]


def test_a_write_after_a_newer_plugin_upgraded_meanwhile_is_refused(tmp_path, rl, monkeypatch):
    """llm-opt bugfix design 8.2: the store checks the format again under the write lock."""
    from smooth_research.util import RLError
    root, _ = restored(LATEST, tmp_path, monkeypatch)
    old = Store(find_project(str(root)), "old")
    with old.read() as tx:
        assert tx.meta()["schema_version"] == schema.SCHEMA_VERSION
    with Store(find_project(str(root)), "new").write() as tx:  # a newer plugin's upgrade, after old looked
        tx.set_meta(schema_version=schema.SCHEMA_VERSION + 1)
    with pytest.raises(RLError) as err:
        with old.write() as tx:
            tx.set_meta(updated_at="x")
    assert err.value.code == "UNSUPPORTED" and "meanwhile" in err.value.message


def test_schema_7_attempts_get_their_duration_start_and_disposal_from_what_the_records_say(tmp_path, monkeypatch):
    """Design 2026-11-30 bugfix 010-012, section 0: only what the records support is filled in."""
    import shutil
    src = tmp_path / "schema-7"
    shutil.copytree(FROZEN / "schema-7", src)
    data = json.loads((src / "snapshot.json").read_text())
    nodes = data["nodes"]
    stamp = {"created_at": "2026-11-30T04:50:00+00:00", "updated_at": "2026-11-30T04:50:00+00:00"}
    nodes["Observation"].append({**stamp, "id": "OBS-run1", "attempt_id": "ATT-0001-1", "source": "local-shell",
                                 "observed_at": "2026-11-30T04:50:00+00:00", "received_at": "2026-11-30T04:50:00+00:00",
                                 "execution_state": "running", "outcome": "unknown", "content_digest": "x",
                                 "effect": "applied"})
    nodes["Event"].append({**stamp, "id": "EVT-000000", "seq": 0, "type": "run.record", "entity_id": "ATT-0001-1",
                           "actor": "researcher-T-0002", "summary": "OBS-run1 running/unknown -> applied"})
    atts = {a["id"]: a for a in nodes["Attempt"]}
    atts["ATT-0001-1"]["handled_at"] = "2026-11-30T04:55:24+00:00"  # the same second as its end, and later
    nodes["Event"].append({**stamp, "id": "EVT-000099", "seq": 99, "type": "run.handled", "entity_id": "ATT-0001-1",
                           "actor": "researcher-T-0002", "summary": "ATT-0001-1: imported"})
    atts["ATT-0002-1"]["handled_at"] = "2026-11-30T04:55:00+00:00"  # before its end
    nodes["Attempt"].append({"id": "ATT-0002-2", "run_id": atts["ATT-0002-1"]["run_id"], "index": 2,
                             "execution_state": "queued", "outcome": "unknown", "result_status": "absent",
                             "issues": [], "expected_end": "2026-11-30T05:25:24+00:00",
                             "resource": {"name": "hpc", "snapshot": "/ws/snapshots/abc"},
                             "submitted_by": "researcher-T-0002", "created_at": "2026-11-30T04:55:24+00:00",
                             "updated_at": "2026-11-30T04:55:24+00:00"})
    (src / "snapshot.json").write_text(json.dumps(data))
    out = snapshot.restore(str(src), str(tmp_path / "project"))
    assert out["problems"] == [], out["problems"]
    with Store(find_project(str(tmp_path / "project")), "test").read() as tx:
        one, two, three = (tx.require(a, "Attempt") for a in ("ATT-0001-1", "ATT-0002-1", "ATT-0002-2"))
    assert one["started_at"] == "2026-11-30T04:50:00+00:00" and one["disposed_of"] == one["last_record_id"]
    assert one["minutes"] == 1 and three["minutes"] == 30
    assert not two.get("disposed_of")
    assert three.get("started_at") is None and three["resource"]["layout"] == "snapshot"
    assert three["resource"]["source"] == "/ws/snapshots/abc"


def test_schema_7_migration_follows_the_order_rl_took_observations_in(tmp_path):
    """Review aa9f534 #5: an end taken after the handling stays outstanding; the start is the first one taken, not
    the first by id."""
    import shutil
    src = tmp_path / "schema-7"
    shutil.copytree(FROZEN / "schema-7", src)
    data = json.loads((src / "snapshot.json").read_text())
    nodes = data["nodes"]
    stamp = {"created_at": "2026-11-30T04:50:00+00:00", "updated_at": "2026-11-30T04:50:00+00:00"}

    def obs(oid, att, state, at, seq, outcome=None):
        outcome = outcome or ("success" if state == "ended" else "unknown")
        nodes["Observation"].append({**stamp, "id": oid, "attempt_id": att, "source": "pbs", "observed_at": at,
                                     "received_at": "2026-11-30T05:00:00+00:00", "execution_state": state,
                                     "outcome": outcome, "content_digest": oid, "effect": "applied"})
        nodes["Event"].append({**stamp, "id": f"EVT-{seq:06d}", "seq": seq, "type": "run.record", "entity_id": att,
                               "actor": "researcher-T-0002", "summary": f"{oid} {state}/{outcome} -> applied"})
    obs("OBS-z-first", "ATT-0001-1", "running", "2026-11-30T00:01:00+00:00", 1)
    obs("OBS-a-second", "ATT-0001-1", "running", "2026-11-30T00:30:00+00:00", 2)
    atts = {a["id"]: a for a in nodes["Attempt"]}
    atts["ATT-0002-1"]["handled_at"] = "2026-11-30T05:01:00+00:00"
    nodes["Event"].append({**stamp, "id": "EVT-000090", "seq": 90, "type": "run.handled", "entity_id": "ATT-0002-1",
                           "actor": "researcher-T-0002", "summary": "ATT-0002-1: looked"})
    obs("batch status", "ATT-0002-1", "ended", "2026-11-30T05:00:30+00:00", 80, "unknown")
    obs("batch", "ATT-0002-1", "ended", "2026-11-30T05:02:00+00:00", 95)  # an id that is the other's first word
    atts["ATT-0002-1"]["last_record_id"] = "batch"
    (src / "snapshot.json").write_text(json.dumps(data))
    assert snapshot.restore(str(src), str(tmp_path / "project"))["problems"] == []
    with Store(find_project(str(tmp_path / "project")), "test").read() as tx:
        one, two = tx.require("ATT-0001-1", "Attempt"), tx.require("ATT-0002-1", "Attempt")
    assert one["started_at"] == "2026-11-30T00:01:00+00:00"
    assert not two.get("disposed_of")  # the end taken after the handling is still news

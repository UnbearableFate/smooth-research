"""The evidence of routes, read once (design 2026-12-07, 3.2 and 5.2).

A scientist taking stock of its route (`rl hypothesis evidence H-x`) and an advisor asked about routes (its pack) read the
same account. Per route: its claim, its stages with their gates and what stands for each (a verdict, or the stop that
retired it), then the evidence, a row each led by its id, and the experiments with their sealed revisions. The first part
is what an explanation cannot do without; the evidence and the experiments are what a pack folds first, and each row names
where the whole is (`rl show EV-x`). Pure: it reads the records and writes nothing."""

from __future__ import annotations

from dataclasses import dataclass, field

from . import labels
from .research import STAGE, last_final, parent_of, route_of, stages_of
from .store import Tx

CLAIM, GATE, WHY, SUMMARY, QUESTION = 300, 240, 200, 240, 200  # characters of each kind of text a line carries
SHOWN = 40  # evidence rows `rl hypothesis evidence` prints before it folds the rest into their ids


def _cut(text: object, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n].rstrip() + f"… (+{len(text) - n} characters)"


@dataclass
class RouteView:
    route: str
    core: list[str]  # the route and its stages: claim or gate, and what stands for each
    evidence: list[str]  # the evidence on any of them, a row each, led by its id
    experiments: list[str]  # the experiments that test them, with their sealed revisions
    heads: list[bool] = field(default_factory=list)  # per core line: it names a route or a stage, or says what stands
    # for it (what a pack under pressure keeps, cut short); the rest (claim, gate, route decisions) goes first

    def lines(self, shown: int | None = SHOWN) -> list[str]:
        """Everything in order; the evidence beyond `shown` rows is folded into its ids and where to read it."""
        evidence = list(self.evidence)
        if shown is not None and len(evidence) > shown:
            rest = [row.split()[0] for row in evidence[shown:]]
            evidence = evidence[:shown] + [f"(+{len(rest)} more evidence rows, folded: {' '.join(rest)}; rl show EV-x)"]
        return self.core + evidence + self.experiments


def routes_in(tx: Tx, scope: list[str] | None) -> list[str]:
    """The routes a scope names, in tree order: each id as the route it belongs to (a stage names its route), "all" or
    no scope for every route of the tree. An id that is no hypothesis is an error that names it."""
    if not scope or "all" in scope:
        found = [h["id"] for h in labels.ordered(tx.all("Hypothesis")) if h.get("kind") != STAGE]
    else:
        found = []
        for hid in scope:
            tx.require(hid, "Hypothesis")
            route = route_of(tx, hid) or hid
            if route not in found:
                found.append(route)
    return found


def own_routes(tx: Tx, actor) -> list[str]:
    """The route a scientist's hypothesis task tests (its target's route); none for any other session."""
    from .roles import task_of
    if actor is None or actor.role != "scientist":
        return []
    task = task_of(tx, actor)
    if not task or task["kind"] != "hypothesis":
        return []
    return list(dict.fromkeys(route_of(tx, e["id"]) or e["id"] for e in tx.out(task["id"], "targets")
                              if e["label"] == "Hypothesis"))


def route_scientists(tx: Tx, routes: list[str]) -> dict[str, list[str]]:
    """The scientist sessions of the routes still being tested (design 2026-12-07, 3.4), each with its routes in scope. A
    route is being tested while a hypothesis task on it, or on one of its stages, is released and not yet delivered; a
    route with none (not scheduled, delivered, decided) has no scientist to reach."""
    from .roles import scientist_of
    found: dict[str, list[str]] = {}
    for route in routes:
        nodes = [route] + [k["id"] for _, k in stages_of(tx, route)]
        for tid in dict.fromkeys(e["id"] for n in nodes for e in tx.inc(n, "targets") if e["label"] == "Task"):
            task = tx.require(tid, "Task")
            if task["kind"] == "hypothesis" and task["state"] in ("open", "active", "blocked"):
                mine = found.setdefault(scientist_of(task), [])
                if route not in mine:
                    mine.append(route)
    return found


def _standing(tx: Tx, h: dict) -> str:
    """What stands for a hypothesis: its last final verdict or stop (with the reason), else its newest draft, else that
    nothing is decided; a retired or paused one says by which stop."""
    hid = h["id"]
    final = last_final(tx, hid, ("verdict", "stop"))
    if final:
        what = (f"verdict {final.get('evidence_status_set')}" if final["kind"] == "verdict"
                else f"stop, {final.get('disposition_set')}")
        return f"{final['id']} {what} (final): {_cut(final['rationale'], WHY)}"
    drafts = [d for e in tx.inc(hid, "decides") if (d := tx.require(e["id"], "Decision"))["kind"] in ("verdict", "stop")
              and d["state"] != "final"]
    if drafts:
        d = max(drafts, key=lambda x: x["id"])
        return f"no final decision; draft {d['id']} ({d['kind']}): {_cut(d['rationale'], WHY)}"
    return "no decision yet" + (f"; {h['disposition']}" if h["disposition"] not in ("active",) else "")


def _core(tx: Tx, route: dict, stages: list[tuple[int, dict]]) -> tuple[list[str], list[bool]]:
    """The lines of the route and its stages, with which of them are heads (a node's line, what stands for it)."""
    hid = route["id"]
    tier = f" tier {route['tier']}" if route.get("tier") else ""
    out = [(f"{hid} route {labels.name(route)} [{route['disposition']}/{route['evidence_status']}]{tier}: "
            f"{route['title']}", True), (f"{hid} claim: {_cut(route['statement'], CLAIM)}", False),
           (f"{hid} standing: {_standing(tx, route)}", True)]
    choices = [d for e in tx.inc(hid, "decides") if (d := tx.require(e["id"], "Decision"))["kind"] == "route"]
    if choices:  # the decisions the route's scientist recorded as choices: why its stages are what they are
        out.append((f"{hid} route decisions: " + "; ".join(f"{d['id']} ({d['state']}) {_cut(d['rationale'], 100)}"
                                                           for d in choices[-3:]), False))
    for depth, k in stages:
        parent = parent_of(tx, k["id"]) if depth > 1 else None  # a stage under another stage says which
        under = f" (under {labels.name(tx.require(parent, 'Hypothesis'))})" if parent else ""
        out += [(f"{k['id']} stage {labels.name(k)} [{k['disposition']}/{k['evidence_status']}]: {k['title']}{under}",
                 True), (f"{k['id']} gate: {_cut(k['statement'], GATE)}", False),
                (f"{k['id']} standing: {_standing(tx, k)}", True)]
    return [line for line, _ in out], [head for _, head in out]


def _evidence(tx: Tx, nodes: list[dict]) -> list[str]:
    """Each evidence record once, in tree order of the first node it bears on, with the nodes it supports or
    challenges, the results it came from and the experiment it is about."""
    found: dict[str, list[tuple[str, dict]]] = {}
    for h in nodes:
        for rel in ("supports", "challenges"):
            for e in tx.inc(h["id"], rel):
                found.setdefault(e["id"], []).append((rel, h))
    out = []
    for eid, bears in found.items():
        ev = tx.require(eid, "Evidence")
        on = "; ".join(f"{rel} {h['id']} ({labels.name(h)})" for rel, h in bears)
        results = [e["id"] for e in tx.out(eid, "from_result")]
        exps = [e["id"] for e in tx.out(eid, "about")]
        out.append(f"{eid} [{ev['evidence_level']}/{ev['validity']}] {on}: {_cut(ev['summary'], SUMMARY)}"
                   + (f" · results {','.join(results)}" if results else "") + (f" · experiment {','.join(exps)}"
                                                                              if exps else ""))
    return out


def _experiments(tx: Tx, nodes: list[dict]) -> list[str]:
    found: dict[str, list[str]] = {}
    for h in nodes:
        for e in tx.inc(h["id"], "tests"):
            found.setdefault(e["id"], []).append(h["id"])
    out = []
    for xid, tested in found.items():
        x = tx.require(xid, "Experiment")
        sealed = f"sealed {x['design_commit'][:10]}" if x.get("design_commit") else "draft"
        out.append(f"{xid}@{x['revision']} ({labels.name(x)}) [{sealed}] tests {', '.join(tested)}: "
                   f"{_cut(x['question'], QUESTION)}")
    return out


def route_view(tx: Tx, route: str) -> RouteView:
    r = tx.require(route, "Hypothesis")
    stages = stages_of(tx, route)
    nodes = [r] + [k for _, k in stages]
    core, heads = _core(tx, r, stages)
    return RouteView(route, core, _evidence(tx, nodes), _experiments(tx, nodes), heads)


def views(tx: Tx, scope: list[str] | None) -> list[RouteView]:
    return [route_view(tx, r) for r in routes_in(tx, scope)]


def render(found: list[RouteView], shown: int | None = SHOWN) -> list[str]:
    """What `rl hypothesis evidence` prints: each route as it reads, one blank line between."""
    out: list[str] = []
    for view in found:
        out += ([""] if out else []) + view.lines(shown)
    return out

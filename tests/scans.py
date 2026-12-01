"""Counting whole-label scans (design 2026-12-01, A6).

On LatticeDB 0.15 a scan of one label cost as much as the whole database; on 0.18.1 it costs only its own label, but a
rule that scans a label once per task still grows with tasks times records. The guard for that is to count, not to time:
the scans a computation makes (a label read with no filter, or filtered on a property that has no index) must be the
same however many tasks and records there are. `counting()` records every read through Tx.all, Tx.q and Tx.meta; a
read by an indexed property (id, or one of store.EXTRA_INDEXES) is not a scan."""

from __future__ import annotations

import re
from collections import Counter
from contextlib import contextmanager

from smooth_research import store as store_mod
from smooth_research.schema import ENTITIES

INDEXED: dict[str, set[str]] = {label: {"id"} for label in [*ENTITIES, "Meta"]}
for _label, _prop in store_mod.EXTRA_INDEXES:
    INDEXED[_label].add(_prop)

NODE = re.compile(r"\(\s*(\w+)\s*:\s*(\w+)\s*(\{[^}]*\})?\s*\)")
WHERE_EQ = re.compile(r"(\w+)\.(\w+)\s*=\s*\$")


def _classify_query(cypher: str) -> tuple[str, str] | None:
    """('label', how) for the first node pattern of a read that scans its label, None when an indexed property
    reaches it (written in the pattern's map or as an equality in WHERE)."""
    found = NODE.search(cypher)
    if not found:
        return None
    var, label, props = found.group(1), found.group(2), found.group(3) or ""
    wanted = INDEXED.get(label, {"id"})
    if any(f"{p}:" in props.replace(" ", "") for p in wanted):
        return None
    where = cypher.split("WHERE", 1)[1] if "WHERE" in cypher else ""
    if any(v == var and p in wanted for v, p in WHERE_EQ.findall(where)):
        return None
    return label, "filtered" if props or where else "plain"


@contextmanager
def counting():
    """A Counter of the scans made inside the block, keyed by (label, how)."""
    scans: Counter = Counter()
    real_all, real_q, real_meta = store_mod.Tx.all, store_mod.Tx.q, store_mod.Tx.meta
    nested = [0]  # all and meta read through q: only the outermost call counts

    def all_(self, label, **equals):
        if not nested[0] and (not equals or any(k not in INDEXED.get(label, {"id"}) for k in equals)):
            scans[(label, "filtered" if equals else "plain")] += 1
        nested[0] += 1
        try:
            return real_all(self, label, **equals)
        finally:
            nested[0] -= 1

    def q(self, cypher, **params):
        if not nested[0]:
            hit = _classify_query(cypher)
            if hit:
                scans[hit] += 1
        nested[0] += 1
        try:
            return real_q(self, cypher, **params)
        finally:
            nested[0] -= 1

    def meta(self):
        if not nested[0]:
            scans[("Meta", "plain")] += 1  # one read of the single Meta record (its label is scanned for it)
        nested[0] += 1
        try:
            return real_meta(self)
        finally:
            nested[0] -= 1

    store_mod.Tx.all, store_mod.Tx.q, store_mod.Tx.meta = all_, q, meta
    try:
        yield scans
    finally:
        store_mod.Tx.all, store_mod.Tx.q, store_mod.Tx.meta = real_all, real_q, real_meta


@contextmanager
def queries():
    """The number of every query made inside the block, however it was reached (one list item). counting() sees the scans of
    a label; a rule that asks the records by id once per task and per event makes no scan, and still grows with tasks
    times events: this is the count that sees it (design 2026-12-01, A5)."""
    count = [0]
    real_q = store_mod.Tx.q

    def q(self, cypher, **params):
        count[0] += 1
        return real_q(self, cypher, **params)
    store_mod.Tx.q = q
    try:
        yield count
    finally:
        store_mod.Tx.q = real_q

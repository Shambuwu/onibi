"""Declared per-loadout capacity arithmetic, not unlock or eligibility inference."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from inventory import (CaptureStamp, Coverage, InventoryError, Observation, Snapshot,
                       Source, _check_obs, _id, _nonnegative, synthetic_demo)
from manual_inventory import _object, _enum, _observation, read_json_document

SCHEMA_VERSION = 1
MAX_LINES = 128  # Input budget, not an asserted game limit.
MAX_DECLARED_NUMBER = 10**12  # Defensive arithmetic bound, not a game cap.
EVIDENCE = {
    "rule": "separate-declared-capacity-budgets",
    "source": "https://www.gamecity.ne.jp/manual/t2wNiSht/steam/usa/4000.html",
    "verified_game_build": None,
}


def _bounded_nonnegative(value):
    _nonnegative(value)
    if value > MAX_DECLARED_NUMBER:
        raise InventoryError("Loadout value outside arithmetic budget")


class Pool(StrEnum):
    NINJUTSU = "ninjutsu"
    ONMYO = "onmyo"
    PRIMARY = "guardian-primary"
    SECONDARY = "guardian-secondary"

    @property
    def guardian(self):
        return self in (Pool.PRIMARY, Pool.SECONDARY)


@dataclass(frozen=True)
class Allocation:
    # IDs identify declared allocation lines within a pool, not core instances.
    line_id: str
    cost_milli: Observation[int]
    count: Observation[int]

    def __post_init__(self):
        _id(self.line_id)
        _check_obs(self.cost_milli, _bounded_nonnegative)
        _check_obs(self.count, _bounded_nonnegative)

    def to_dict(self):
        return {"line_id": self.line_id, "cost_milli": self.cost_milli.to_dict(),
                "count": self.count.to_dict()}

    @property
    def total(self) -> int | None:
        # Nonnegative declared allocation count and cost, not replenishable charges.
        cost, count = self.cost_milli, self.count
        if (cost.known and cost.value == 0) or (count.known and count.value == 0):
            return 0
        if cost.known and count.known:
            return cost.value * count.value
        return None


@dataclass(frozen=True)
class LoadoutPool:
    pool: Pool
    capacity_milli: Observation[int]
    coverage: Coverage
    allocations: tuple[Allocation, ...]
    spirit_id: Observation[str] = Observation.missing()

    def __post_init__(self):
        if not isinstance(self.pool, Pool) or not isinstance(self.coverage, Coverage):
            raise InventoryError("Invalid loadout pool or coverage")
        _check_obs(self.capacity_milli, _bounded_nonnegative)
        _check_obs(self.spirit_id, lambda value: _id(value) if value is not None else None)
        if not self.pool.guardian and self.spirit_id.known:
            raise InventoryError("Jutsu pool cannot have a spirit identity")
        if not isinstance(self.allocations, tuple) or len(self.allocations) > MAX_LINES:
            raise InventoryError("Invalid allocation collection")
        seen = set()
        for line in self.allocations:
            if not isinstance(line, Allocation) or line.line_id in seen:
                raise InventoryError("Invalid or duplicate allocation line")
            seen.add(line.line_id)
            if self.pool.guardian and line.count.known and line.count.value != 1:
                raise InventoryError("A declared Soul Core allocation is one core")
        if self.coverage == Coverage.UNAVAILABLE and self.allocations:
            raise InventoryError("Unavailable loadout cannot contain allocations")
        if self.pool.guardian and self.spirit_id.known and self.spirit_id.value is None:
            if self.allocations or self.capacity_milli.known or self.coverage != Coverage.UNAVAILABLE:
                raise InventoryError("Unassigned spirit cannot have a loadout or capacity")

    def to_dict(self):
        return {"pool": self.pool.value, "capacity_milli": self.capacity_milli.to_dict(),
                "coverage": self.coverage.value, "allocations": [a.to_dict() for a in self.allocations],
                "spirit_id": self.spirit_id.to_dict()}

    def _single_line_relief(self, exact, total, capacity):
        """Arithmetic only: minimal reduction within a single declared jutsu line.

        Do not rank the options, assume allowed in-game counts, equate counts
        to charges or use another pool's capacity. Partial data cannot prove fit.
        """
        result={"status":"not-applicable","options":[]}
        if self.pool.guardian:
            return result
        if not exact or capacity is None:
            result["status"]="withheld-incomplete"
            return result
        excess=total-capacity
        if excess<=0:
            result["status"]="already-within-budget"
            return result
        for line in self.allocations:
            if not line.cost_milli.known or not line.count.known:
                continue
            cost=line.cost_milli.value
            count=line.count.value
            if cost<=0 or count<=0:
                continue
            units=(excess+cost-1)//cost
            if units>count:
                continue
            new_total=total-units*cost
            result["options"].append({
                "line_id":line.line_id,"before_count":count,"after_count":count-units,
                "reduce_count":units,"freed_milli":units*cost,
                "resulting_cost_milli":new_total,"remaining_milli":capacity-new_total})
        result["status"]="declared-options" if result["options"] else "no-single-line-fit"
        return result

    def evaluate(self):
        totals = [line.total for line in self.allocations]
        lower = sum(value for value in totals if value is not None)
        unknown = sum(value is None for value in totals)
        exact = self.coverage == Coverage.COMPLETE and unknown == 0
        capacity = self.capacity_milli.value if self.capacity_milli.known else None
        if self.coverage == Coverage.UNAVAILABLE:
            state = "unavailable"
        elif capacity is not None and lower > capacity:
            state = "over-budget"
        elif exact and capacity is not None:
            state = "within-observed-budget"
        else:
            state = "unknown"
        return {
            "pool": self.pool.value, "spirit_id": self.spirit_id.to_dict(), "status": state,
            "capacity_milli": capacity, "known_cost_lower_milli": lower if self.coverage != Coverage.UNAVAILABLE else None,
            "exact_cost_milli": lower if exact else None, "unknown_allocations": unknown if self.coverage != Coverage.UNAVAILABLE else None,
            "coverage": self.coverage.value, "remaining_milli": capacity-lower if exact and capacity is not None else None,
            "minimum_excess_milli": max(0, lower-capacity) if state == "over-budget" else None,
            "single_line_relief": self._single_line_relief(exact, lower, capacity),
            "allocations": [{"line_id": line.line_id, "total_milli": total}
                            for line, total in zip(self.allocations, totals)],
        }


@dataclass(frozen=True)
class LoadoutBudget:
    stamp: CaptureStamp
    pools: tuple[LoadoutPool, ...]

    def __post_init__(self):
        if not isinstance(self.stamp, CaptureStamp) or not isinstance(self.pools, tuple):
            raise InventoryError("Invalid loadout identity or pools")
        seen = set()
        for pool in self.pools:
            if not isinstance(pool, LoadoutPool) or pool.pool in seen:
                raise InventoryError("Invalid or duplicate loadout pool")
            seen.add(pool.pool)
        if seen != set(Pool):
            raise InventoryError("Declare all four separate pools, including unavailable")

    def assert_bound_to(self, snapshot: Snapshot):
        if not isinstance(snapshot, Snapshot) or self.stamp != snapshot.before or self.stamp != snapshot.after:
            raise InventoryError("Loadout identity or revision does not match inventory")

    def to_dict(self):
        return {"loadout_schema_version": SCHEMA_VERSION, "source": self.stamp.source.value,
                "session": self.stamp.session, "character": self.stamp.character,
                "revision": self.stamp.revision, "build_sha256": self.stamp.build_sha256,
                "pools": [p.to_dict() for p in self.pools]}

    def evaluate(self, snapshot: Snapshot):
        self.assert_bound_to(snapshot)
        return {"source": self.stamp.source.value,
                "inventory_coverage": snapshot.coverage.value,
                "pools": [p.evaluate() for p in sorted(self.pools, key=lambda x: list(Pool).index(x.pool))],
                "eligibility": "unknown", "evidence": EVIDENCE.copy(),
                "scope": "Capacity arithmetic only. Single-line jutsu reductions are hypothetical arithmetic, not permitted count choices or recommendations. No skill unlock, slot, core ownership, rank, active effect, or Anima claims."}


def manual_template(snapshot: Snapshot):
    if snapshot.before.source != Source.MANUAL:
        raise InventoryError("Manual loadout template requires manual inventory")
    return LoadoutBudget(snapshot.before, tuple(
        LoadoutPool(p, Observation.missing(), Coverage.UNAVAILABLE, ()) for p in Pool))


def parse_manual_loadout(value):
    d = _object(value, ("loadout_schema_version", "source", "session", "character",
                        "revision", "build_sha256", "pools"))
    if type(d["loadout_schema_version"]) is not int or d["loadout_schema_version"] != SCHEMA_VERSION:
        raise InventoryError("Unsupported loadout schema")
    if d["source"] != Source.MANUAL.value:
        raise InventoryError("Loadout import accepts only explicitly manual observations")
    stamp = CaptureStamp(Source.MANUAL, d["session"], d["character"], d["revision"], d["build_sha256"])
    if type(d["pools"]) is not list or len(d["pools"]) != len(Pool):
        raise InventoryError("Expected exactly four pool records")
    pools = []
    for raw in d["pools"]:
        p = _object(raw, ("pool", "capacity_milli", "coverage", "allocations", "spirit_id"))
        if type(p["allocations"]) is not list or len(p["allocations"]) > MAX_LINES:
            raise InventoryError("Invalid allocation collection")
        lines = []
        for raw_line in p["allocations"]:
            line = _object(raw_line, ("line_id", "cost_milli", "count"))
            lines.append(Allocation(line["line_id"], _observation(line["cost_milli"]), _observation(line["count"])))
        pools.append(LoadoutPool(_enum(Pool, p["pool"], "loadout pool"), _observation(p["capacity_milli"]),
                                 _enum(Coverage, p["coverage"], "coverage"), tuple(lines), _observation(p["spirit_id"])))
    return LoadoutBudget(stamp, tuple(pools))


def read_loadout_file(path: Path):
    return parse_manual_loadout(read_json_document(path))


def loadout_demo():
    known = Observation.observed
    missing = Observation.missing
    snapshot = synthetic_demo()
    pools = (
        LoadoutPool(Pool.NINJUTSU, known(10000), Coverage.COMPLETE,
                    (Allocation("example-ninja", known(2500), known(4)),)),
        LoadoutPool(Pool.ONMYO, known(8000), Coverage.COMPLETE,
                    (Allocation("example-talisman", known(3500), known(3)),)),
        LoadoutPool(Pool.PRIMARY, known(15000), Coverage.COMPLETE,
                    (Allocation("example-core-a", known(7000), known(1)),
                     Allocation("example-core-b", missing(), known(1))), known("example-spirit")),
        LoadoutPool(Pool.SECONDARY, missing(), Coverage.UNAVAILABLE, (), known(None)),
    )
    return LoadoutBudget(snapshot.before, pools).evaluate(snapshot)

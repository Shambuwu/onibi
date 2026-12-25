"""Versioned, immutable input contract. No native game layout is assumed."""
from __future__ import annotations

from dataclasses import dataclass, fields
from enum import StrEnum
from typing import Generic, TypeVar
import re

SCHEMA_VERSION = 1
MAX_ITEMS = 10000  # Defensive parser budget, not an asserted game limit.
T = TypeVar("T")


class InventoryError(ValueError):
    pass


class Source(StrEnum):
    SYNTHETIC = "synthetic"
    MANUAL = "manual"
    # A verified live source may be added only with a real, versioned adapter.


class Coverage(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


class ObservationState(StrEnum):
    OBSERVED = "observed"
    MISSING = "missing"
    INCONSISTENT = "inconsistent"


@dataclass(frozen=True)
class Observation(Generic[T]):
    state: ObservationState
    value: T | None = None

    def __post_init__(self):
        if not isinstance(self.state, ObservationState):
            raise InventoryError("Invalid observation state")
        if self.state != ObservationState.OBSERVED and self.value is not None:
            raise InventoryError("Unobserved value cannot contain a guess")

    @classmethod
    def observed(cls, value: T | None) -> Observation[T]:
        return cls(ObservationState.OBSERVED, value)

    @classmethod
    def missing(cls) -> Observation[T]:
        return cls(ObservationState.MISSING)

    @property
    def known(self) -> bool:
        return self.state == ObservationState.OBSERVED

    def to_dict(self):
        value = self.value
        if isinstance(value, tuple):
            value = list(value)
        elif isinstance(value, StrEnum):
            value = value.value
        return {"state": self.state.value, "value": value}


class Attribute(StrEnum):
    CONSTITUTION = "constitution"
    HEART = "heart"
    COURAGE = "courage"
    STAMINA = "stamina"
    STRENGTH = "strength"
    SKILL = "skill"
    DEXTERITY = "dexterity"
    MAGIC = "magic"


@dataclass(frozen=True)
class StatRequirement:
    attribute: Attribute
    minimum: int

    def __post_init__(self):
        if not isinstance(self.attribute, Attribute):
            raise InventoryError("Invalid requirement attribute")
        _nonnegative(self.minimum)

    def to_dict(self):
        return {"attribute": self.attribute.value, "minimum": self.minimum}


class Kind(StrEnum):
    MELEE = "melee"
    RANGED = "ranged"
    HEAD = "head"
    TORSO = "torso"
    ARMS = "arms"
    LEGS = "legs"
    FEET = "feet"
    ACCESSORY = "accessory"


class Slot(StrEnum):
    MELEE_1 = "melee_1"
    MELEE_2 = "melee_2"
    RANGED_1 = "ranged_1"
    RANGED_2 = "ranged_2"
    HEAD = "head"
    TORSO = "torso"
    ARMS = "arms"
    LEGS = "legs"
    FEET = "feet"
    ACCESSORY_1 = "accessory_1"
    ACCESSORY_2 = "accessory_2"

    @property
    def kind(self) -> Kind:
        return Kind(self.value.split("_")[0])


def _id(value):
    # Local opaque identifiers, never pointers, account identities or paths.
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
        raise InventoryError("Invalid local identifier")


def _text(value, nullable=False):
    if nullable and value is None:
        return
    if not isinstance(value, str) or not 1 <= len(value) <= 500:
        raise InventoryError("Invalid observed text")


def _nonnegative(value):
    if type(value) is not int or value < 0:
        raise InventoryError("Invalid nonnegative integer observation")


def _effects(value):
    if not isinstance(value, tuple) or len(value) > 128:
        raise InventoryError("Invalid effect observations")
    for effect in value:
        _text(effect)


def _check_obs(obs, validate):
    if not isinstance(obs, Observation):
        raise InventoryError("Expected explicit observation")
    if obs.known:
        validate(obs.value)


@dataclass(frozen=True)
class Item:
    # Instance ID is stable only in its declared capture session/character.
    instance_id: str
    kind: Observation[Kind]
    name: Observation[str]
    rarity: Observation[str]
    level: Observation[int]
    plus_value: Observation[int]
    familiarity: Observation[int]
    intrinsic_set_id: Observation[str]
    assigned_grace_id: Observation[str]
    weight_milli: Observation[int]
    effects: Observation[tuple[str, ...]]
    locked: Observation[bool] = Observation.missing()
    effect_requirements: Observation[tuple[StatRequirement, ...]] = Observation.missing()

    def __post_init__(self):
        _id(self.instance_id)
        def kind_check(k):
            if not isinstance(k, Kind):
                raise InventoryError("Invalid observed item kind")
        _check_obs(self.kind, kind_check)
        for obs in (self.name, self.rarity):
            _check_obs(obs, _text)
        for obs in (self.level, self.plus_value, self.familiarity, self.weight_milli):
            _check_obs(obs, _nonnegative)
        # Observed null means specifically no set/grace, not unread.
        for obs in (self.intrinsic_set_id, self.assigned_grace_id):
            _check_obs(obs, lambda x: _id(x) if x is not None else None)
        _check_obs(self.effects, _effects)
        def boolean_check(value):
            if type(value) is not bool:
                raise InventoryError("Invalid observed lock status")
        _check_obs(self.locked, boolean_check)
        def requirement_check(value):
            if not isinstance(value, tuple) or len(value) > len(Attribute):
                raise InventoryError("Invalid item effect requirement list")
            seen = set()
            for req in value:
                if not isinstance(req, StatRequirement) or req.attribute in seen:
                    raise InventoryError("Invalid or duplicate effect requirement")
                seen.add(req.attribute)
        _check_obs(self.effect_requirements, requirement_check)

    def to_dict(self):
        result = {"instance_id": self.instance_id, **{
            f.name: getattr(self, f.name).to_dict()
            for f in fields(self) if f.name not in ("instance_id", "effect_requirements")
        }}
        result["effect_requirements"] = {
            "state": self.effect_requirements.state.value,
            "value": [req.to_dict() for req in self.effect_requirements.value]
                     if self.effect_requirements.known else None,
        }
        return result


@dataclass(frozen=True)
class CaptureStamp:
    source: Source
    session: str
    character: str
    revision: int
    # Optional disk fingerprint, not proof of a runtime layout.
    build_sha256: str | None = None

    def __post_init__(self):
        if not isinstance(self.source, Source):
            raise InventoryError("Unsupported provenance; live adapter not implemented")
        _id(self.session)
        _id(self.character)
        _nonnegative(self.revision)
        if self.build_sha256 is not None and (not isinstance(self.build_sha256, str)
                or not re.fullmatch(r"[a-f0-9]{64}", self.build_sha256)):
            raise InventoryError("Invalid build fingerprint")

    @property
    def identity(self):
        return self.source, self.session, self.character, self.build_sha256


@dataclass(frozen=True)
class Snapshot:
    before: CaptureStamp
    after: CaptureStamp
    coverage: Coverage
    items: tuple[Item, ...]
    equipped: tuple[tuple[Slot, Observation[str]], ...]

    def __post_init__(self):
        if not isinstance(self.before, CaptureStamp) or not isinstance(self.after, CaptureStamp) or self.before != self.after:
            raise InventoryError("Capture identity or revision changed")
        if not isinstance(self.coverage, Coverage):
            raise InventoryError("Invalid coverage")
        if not isinstance(self.items, tuple) or len(self.items) > MAX_ITEMS:
            raise InventoryError("Invalid item collection")
        if not isinstance(self.equipped, tuple):
            raise InventoryError("Equipment must be immutable")
        by_id = {}
        for item in self.items:
            if not isinstance(item, Item) or item.instance_id in by_id:
                raise InventoryError("Invalid or duplicate item instance")
            by_id[item.instance_id] = item
        seen_slots = set()
        assigned = set()
        for pair in self.equipped:
            if not isinstance(pair, tuple) or len(pair) != 2:
                raise InventoryError("Invalid equipment entry")
            slot, obs = pair
            if not isinstance(slot, Slot) or slot in seen_slots:
                raise InventoryError("Invalid or duplicate equipment slot")
            seen_slots.add(slot)
            _check_obs(obs, lambda x: _id(x) if x is not None else None)
            if obs.known and obs.value is not None:
                if obs.value not in by_id or obs.value in assigned:
                    raise InventoryError("Equipment references missing or reused instance")
                item = by_id[obs.value]
                if not item.kind.known or item.kind.value != slot.kind:
                    raise InventoryError("Unknown or incompatible equipped item kind")
                assigned.add(obs.value)
        if seen_slots != set(Slot):
            raise InventoryError("Each slot must be declared, including unknown slots")
        if self.coverage == Coverage.COMPLETE and not all(o.known for _, o in self.equipped):
            raise InventoryError("Complete capture cannot have unknown slots")
        if self.coverage == Coverage.UNAVAILABLE and (self.items or any(o.known for _, o in self.equipped)):
            raise InventoryError("Unavailable capture cannot contain current observations")

    @property
    def ready_for_comparison(self) -> bool:
        # Structural eligibility only: a future rule engine must validate each field.
        return self.coverage == Coverage.COMPLETE

    def to_dict(self):
        stamp = self.before
        return {
            "schema_version": SCHEMA_VERSION,
            "source": stamp.source.value,
            "session": stamp.session,
            "character": stamp.character,
            "revision": stamp.revision,
            "build_sha256": stamp.build_sha256,
            "coverage": self.coverage.value,
            "ready_for_comparison": self.ready_for_comparison,
            "items": [i.to_dict() for i in self.items],
            "equipped": {slot.value: obs.to_dict() for slot, obs in self.equipped},
        }


class SnapshotGate:
    """No new advice from torn, partial, stale or unavailable observations.

    The caller may retain a prior snapshot for explicitly stale display, but
    this gate never hands such a snapshot to the recommendation engine.
    One serialized writer owns the gate. Explicit reset is required after a
    confirmed process/character/source change, not from stale read results.
    """
    def __init__(self):
        self.current: Snapshot | None = None
        self._stamp: CaptureStamp | None = None

    def reset(self):
        self.current = None
        self._stamp = None

    def accept(self, before, after, coverage, items, equipped) -> Snapshot:
        prior = self._stamp
        self.current = None  # Invalidate first, including exceptions.
        if not isinstance(before, CaptureStamp):
            raise InventoryError("Unknown capture identity")
        if prior:
            if before.identity != prior.identity:
                raise InventoryError("Capture identity changed; reset only after confirming current identity")
            if before.revision <= prior.revision:
                raise InventoryError("Stale or repeated capture revision")
        self._stamp = before
        # A failed newer revision cannot be replayed as current.
        candidate = Snapshot(before, after, coverage, items, equipped)
        self.current = candidate
        return candidate

    @property
    def comparison_input(self) -> Snapshot | None:
        if self.current and self.current.ready_for_comparison:
            return self.current
        return None


def synthetic_demo() -> Snapshot:
    known = Observation.observed
    missing = Observation.missing
    stamp = CaptureStamp(Source.SYNTHETIC, "fixture-session", "fixture-character", 1)
    item = Item("fixture-sword-a", known(Kind.MELEE), known("Example weapon"),
                missing(), known(12), missing(), missing(), known(None),
                missing(), missing(), known(("Example effect (not a game value)",)))
    equipped = tuple((slot, known(item.instance_id if slot == Slot.MELEE_1 else None))
                     for slot in Slot)
    return Snapshot(stamp, stamp, Coverage.COMPLETE, (item,), equipped)

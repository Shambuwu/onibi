"""Explicit character observations and declared item-effect prerequisites."""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from inventory import (Attribute, CaptureStamp, InventoryError, Item, Observation,
                       Snapshot, Source, StatRequirement, _check_obs, _nonnegative,
                       synthetic_demo)
from manual_inventory import _object, _observation, parse_json_bytes, read_json_document

PROFILE_SCHEMA_VERSION = 1
ATTRIBUTE_EVIDENCE = {
    "rule": "declared-attribute-minimum",
    "evidence": "manual-observation-and-community-research",
    "source": "https://www.reddit.com/r/Nioh/comments/ljisrq/core_stat_scaling_and_caps_for_nioh_2/",
    "verified_game_build": None,
}


@dataclass(frozen=True)
class CharacterProfile:
    stamp: CaptureStamp
    attributes: tuple[tuple[Attribute, Observation[int]], ...]

    def __post_init__(self):
        if not isinstance(self.stamp, CaptureStamp):
            raise InventoryError("Missing or invalid profile identity")
        if not isinstance(self.attributes, tuple):
            raise InventoryError("Profile attributes must be immutable")
        seen = set()
        for pair in self.attributes:
            if not isinstance(pair, tuple) or len(pair) != 2:
                raise InventoryError("Invalid attribute entry")
            attr, obs = pair
            if not isinstance(attr, Attribute) or attr in seen:
                raise InventoryError("Invalid or duplicate character attribute")
            seen.add(attr)
            _check_obs(obs, _nonnegative)
        if seen != set(Attribute):
            raise InventoryError("All eight attributes must be declared, including unknowns")

    def to_dict(self):
        stamp = self.stamp
        return {
            "profile_schema_version": PROFILE_SCHEMA_VERSION,
            "source": stamp.source.value,
            "session": stamp.session,
            "character": stamp.character,
            "revision": stamp.revision,
            "build_sha256": stamp.build_sha256,
            "attributes": {a.value: o.to_dict() for a, o in self.attributes},
        }

    def assert_bound_to(self, snapshot: Snapshot):
        if not isinstance(snapshot, Snapshot) or self.stamp != snapshot.before or self.stamp != snapshot.after:
            raise InventoryError("Character profile identity or revision does not match inventory")


def profile_template(snapshot: Snapshot) -> CharacterProfile:
    if snapshot.before.source != Source.MANUAL:
        raise InventoryError("Manual profile template requires manual inventory")
    return CharacterProfile(snapshot.before, tuple((attr, Observation.missing()) for attr in Attribute))


def parse_manual_profile(value) -> CharacterProfile:
    d = _object(value, ("profile_schema_version", "source", "session", "character",
                       "revision", "build_sha256", "attributes"))
    if type(d["profile_schema_version"]) is not int or d["profile_schema_version"] != PROFILE_SCHEMA_VERSION:
        raise InventoryError("Unsupported profile schema version")
    if d["source"] != Source.MANUAL.value:
        raise InventoryError("Profile import accepts only explicitly manual observations")
    stamp = CaptureStamp(Source.MANUAL, d["session"], d["character"], d["revision"], d["build_sha256"])
    attributes = _object(d["attributes"], (a.value for a in Attribute))
    return CharacterProfile(stamp, tuple((a, _observation(attributes[a.value])) for a in Attribute))


def parse_manual_profile_bytes(data: bytes) -> CharacterProfile:
    return parse_manual_profile(parse_json_bytes(data))


def read_profile_file(path: Path) -> CharacterProfile:
    return parse_manual_profile(read_json_document(path))


class RequirementState(StrEnum):
    MET = "met"
    BELOW = "below-minimum"
    UNKNOWN = "unknown"


def item_effect_check(snapshot: Snapshot, item: Item, profile: CharacterProfile) -> dict:
    """Compare declared minima; never claim an item cannot be equipped.

    Even a met result does not prove that effects are active: the input is
    explicitly manual/synthetic and other activation rules are unsupported.
    """
    if not isinstance(item, Item) or not isinstance(profile, CharacterProfile):
        raise InventoryError("Expected normalized item and profile")
    profile.assert_bound_to(snapshot)
    if not snapshot.ready_for_comparison or item not in snapshot.items:
        raise InventoryError("Expected owned item in a complete snapshot")
    return declared_effect_check(item, profile)


def declared_effect_check(item: Item, profile: CharacterProfile) -> dict:
    """Compare declared minima; caller must verify capture binding and projection identity."""
    if not isinstance(item,Item) or not isinstance(profile,CharacterProfile):
        raise InventoryError("Expected normalized item and profile")
    req = item.effect_requirements
    results = []
    state = RequirementState.UNKNOWN
    if req.known:
        attrs = dict(profile.attributes)
        for requirement in req.value:
            value = attrs[requirement.attribute]
            status = (RequirementState.UNKNOWN if not value.known else
                      RequirementState.MET if value.value >= requirement.minimum else RequirementState.BELOW)
            results.append({
                "attribute": requirement.attribute.value,
                "minimum": requirement.minimum,
                "observed": value.to_dict(),
                "status": status.value,
                "points_short": max(0, requirement.minimum - value.value) if value.known else None,
            })
        flags = {r["status"] for r in results}
        state = (RequirementState.BELOW if RequirementState.BELOW.value in flags else
                 RequirementState.UNKNOWN if RequirementState.UNKNOWN.value in flags else RequirementState.MET)
    return {
        "instance_id": item.instance_id,
        "requirements_state": req.state.value,
        "status": state.value,
        "requirements": results,
        "effects_active": None,
        "can_equip": None,
        "note": "Compares declared minima only. Below-minimum may deactivate effects; it does not prove equip prohibition.",
        "evidence": ATTRIBUTE_EVIDENCE.copy(),
    }


def synthetic_profile_demo() -> tuple[Snapshot, CharacterProfile]:
    base = synthetic_demo()
    item = replace(base.items[0], effect_requirements=Observation.observed((
        StatRequirement(Attribute.CONSTITUTION, 10), StatRequirement(Attribute.SKILL, 12))))
    snapshot = replace(base, items=(item,))
    values = {Attribute.CONSTITUTION: Observation.observed(10),
              Attribute.SKILL: Observation.observed(8)}
    profile = CharacterProfile(snapshot.before,
        tuple((a, values.get(a, Observation.missing())) for a in Attribute))
    return snapshot, profile

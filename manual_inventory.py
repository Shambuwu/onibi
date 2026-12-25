"""Bounded local manual input. Never promotes a file to verified live data."""
from __future__ import annotations

from dataclasses import fields
import json
import os
from pathlib import Path
import stat

from inventory import (Attribute, CaptureStamp, Coverage, InventoryError, Item, Kind,
                       MAX_ITEMS, Observation, ObservationState, SCHEMA_VERSION,
                       Slot, Snapshot, Source, StatRequirement)

MAX_INPUT_BYTES = 8 * 1024 * 1024  # Parser budget, not a game inventory limit.


def _object(value, required, optional=()):
    if type(value) is not dict:
        raise InventoryError("Expected JSON object")
    keys = set(value)
    required = set(required)
    if not required <= keys or not keys <= required.union(optional):
        raise InventoryError("Unexpected or missing schema fields")
    return value


def _enum(enum, value, label):
    if type(value) is not str:
        raise InventoryError("Invalid " + label)
    try:
        return enum(value)
    except ValueError:
        raise InventoryError("Invalid " + label) from None


def _observation(value, convert=lambda x: x):
    d = _object(value, ("state", "value"))
    state = _enum(ObservationState, d["state"], "observation state")
    if state == ObservationState.OBSERVED:
        return Observation(state, convert(d["value"]))
    # The model rejects a guessed value for missing/inconsistent status.
    return Observation(state, d["value"])


def _effect_list(value):
    if type(value) is not list:
        raise InventoryError("Expected a JSON array of effect strings")
    return tuple(value)


def _requirements(value):
    if type(value) is not list or len(value) > len(Attribute):
        raise InventoryError("Invalid effect requirement array")
    result = []
    for req in value:
        req = _object(req, ("attribute", "minimum"))
        result.append(StatRequirement(_enum(Attribute, req["attribute"], "requirement attribute"),
                                      req["minimum"]))
    return tuple(result)


def _item(value):
    field_names = {f.name for f in fields(Item)}
    optional = {"locked", "effect_requirements"}
    d = _object(value, field_names - optional, optional)
    converters = {"kind": lambda x: _enum(Kind, x, "item kind"), "effects": _effect_list,
                  "effect_requirements": _requirements}
    observations = {
        name: _observation(d[name], converters.get(name, lambda x: x))
              if name in d else Observation.missing()
        for name in field_names - {"instance_id"}
    }
    # Older v1 records normalize newly introduced observations to missing.
    return Item(instance_id=d["instance_id"], **observations)


def parse_manual_object(value) -> Snapshot:
    d = _object(value, ("schema_version", "source", "session", "character",
        "revision", "build_sha256", "coverage", "items", "equipped"),
        ("ready_for_comparison",))
    if type(d["schema_version"]) is not int or d["schema_version"] != SCHEMA_VERSION:
        raise InventoryError("Unsupported inventory schema version")
    if d["source"] != Source.MANUAL.value:
        raise InventoryError("Import accepts only explicitly manual observations")
    stamp = CaptureStamp(Source.MANUAL, d["session"], d["character"],
                         d["revision"], d["build_sha256"])
    coverage = _enum(Coverage, d["coverage"], "coverage")
    if type(d["items"]) is not list or len(d["items"]) > MAX_ITEMS:
        raise InventoryError("Invalid item list")
    slots = _object(d["equipped"], (slot.value for slot in Slot))
    items = tuple(_item(i) for i in d["items"])
    equipped = tuple((slot, _observation(slots[slot.value])) for slot in Slot)
    # A single immutable manual document, not independently observed game stamps.
    snap = Snapshot(stamp, stamp, coverage, items, equipped)
    if "ready_for_comparison" in d and (
        type(d["ready_for_comparison"]) is not bool or
        d["ready_for_comparison"] != snap.ready_for_comparison
    ):
        raise InventoryError("Declared comparison readiness contradicts coverage")
    return snap


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InventoryError("Duplicate JSON key")
        result[key] = value
    return result


def _constant(_):
    raise InventoryError("Non-finite JSON numbers are not supported")


def parse_json_bytes(data: bytes):
    if type(data) is not bytes or len(data) > MAX_INPUT_BYTES:
        raise InventoryError("Manual input exceeds byte budget or is not bytes")
    try:
        value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs,
                           parse_constant=_constant)
    except InventoryError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise InventoryError("Invalid or overly nested UTF-8 JSON") from None
    return value


def parse_manual_bytes(data: bytes) -> Snapshot:
    return parse_manual_object(parse_json_bytes(data))


def read_json_file_bytes(path: Path):
    # Called only by explicit CLI command. Do not enumerate, write or transmit.
    if not isinstance(path, Path):
        raise InventoryError("Explicit local input file required")
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise InventoryError("Manual input must be a regular file")
        with path.open("rb") as file:
            before = os.fstat(file.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise InventoryError("Manual input must be a regular file")
            if before.st_size > MAX_INPUT_BYTES:
                raise InventoryError("Manual input exceeds byte budget")
            data = file.read(MAX_INPUT_BYTES + 1)
            after = os.fstat(file.fileno())
            identity = lambda info: (info.st_ino, info.st_dev, info.st_size, info.st_mtime_ns)
            if identity(before) != identity(after) or identity(after) != identity(path.stat()):
                raise InventoryError("Manual input changed during read; retry")
    except OSError:
        # Never include the user's filepath in diagnostics.
        raise InventoryError("Cannot read manual input file") from None
    if len(data)>MAX_INPUT_BYTES:
        raise InventoryError("Manual input exceeds byte budget")
    return data


def read_json_document(path: Path):
    return parse_json_bytes(read_json_file_bytes(path))


def read_manual_file(path: Path) -> Snapshot:
    return parse_manual_object(read_json_document(path))


def manual_template() -> Snapshot:
    stamp = CaptureStamp(Source.MANUAL, "manual-session", "manual-character", 0)
    return Snapshot(stamp, stamp, Coverage.PARTIAL, (),
                    tuple((slot, Observation.missing()) for slot in Slot))

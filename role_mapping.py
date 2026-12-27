"""Offline label declarations for two ambiguous equipment roles.

Call template with the independently established report and capture context.
Fill both rows manually. Pass that same external context to audit, never
derive it from the document being audited. Use SHA-256 of the exact bytes
of each source document and check their common build and language first. No inventory or viewer mutation.
"""
import re

from equipment_observe import ROLES
from inventory import InventoryError, SCHEMA_VERSION, Slot
from manual_inventory import _object, parse_json_bytes

SOURCES = ('waist', 'legs')
TARGETS = ('legs', 'feet')
# The preview uses the producer version as its report schema identifier.
PREVIEW_SCHEMAS = frozenset(('0.1.57', '0.1.58', '0.1.59','0.1.60','0.1.61','0.1.62','0.1.63','0.1.64','0.1.65','0.1.66','0.1.67','0.1.68','0.1.69','0.1.70','0.1.71','0.1.72','0.1.73','0.1.74','0.1.75','0.1.76','0.1.77','0.1.78','0.1.79','0.1.80','0.1.81', '0.1.82', '0.1.83', '0.1.84', '0.1.85','0.1.86'))
MAPPING_SCHEMA = 1


def template(*, preview_version, build_sha256, language, report_sequence, capture_revision,
             report_sha256, capture_sha256):
    """One exact preview schema and inventory schema. Both targets start unknown."""
    if type(preview_version) is not str or preview_version not in PREVIEW_SCHEMAS or SCHEMA_VERSION != 1:
        raise InventoryError('Unsupported role schema pair')
    for digest in (build_sha256, report_sha256, capture_sha256):
        if type(digest) is not str or not re.fullmatch('[0-9a-f]{64}', digest):
            raise InventoryError('Exact build and document fingerprints required')
    if type(language) is not str or not re.fullmatch('[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-[A-Z]{2})?', language):
        raise InventoryError('Explicit language tag required')
    if type(report_sequence) is not int or not 1 <= report_sequence <= 3:
        raise InventoryError('Invalid preview sequence')
    if type(capture_revision) is not int or capture_revision < 0:
        raise InventoryError('Invalid inventory revision')
    return {
        'mapping_schema_version': MAPPING_SCHEMA,
        'preview_version': preview_version,
        'inventory_schema_version': SCHEMA_VERSION,
        'preview_roles': list(ROLES),
        'inventory_slots': [slot.value for slot in Slot],
        'build_sha256': build_sha256,
        'report_sha256': report_sha256,
        'capture_sha256': capture_sha256,
        'language': language,
        'report_sequence': report_sequence,
        'capture_revision': capture_revision,
        'confirmations': {role: {'target': None, 'visible_category': None, 'confirmed': False}
                          for role in SOURCES},
    }


def audit(document, **context):
    """Return only a complete pair. Invalid or incomplete input raises InventoryError."""
    expected = template(**context)
    _object(document, expected)
    for key, value in expected.items():
        if key == 'confirmations':
            continue
        actual = document[key]
        if type(actual) is not type(value) or actual != value:
            raise InventoryError('Role mapping context mismatch for ' + key)
    rows = _object(document['confirmations'], SOURCES)
    labels = {}
    categories = set()
    for source in SOURCES:
        row = _object(rows[source], expected['confirmations'][source])
        target = row['target']
        if row['confirmed'] is not True or type(target) is not str or target not in TARGETS:
            raise InventoryError('Explicit target confirmation required for ' + source)
        category = row['visible_category']
        if (type(category) is not str or not 1 <= len(category) <= 80
                or not category.strip() or not category.isprintable()):
            raise InventoryError('Independent visible category required for ' + source)
        normalized = ' '.join(category.casefold().split())
        if normalized in categories or target in labels.values():
            raise InventoryError('Distinct visible categories and destinations required')
        categories.add(normalized)
        labels[source] = target
    return {'status': 'user-declared-role-labels', 'labels': labels,
            'binding': {k: v for k, v in expected.items() if k != 'confirmations'},
            'inventory_modified': False, 'live_verified': False,
            'scope': 'Label declarations only. No item identity, ownership or equipped slot inference.'}


def context_from_files(session_dir, capture_path, *, preview_language, capture_language):
    """Bind explicit label declarations to a closed, validated historical report.

    Language agreement is independently declared, not inferred from game data.
    No game access, refresh requests, item identity or slot mapping.
    """
    import hashlib
    from pathlib import Path
    from equipment_view import EquipmentView
    from manual_inventory import read_json_file_bytes, parse_manual_bytes

    if preview_language != capture_language:
        raise InventoryError("Declared preview and capture languages differ")
    try:
        view = EquipmentView(Path(session_dir))
        result = view.read()
    except (OSError, ValueError, RuntimeError, TypeError):
        raise InventoryError("Historical preview session invalid") from None
    sequence = result.get("sequence")
    if (not view.closed or type(sequence) is not int or sequence not in view.report_raw_digests
            or result["status"] not in ("candidate-fields-observed", "candidate-fields-observed-partial-scan",
                                         "candidate-fields-observed-pinned-refresh")
            or any(row["code"] is None or row["level"] is None for row in result["rows"]
                   if row["role"] in ("Waist", "Legs"))
            or len(result.get("rows", [])) != len(ROLES)):
        raise InventoryError("Closed validated preview with both declared candidate roles required")
    raw = read_json_file_bytes(Path(capture_path))
    snapshot = parse_manual_bytes(raw)
    if view.build is None or snapshot.before.build_sha256 != view.build.get("executable_sha256"):
        raise InventoryError("Explicit capture and preview build fingerprints differ")
    context = dict(preview_version=view.manifest["version"], build_sha256=snapshot.before.build_sha256,
                   language=preview_language, report_sequence=sequence, capture_revision=snapshot.before.revision,
                   report_sha256=view.report_raw_digests[sequence],
                   capture_sha256=hashlib.sha256(raw).hexdigest())
    # Validate context vocabulary and schema pair before returning.
    template(**context)
    return context


def audit_bytes(data, **context):
    """Bounded JSON entry point with duplicate key rejection."""
    if type(data) is not bytes or len(data) > 8192:
        raise InventoryError('Invalid role mapping input size')
    return audit(parse_json_bytes(data), **context)

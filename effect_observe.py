"""Known-model, known-effect evidence only; not a native effect decoder.

The seven 32-bit effect-ID words are a historical serialized-format
hypothesis, credited in README. We never read magnitude words or export
unknown values, raw bytes or absolute locations.
"""
from collections import defaultdict
import re
from anchor_observe import AnchorError

EFFECTS_AT=48
EFFECT_SLOTS=7
EFFECT_SPACING=12
MAX_ROLES=4
MAX_CODES=64
ROLE_PROBE_BYTES=2*(16+4*EFFECT_SLOTS+16)


def parse_effect_anchors(raw,models):
    if raw is None:return None
    if not isinstance(raw,(list,tuple)) or not 4<=len(raw)<=MAX_ROLES*EFFECT_SLOTS:
        raise AnchorError("Declare at least two known effects on each of two known roles")
    groups=defaultdict(list);used=defaultdict(set);labels=defaultdict(set);total=0
    for value in raw:
        if not isinstance(value,str) or len(value.split("|"))!=3:raise AnchorError("Declare role|visible-label|code[,code]")
        role,label,code_list=value.split("|")
        if role not in models or not 1<=len(label)<=80 or not label.strip() or not all(c.isprintable() for c in label) or label in labels[role]:
            raise AnchorError("Invalid or repeated effect role/label")
        codes=code_list.split(",")
        if not 1<=len(codes)<=8 or any(not re.fullmatch(r"[a-fA-F0-9]{4}",c) for c in codes):raise AnchorError("Invalid bounded exact effect code list")
        parsed=tuple(bytes.fromhex(c) for c in codes)
        if len(set(parsed))!=len(parsed) or any(c in used[role] or c[::-1] in used[role] for c in parsed):raise AnchorError("Overlapping effect code alternatives")
        # A reversed collision inside one group is also ambiguous.
        if any(c!=c[::-1] and c[::-1] in parsed for c in parsed):raise AnchorError("Ambiguous effect code orientation")
        used[role].update(parsed);labels[role].add(label);groups[role].append((label,parsed));total+=len(parsed)
    if not 2<=len(groups)<=MAX_ROLES or any(not 2<=len(g)<=EFFECT_SLOTS for g in groups.values()) or total>MAX_CODES:
        raise AnchorError("Effect anchor budget or role controls not met")
    return dict(groups)


def match_state(orientations):
    """Describe support for hypotheses, never infer absence or choose an orientation."""
    count = sum(row["all_declared_groups_once"] for row in orientations)
    return ("inconclusive", "one-orientation", "ambiguous")[count]


def withheld(groups,reason):
    return {"status":"withheld","reason":reason,"read_bytes":0,"orientations":[],"live_effect_layout_verified":False,
            "probe_state":"not-run","match_state":"withheld",
            "scope":"Selected roles only. No absence, magnitude, activation or ownership claims."}


def probe(backend,handle,region,positions,expected,groups):
    """Double read exact pinned item headers and small fixed ID words only."""
    result=withheld(groups,"mapping-or-fields-changed")
    result["probe_state"]="interrupted"
    def read_at(address,size):
        if address<region.base or address+size>region.base+region.size:raise AnchorError("Effect word outside pinned region")
        data=backend.read_exact(handle,address,size)
        if not isinstance(data,bytes) or len(data)!=size:raise AnchorError("Partial effect word read")
        result["read_bytes"]+=size
        return data
    def capture():
        if backend.region_at(handle,region.base)!=region:raise AnchorError("Pinned region changed")
        rows={}
        for role in groups:
            a=positions[role];code,level,raw=expected[role]
            header=read_at(a,16)
            if header[:2]!=code or int.from_bytes(header[6:8],"little")!=level or (raw is not None and int.from_bytes(header[12:16],"little")!=raw):
                raise AnchorError("Pinned header changed")
            # Retain the full header privately for the comparison between rounds.
            words=tuple(read_at(a+EFFECTS_AT+i*EFFECT_SPACING,4) for i in range(EFFECT_SLOTS))
            rows[role]=(header,words)
            if read_at(a,16)!=header:raise AnchorError("Pinned header changed during effect probe")
        if backend.region_at(handle,region.base)!=region:raise AnchorError("Pinned region changed")
        return rows
    try:
        # Only the historical fixed words within each candidate record are read.
        first=capture();second=capture()
        if first!=second:raise AnchorError("Effect candidate changed during double recheck")
    except (RuntimeError,OSError):return result
    orientations=[]
    for orientation in ("catalogue-word","reversed-word"):
        role_rows=[]
        for role,anchors in groups.items():
            matches=[]
            for label,codes in anchors:
                candidates={int.from_bytes(c if orientation=="catalogue-word" else c[::-1],"big").to_bytes(4,"little"):c.hex().upper() for c in codes}
                found=[{"candidate_slot_index":i,"declared_code":candidates[value]} for i,value in enumerate(second[role][1]) if value in candidates]
                matches.append({"declared_effect_label":label,"matching_declared_codes":found})
            role_rows.append({"declared_role":role,"groups":matches,"all_declared_groups_once":all(len(m["matching_declared_codes"])==1 for m in matches)})
        orientations.append({"orientation_hypothesis":orientation,"roles":role_rows,
                             "all_declared_groups_once":all(r["all_declared_groups_once"] for r in role_rows)})
    support=match_state(orientations)
    status="inconclusive" if support=="inconclusive" else "known-effect-id-candidates-observed"
    result.update(status=status,orientations=orientations,probe_state="completed",match_state=support)
    result.pop("reason",None)
    return result


def local_positive(backend,handle,region,positions,expected,groups):
    """One known local cohort, not a complete-map comparison.

    Only an orientation corroborating every declared group exactly once
    may be exposed. A failed/absent match is never negative evidence.
    """
    result=probe(backend,handle,region,positions,expected,groups)
    result["scope"]="Positive local known-effect-ID evidence only; no global uniqueness, layout, magnitude, ownership or absence claims."
    result["global_uniqueness_verified"]=False
    if result["status"]=="withheld":return result
    positive=[row for row in result["orientations"] if row["all_declared_groups_once"]]
    result["orientations"]=positive
    if positive:result["status"]="known-local-effect-id-candidates-observed"
    else:
        result["status"]="withheld"
        result["reason"]="no-fully-corroborated-local-orientation"
    return result

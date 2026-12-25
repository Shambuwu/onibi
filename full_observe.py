"""One explicitly requested broad offline observation, streamed locally.

Only exact user-supplied anchors and aggregate coverage/hypotheses are reported.
No process dumps, arbitrary strings, pointers or absolute addresses are exported.
"""
from collections import Counter
from bisect import bisect_right
from pathlib import Path
import re
import struct
import time

from anchor_observe import AnchorError, Region, CHUNK, MAX_REGION_QUERIES
from record_observe import Evidence

MAX_BYTES = 32 * 1024**3
MAX_SECONDS = 180
RADIUS = 96
PROFILE_LIMIT = 256
TYPES = {0x20000: 'private', 0x40000: 'mapped', 0x1000000: 'image-data'}


def eligible(r):
    # Committed non-executable ordinary readable data, never guard/noaccess.
    return r.state == 0x1000 and r.kind in TYPES and r.protect in (0x02, 0x04, 0x08)


def checked_map(backend, handle):
    last = 0
    out = []
    for i, r in enumerate(backend.regions(handle)):
        if i >= MAX_REGION_QUERIES or not isinstance(r, Region) or r.base < last or r.size <= 0 or r.base + r.size > 2**64:
            raise AnchorError('Invalid or excessively large region map')
        last = r.base + r.size
        out.append(r)
    return tuple(out)


class WindowEvidence:
    def __init__(self, sample):
        self.names = {e: sample.name.encode(e) for e in ('utf-8', 'utf-16-le')}
        self.packed = {w: tuple(struct.pack('<H' if w == 2 else '<I', v) for v in sample.values) for w in (2, 4)}
        self.counts = Counter()
        self.profiles = {2: Counter(), 4: Counter()}
        self.profile_limit_skips = 0

    def collect(self, base, data, first, last):
        def starts(needle, lo, hi):
            at = data.find(needle, max(0, lo-base))
            while at >= 0 and base+at < hi:
                yield at
                at = data.find(needle, at+1)
        for enc, needle in self.names.items():
            self.counts['name_'+enc] += sum(1 for _ in starts(needle, first, last))
        for w, values in self.packed.items():
            # base attack is a relatively distinctive observed numeric anchor.
            for at in starts(values[3], first, last):
                if (base+at) % w:
                    continue
                lo, hi = max(0, at-RADIUS), min(len(data), at+RADIUS+w)
                hits = []
                for i in (0, 1, 2, 4, 5):
                    p = data.find(values[i], lo, hi)
                    offsets = []
                    while p >= 0:
                        if (base+p) % w == 0:
                            offsets.append(p-at)
                            if len(offsets) == 2:
                                break
                        p = data.find(values[i], p+1, hi)
                    hits.append(offsets)
                key = f'u{w*8}'
                if hits[0] and hits[1]:
                    self.counts[key+'_three_value_windows'] += 1
                if all(hits):
                    self.counts[key+'_six_value_windows'] += 1
                    if all(len(x) == 1 for x in hits):
                        sig = tuple(x[0] for x in hits)
                        p = self.profiles[w]
                        if sig in p or len(p) < PROFILE_LIMIT:
                            p[sig] += 1
                        else:
                            self.profile_limit_skips += 1

    def report(self):
        keys = ['name_utf-8', 'name_utf-16-le'] + [f'u{w}_{which}_value_windows' for w in (16,32) for which in ('three','six')]
        return {'counts': {k: self.counts[k] for k in keys}, 'profile_limit_skips': self.profile_limit_skips}


def run_full(backend, handle, a, b, record_a, record_b, *, budget=MAX_BYTES, seconds=MAX_SECONDS, now=time.monotonic, progress=None):
    if type(budget) is not int or not 1 <= budget <= MAX_BYTES or not 0 < seconds <= MAX_SECONDS:
        raise AnchorError('Invalid full observation limits')
    if a.name == b.name or a.values[:2] != (record_a.level, record_a.familiarity) or b.values[:2] != (record_b.level, record_b.familiarity):
        raise AnchorError('Two distinct, matching visible and catalogue samples required')
    record = Evidence(record_a, record_b)
    windows = (WindowEvidence(a), WindowEvidence(b))
    overlap = max(RADIUS+4, *(len(n) for w in windows for n in w.names.values()))
    start = now()
    plan = checked_map(backend, handle)
    regions = tuple(r for r in plan if eligible(r))
    totals = Counter(); read = Counter(); complete = 0; changed = 0; stop = 'address-space-end'
    next_progress = start+5
    for r in regions:
        totals[TYPES[r.kind]] += r.size
    for r in regions:
        if now()-start >= seconds:
            stop = 'time-budget'; break
        if sum(read.values()) >= budget:
            stop = 'byte-budget'; break
        try:
            current = backend.region_at(handle, r.base)
        except (RuntimeError, OSError):
            stop = 'region-query-failed'; break
        if current != r:
            # Skip only the stale region; never attempt access or retry it.
            changed += 1
            continue
        off = 0; tail = b''; next_anchor = r.base
        while off < r.size:
            if now()-start >= seconds:
                stop = 'time-budget'; break
            remaining = budget - sum(read.values())
            if remaining <= 0:
                stop = 'byte-budget'; break
            n = min(CHUNK, r.size-off, remaining)
            try:
                data = backend.read_exact(handle, r.base+off, n)
            except (RuntimeError, OSError):
                stop = 'read-failed'; break
            if not isinstance(data, bytes) or len(data) != n:
                stop = 'partial-read'; break
            combined = tail+data
            origin = r.base+off-len(tail)
            end = r.base+off+n
            cutoff = max(next_anchor, end-overlap)
            record.page(origin, combined, first=next_anchor, last=cutoff)
            for w in windows:
                w.collect(origin, combined, next_anchor, cutoff)
            next_anchor = cutoff; tail = combined[-2*overlap:]
            read[TYPES[r.kind]] += n; off += n
            if progress is not None and now() >= next_progress:
                progress(sum(read.values()),sum(totals.values()))
                next_progress=now()+5
        if tail:
            origin = r.base+off-len(tail)
            record.page(origin, tail, first=next_anchor, last=r.base+off)
            for w in windows:
                w.collect(origin, tail, next_anchor, r.base+off)
        if off == r.size:
            complete += 1
        if stop != 'address-space-end':
            break
    if not regions:
        stop = 'no-eligible-regions'
    elif changed and stop == 'address-space-end':
        stop = 'region-map-changed'
    coverage_complete = bool(regions) and complete == len(regions) and sum(read.values()) == sum(totals.values()) and stop == 'address-space-end'
    # Re-enumeration detects changed eligible coverage, not an atomic snapshot.
    map_stable = None
    if coverage_complete:
        try:
            map_stable = regions == tuple(r for r in checked_map(backend, handle) if eligible(r))
        except (RuntimeError, OSError):
            map_stable = False
    check = None
    if coverage_complete and map_stable:
        try:
            bases = [r.base for r in regions]
            class PlannedBackend:
                def region_at(self,h,address):
                    i = bisect_right(bases,address)-1
                    if i < 0 or address >= regions[i].base+regions[i].size:
                        raise AnchorError('Candidate outside initial map')
                    expected = regions[i]
                    actual = backend.region_at(h,expected.base)
                    if actual != expected:
                        raise AnchorError('Candidate region changed')
                    return expected
                def read_exact(self,h,address,n):
                    return backend.read_exact(h,address,n)
            check = record.verify_exact(PlannedBackend(), handle, is_eligible=eligible)
        except (RuntimeError, OSError):
            check = None
    shared = []
    for width in (2,4):
        x,y = (w.profiles[width] for w in windows)
        for sig in set(x)&set(y):
            shared.append({'width_bits':width*8, 'relative_to_base_attack':dict(zip(('level','familiarity','attack','break','block'),sig)), 'A':x[sig], 'B':y[sig]})
    shared.sort(key=lambda p: (-min(p['A'],p['B']),p['width_bits'],tuple(p['relative_to_base_attack'].values())))
    return {'status':'full-observation', 'scan':{'eligible_bytes':sum(totals.values()), 'read_bytes':sum(read.values()),
        'by_kind':{k:{'eligible_bytes':totals[k],'read_bytes':read[k]} for k in TYPES.values()},
        'regions_mapped':len(plan),'eligible_regions':len(regions),'regions_completed':complete,'skipped_changed_regions':changed,
        'coverage_complete':coverage_complete,'eligible_map_stable':map_stable,'stop':stop,'duration_ms':round((now()-start)*1000)},
        'record_hypotheses':record.report(), 'record_recheck':check,
        'visible_anchors':[w.report() for w in windows], 'shared_six_value_profile_count':len(shared), 'shared_six_value_profiles':shared[:16],
        'inventory':'unverified', 'live_layout_verified':False,
        'scope':'One streaming pass over initial ordinary committed non-executable readable private, mapped and image-data regions; exact anchors only, no raw dump or atomic snapshot.'}


def observe_game_full(backend, a,b,ra,rb, expected_sha256, expected_size, *, select_game, fingerprint_file, progress=None):
    if not isinstance(expected_sha256,str) or not re.fullmatch(r'[a-f0-9]{64}',expected_sha256) or type(expected_size) is not int or expected_size <= 0:
        raise AnchorError('Exact expected disk fingerprint and size required')
    pid=select_game(backend.processes())
    with backend.open(pid,query_regions=True) as handle:
        path=backend.image_path(handle)
        actual=fingerprint_file(Path(path))
        if actual != {'executable_sha256':expected_sha256,'executable_size':expected_size} or backend.image_path(handle)!=path:
            raise AnchorError('Game build identity does not match; no game memory read')
        result=run_full(backend,handle,a,b,ra,rb,progress=progress)
        if backend.image_path(handle)!=path or fingerprint_file(Path(path))!=actual:
            raise AnchorError('Game build changed; observation rejected')
        return {'game':'nioh2.exe','build':actual,**result}

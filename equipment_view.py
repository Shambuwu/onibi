"""Local read-only display of an explicitly selected equipment measurement.

No game handle, catalogue download, automatic refresh requests or owned-inventory
promotion. Unknown/invalid/withheld evidence stays visibly unknown.
"""
from pathlib import Path
import hashlib,json,os,re,stat,time
from diagnostic_session import _directory,_key,_linked,MAX_RUNS,MAX_RESULT_BYTES,MAX_REQUEST_BYTES,MAX_SESSION_SECONDS,MAX_MEASURE_SECONDS,MIN_INTERVAL_SECONDS
from equipment_observe import (ROLES, WEAPONS, parse_models, MAX_LEVEL, MAX_HEADERS,
                               MAX_WEAPON_COHORTS)
from effect_observe import MAX_ROLES, EFFECT_SLOTS, ROLE_PROBE_BYTES, match_state
from full_reference_observe import MAX_BYTES

SUPPORTED_VERSIONS={'0.1.45','0.1.46','0.1.47','0.1.48','0.1.49','0.1.50','0.1.51','0.1.52','0.1.53','0.1.54','0.1.55','0.1.56','0.1.57','0.1.58','0.1.59','0.1.60','0.1.61','0.1.62','0.1.63','0.1.64','0.1.65','0.1.66','0.1.67','0.1.68','0.1.69','0.1.70','0.1.71','0.1.72','0.1.73','0.1.74','0.1.75','0.1.76','0.1.77','0.1.78','0.1.79','0.1.80','0.1.81','0.1.82','0.1.83','0.1.84','0.1.85','0.1.86'}
REFRESH_VERSIONS={'0.1.46','0.1.47','0.1.48','0.1.49','0.1.50','0.1.51','0.1.52','0.1.53','0.1.54','0.1.55','0.1.56','0.1.57','0.1.58','0.1.59','0.1.60','0.1.61','0.1.62','0.1.63','0.1.64','0.1.65','0.1.66','0.1.67','0.1.68','0.1.69','0.1.70','0.1.71','0.1.72','0.1.73','0.1.74','0.1.75','0.1.76','0.1.77','0.1.78','0.1.79','0.1.80','0.1.81','0.1.82','0.1.83','0.1.84','0.1.85','0.1.86'}
# NTFS file-time and Python wall-clock sampling can differ briefly.
# Sequence, digest, manifest and explicit refresh limits remain mandatory.
CLOCK_SKEW_SECONDS=1.0
ROLE_LABELS={'melee_1':'Melee I','melee_2':'Melee II','ranged_1':'Ranged I','ranged_2':'Ranged II','head':'Head','torso':'Torso','arms':'Arms','waist':'Waist','legs':'Legs','accessory_1':'Accessory I','accessory_2':'Accessory II'}

class ViewError(ValueError):pass

def _pairs(items):
    out={}
    for key,value in items:
        if key in out:raise ViewError('Duplicate JSON field')
        out[key]=value
    return out

def _file(path, *, include_digest=False):
    try:before=path.lstat()
    except FileNotFoundError:return None
    if _linked(before) or not stat.S_ISREG(before.st_mode) or not 0<before.st_size<=MAX_RESULT_BYTES:raise ViewError('Invalid session report file')
    flags=os.O_RDONLY|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0)
    with os.fdopen(os.open(path,flags),'rb') as f:
        start=os.fstat(f.fileno())
        if _linked(start) or not stat.S_ISREG(start.st_mode) or _key(start)!=_key(before) or start.st_size!=before.st_size:raise ViewError('Report changed before reading')
        data=f.read(MAX_RESULT_BYTES+1);end=os.fstat(f.fileno())
        if len(data)!=before.st_size or end.st_mtime_ns!=before.st_mtime_ns or end.st_size!=before.st_size:raise ViewError('Report changed while reading')
    if _key(path.lstat())!=_key(before):raise ViewError('Report identity changed')
    try:obj=json.loads(data.decode('utf-8'),object_pairs_hook=_pairs)
    except (UnicodeError,json.JSONDecodeError) as exc:raise ViewError('Unavailable or incomplete JSON report') from exc
    if not isinstance(obj,dict):raise ViewError('Invalid report shape')
    return (obj,before.st_mtime,hashlib.sha256(data).hexdigest()) if include_digest else (obj,before.st_mtime)

def parse_labels(raw):
    result={}
    for value in raw or []:
        if not isinstance(value,str) or len(value.split('|',1))!=2:raise ViewError('Use code|display label')
        code,name=value.split('|',1);code=code.upper()
        if not re.fullmatch(r'[0-9A-F]{4}',code) or code in result or not 1<=len(name)<=80 or any(ord(c)<32 for c in name):raise ViewError('Invalid or duplicate label')
        result[code]=name
    if len(result)>12:raise ViewError('At most twelve labels')
    return result

def _integer(value, minimum=0):
    return type(value) is int and value >= minimum


def _check_scan(scan, complete, revision):
    """Reconcile producer counters before accepting any candidate values."""
    if not isinstance(scan, dict) or scan.get('coverage_complete') is not complete:
        raise ViewError('Invalid scan coverage')
    read, total, done, skipped, regions = (scan.get(k) for k in (
        'read_bytes', 'eligible_bytes', 'regions_completed', 'skipped_changed_regions', 'eligible_regions'))
    if not all(_integer(v, 1) for v in (read, total, done, regions)) or not _integer(skipped):
        raise ViewError('Invalid scan counters')
    if done + skipped != regions or read > MAX_BYTES or read < done or total - read < skipped:
        raise ViewError('Inconsistent scan counters')
    stable = scan.get('eligible_map_stable')
    if complete:
        if scan.get('stop') != 'address-space-end' or read != total or skipped or type(stable) is not bool:
            raise ViewError('Incomplete discovery')
        allowed = ('unchanged',) if stable else ('changed', 'query-failed')
    else:
        if (scan.get('stop') != 'region-map-changed' or not skipped or 100 * read < 95 * total
                or 'eligible_map_stable' not in scan or stable is not None):
            raise ViewError('Ineligible partial discovery')
        allowed = ('not-attempted',)
    recheck = scan.get('eligible_map_recheck')
    if (revision >= 55 or 'eligible_map_recheck' in scan) and recheck not in allowed:
        raise ViewError('Invalid final map check')
    keys = ('final_map_added_or_changed_regions', 'final_map_removed_or_changed_regions')
    if revision >= 56 or any(k in scan for k in keys):
        if not all(k in scan for k in keys):
            raise ViewError('Missing map counters')
        added, removed = (scan[k] for k in keys)
        if recheck in ('changed', 'unchanged'):
            if (not _integer(added) or not _integer(removed) or removed > regions
                    or bool(added + removed) != (recheck == 'changed')):
                raise ViewError('Invalid map counters')
        elif added is not None or removed is not None:
            raise ViewError('Unverified map counters')


def _check_cohort(data, complete, revision):
    scope = 'complete-observed-map' if complete else 'partial-region-map-changed'
    count = data.get('weapon_candidate_cohorts')
    if (data.get('candidate_search_scope') != scope or not _integer(count, 1)
            or count > MAX_WEAPON_COHORTS or type(data.get('complete_candidate_cohorts')) is not int
            or data['complete_candidate_cohorts'] != 1 or 'reason' in data):
        raise ViewError('Unconfirmed candidate cohort')
    rows = data.get('weapon_candidate_counts')
    if not isinstance(rows, list) or len(rows) != len(WEAPONS):
        raise ViewError('Missing weapon counts')
    remaining = set(WEAPONS)
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('role'), str) or row['role'] not in remaining:
            raise ViewError('Invalid weapon role')
        remaining.remove(row['role'])
        hits = row.get('header_hits_lower')
        if row.get('cap_hit') is not False or not _integer(hits, 1) or hits > MAX_HEADERS:
            raise ViewError('Invalid weapon hit counts')
        if revision >= 56 or 'retained_candidates' in row or 'unaccounted_hits' in row:
            if (not _integer(row.get('retained_candidates')) or row['retained_candidates'] != hits
                    or not _integer(row.get('unaccounted_hits')) or row['unaccounted_hits'] != 0):
                raise ViewError('Incomplete candidate accounting')


def _check_orientation(row, codes):
    """Recompute corroboration from declared groups. Never trust a summary flag alone."""
    roles = row.get('roles') if isinstance(row, dict) else None
    if not isinstance(roles, list) or not 2 <= len(roles) <= MAX_ROLES:
        raise ViewError('Invalid effect controls')
    declarations = {}
    full = True
    for entry in roles:
        role = entry.get('declared_role') if isinstance(entry, dict) else None
        if not isinstance(role, str) or role not in codes or role in declarations:
            raise ViewError('Invalid effect role')
        groups = entry.get('groups')
        if not isinstance(groups, list) or not 2 <= len(groups) <= EFFECT_SLOTS:
            raise ViewError('Invalid effect groups')
        labels, slots, owners = set(), set(), {}
        once = True
        for group in groups:
            label = group.get('declared_effect_label') if isinstance(group, dict) else None
            if (not isinstance(label, str) or not label.strip() or not label.isprintable()
                    or len(label) > 80 or '|' in label or label in labels):
                raise ViewError('Invalid effect label')
            labels.add(label)
            hits = group.get('matching_declared_codes')
            if not isinstance(hits, list):
                raise ViewError('Invalid group matches')
            once = once and len(hits) == 1
            for hit in hits:
                slot = hit.get('candidate_slot_index') if isinstance(hit, dict) else None
                if (not _integer(slot) or slot >= EFFECT_SLOTS or slot in slots
                        or not isinstance(hit.get('declared_code'), str)
                        or not re.fullmatch('[0-9A-F]{4}', hit['declared_code'])):
                    raise ViewError('Invalid effect match')
                code = hit['declared_code']
                key = min(code, code[2:] + code[:2])
                if owners.setdefault(key, (label, code)) != (label, code):
                    raise ViewError('Overlapping declared effect codes')
                slots.add(slot)
        if entry.get('all_declared_groups_once') is not once:
            raise ViewError('Invalid effect group summary')
        declarations[role] = labels
        full = full and once
    if row.get('all_declared_groups_once') is not full:
        raise ViewError('Invalid orientation summary')
    return declarations


def _check_effect(effect, codes, *, local, permitted, revision):
    if (not isinstance(effect, dict) or effect.get('live_effect_layout_verified') is not False
            or effect.get('global_uniqueness_verified', False) is not False
            or 'selected_orientation' in effect or (local and 'global_uniqueness_verified' not in effect)):
        raise ViewError('Invalid effect evidence')
    size, rows = effect.get('read_bytes'), effect.get('orientations')
    if not _integer(size) or size > MAX_ROLES * ROLE_PROBE_BYTES or size % 4 or not isinstance(rows, list):
        raise ViewError('Invalid effect read')
    status = effect.get('status')
    reason = effect.get('reason')
    if status == 'withheld':
        if rows:
            raise ViewError('Withheld effect matches')
        probe, support = 'not-run', 'withheld'
        if reason == 'mapping-or-fields-changed' and permitted:
            probe = 'interrupted'
        elif local and reason == 'no-fully-corroborated-local-orientation':
            if size not in range(2 * ROLE_PROBE_BYTES, MAX_ROLES * ROLE_PROBE_BYTES + 1, ROLE_PROBE_BYTES):
                raise ViewError('Invalid local check size')
            probe, support = 'completed', 'inconclusive'
        elif local or size or reason not in ('stable-complete-pinned-cohort-required', 'no-verified-current-effect-observation'):
            raise ViewError('Unexpected withheld effect check')
    else:
        if not permitted or reason is not None or len(rows) not in ((1, 2) if local else (2,)):
            raise ViewError('Effect check outside eligible discovery')
        declared = [_check_orientation(row, codes) for row in rows]
        names = [row.get('orientation_hypothesis') for row in rows]
        if (any(name not in ('catalogue-word', 'reversed-word') for name in names)
                or len(set(names)) != len(names) or declared[0] != declared[-1]
                or size != len(declared[0]) * ROLE_PROBE_BYTES):
            raise ViewError('Inconsistent effect hypotheses')
        probe, support = 'completed', match_state(rows)
        if local:
            if status != 'known-local-effect-id-candidates-observed' or not all(r['all_declared_groups_once'] for r in rows):
                raise ViewError('Local results require full corroboration')
        elif status != ('inconclusive' if support == 'inconclusive' and 'match_state' in effect
                        else 'known-effect-id-candidates-observed'):
            raise ViewError('Invalid effect status')
    # Older reports did not have explicit states. Derive them from the evidence.
    if revision >= 58 or 'probe_state' in effect or 'match_state' in effect:
        if effect.get('probe_state') != probe or effect.get('match_state') != support:
            raise ViewError('Contradictory effect summary')
    return support if probe == 'completed' else probe


def _check_effects(data, codes, scan, revision, n, previous):
    if 'local_effect_observation' in data and 'effect_observation' not in data:
        raise ViewError('Missing ordinary effect status')
    if previous and ('effect_observation' in data) != ('effect_observation' in previous):
        raise ViewError('Effect request changed')
    if 'effect_observation' not in data:
        return ''
    if revision < 52 or 'transition_plan' in data:
        raise ViewError('Unsupported effect request')
    accepted = data['preview_status'] != 'withheld'
    stable = accepted and scan['eligible_map_stable'] is True
    if previous and previous['effect_observation']['status'] == 'withheld':
        stable = False
    effect = data['effect_observation']
    support = _check_effect(effect, codes, local=False, permitted=stable, revision=revision)
    if previous and effect['orientations']:
        prior = previous['effect_observation']['orientations']
        if not prior or _check_orientation(prior[0], codes) != _check_orientation(effect['orientations'][0], codes):
            raise ViewError('Effect controls changed on refresh')
    if support == 'not-run':
        expected = 'stable-complete-pinned-cohort-required' if n == 1 else 'no-verified-current-effect-observation'
        if stable or effect['reason'] != expected:
            raise ViewError('Unexpected skipped effect check')
    if 'local_effect_observation' in data:
        if (n != 1 or revision < 55 or not accepted or scan.get('eligible_map_recheck') != 'changed'
                or (revision >= 56 and scan['final_map_added_or_changed_regions'] != 0)
                or effect['status'] != 'withheld' or effect['read_bytes']):
            raise ViewError('Invalid one-shot local effect check')
        support = _check_effect(data['local_effect_observation'], codes, local=True, permitted=True, revision=revision)
        prefix = 'Local effect check'
    else:
        prefix = 'Effect check'
    return ' · ' + prefix + ' ' + {
        'not-run':'not run', 'interrupted':'interrupted', 'inconclusive':'inconclusive',
        'one-orientation':'supports one hypothesis', 'ambiguous':'ambiguous (both hypotheses)'
    }[support]


def _coverage_text(scan):
    if not scan['coverage_complete']:
        return 'Partial discovery (changed regions skipped)'
    if scan['eligible_map_stable']:
        return 'Discovery map unchanged'
    if scan.get('eligible_map_recheck') == 'changed':
        return 'Final discovery map changed'
    if scan.get('eligible_map_recheck') == 'query-failed':
        return 'Final discovery map query failed'
    return 'Discovery map stability unconfirmed (legacy report)'


def _validate_report(data,manifest,n,previous=None):
    revision = int(manifest['version'].rsplit('.', 1)[1])
    if data.get('version')!=manifest['version'] or data.get('session')!=manifest['session'] or type(data.get('sequence')) is not int or data['sequence']!=n or data.get('status')!='equipment-preview-observation' or data.get('inventory')!='unverified' or data.get('live_layout_verified') is not False or data.get('global_uniqueness_verified') is not False:raise ViewError('Wrong session, version or evidence type')
    build=data.get('build')
    if data.get('game')!='nioh2.exe' or not isinstance(build,dict) or not isinstance(build.get('executable_sha256'),str) or not re.fullmatch(r'[a-f0-9]{64}',build['executable_sha256']) or type(build.get('executable_size')) is not int or build['executable_size']<=0:raise ViewError('Missing exact game fingerprint')
    declared=data.get('declared_models')
    if not isinstance(declared,list) or any(not isinstance(x,dict) or set(x)!={'role','code'} or not all(isinstance(v,str) for v in x.values()) for x in declared):raise ViewError('Invalid declared roles')
    try:models=parse_models([f"{d['role']}|{d['code']}" for d in declared])
    except (ValueError,RuntimeError) as exc:raise ViewError('Invalid declared roles') from exc
    if data.get('omitted_roles')!=[r for r in ROLES if r not in models]:raise ViewError('Inconsistent omitted roles')
    codes={r:c.hex().upper() for r,c in models.items()}
    plan=data.get('transition_plan')
    original_codes=dict(codes)
    if 'transition_plan' in data:
        if manifest['version'] not in ('0.1.49','0.1.50','0.1.51','0.1.52','0.1.53','0.1.54','0.1.55','0.1.56','0.1.57','0.1.58','0.1.59','0.1.60','0.1.61','0.1.62','0.1.63','0.1.64','0.1.65','0.1.66','0.1.67','0.1.68','0.1.69','0.1.70','0.1.71','0.1.72','0.1.73','0.1.74','0.1.75','0.1.76','0.1.77','0.1.78','0.1.79','0.1.80','0.1.81','0.1.82','0.1.83','0.1.84','0.1.85','0.1.86') or not isinstance(plan,dict) or set(plan)!={'role','original_code','alternate_code'}:raise ViewError('Invalid transition plan')
        role,original,alternate=(plan[k] for k in ('role','original_code','alternate_code'))
        if not isinstance(role,str) or role not in codes or not all(isinstance(v,str) and re.fullmatch(r'[0-9A-F]{4}',v) for v in (original,alternate)) or original==alternate:raise ViewError('Invalid transition codes')
        expected=alternate if n==2 else original
        if data.get('transition_phase')!=('baseline','alternate','restored')[n-1] or codes[role]!=expected:raise ViewError('Wrong transition phase')
        original_codes[role]=original
        from equipment_observe import parse_swap
        try:
            baseline=parse_models([f'{r}|{c}' for r,c in original_codes.items()])
            parse_swap(f'{role}|{alternate}',baseline)
        except (RuntimeError,ValueError) as exc:raise ViewError('Invalid transition declaration') from exc
    elif 'transition_phase' in data:raise ViewError('Missing transition plan')
    status=data.get('preview_status');fields=data.get('candidate_fields')
    if status not in ('withheld','candidate-fields-observed','candidate-fields-observed-partial-scan','candidate-fields-observed-pinned-refresh') or not isinstance(fields,list):raise ViewError('Unknown preview status')
    if status=='withheld':
        _check_effects(data, codes, None, revision, n, previous)
        if fields:raise ViewError('Withheld report contains fields')
        return codes,{},build,original_codes,plan,''
    values={}
    for item in fields:
        if not isinstance(item,dict) or set(item)!={'declared_role','declared_catalogue_code','level_candidate','weapon_familiarity_candidate'}:raise ViewError('Invalid candidate field shape')
        role=item['declared_role'];level=item['level_candidate'];fam=item['weapon_familiarity_candidate']
        if not isinstance(role,str) or role not in codes or role in values or item['declared_catalogue_code']!=codes[role] or type(level) is not int or not 1<=level<=MAX_LEVEL or (role in WEAPONS and (type(fam) is not int or not 0<=fam<=999)) or (role not in WEAPONS and fam is not None):raise ViewError('Candidate field mismatch')
        values[role]=(level,fam)
    if set(values)!=set(codes):raise ViewError('Missing candidate fields')
    if status == 'candidate-fields-observed-pinned-refresh':
        if (revision < 46 or not previous or previous['preview_status'] == 'withheld'
                or data.get('measurement_kind') != 'pinned-cohort-refresh' or 'scan' not in data
                or data['scan'] is not None or not _integer(data.get('refresh_read_bytes'))
                or data['refresh_read_bytes'] != 32 * len(codes)):
            raise ViewError('Invalid pinned refresh evidence')
        scan = data.get('discovery_scan')
        baseline = previous.get('scan') or previous.get('discovery_scan')
        if not isinstance(scan, dict) or scan != baseline:
            raise ViewError('Discovery changed on refresh')
        complete = baseline['coverage_complete']
        for key in ('weapon_candidate_counts', 'weapon_candidate_cohorts', 'complete_candidate_cohorts'):
            if previous.get(key) != data.get(key):
                raise ViewError('Cohort changed on refresh')
    else:
        if (revision >= 46 and (n != 1 or data.get('measurement_kind') != 'bounded-discovery')
                or 'discovery_scan' in data or 'refresh_read_bytes' in data):
            raise ViewError('Unexpected discovery')
        scan = data.get('scan')
        complete = status == 'candidate-fields-observed'
    _check_scan(scan, complete, revision)
    _check_cohort(data, complete, revision)
    effect_detail = _check_effects(data, codes, scan, revision, n, previous)
    if plan is not None:
        if n==1 and (status!='candidate-fields-observed' or data['scan'].get('eligible_map_stable') is not True):raise ViewError('Unstable transition baseline')
        if n>1 and status!='candidate-fields-observed-pinned-refresh':raise ViewError('Transition requires pinned refresh')
    return codes,values,build,original_codes,plan,effect_detail

class EquipmentView:
    def __init__(self,path,labels=()):
        self.closed = False
        self.path=Path(path);self.identity=_key(_directory(self.path));self.labels=parse_labels(labels);self.manifest=None;self.highest=0;self.build=None;self.codes=None;self.plan=None;self.report_digests={};self.report_raw_digests={}
    def request_refresh(self,now=time.time):
        """Explicit button action: exactly the existing fixed request protocol.
        No automatic request writes, arbitrary parameters or paths.
        """
        displayed = self.highest
        snap = self.read(now)
        if displayed and snap.get('sequence') != displayed:
            raise ViewError('Measurement changed. Reload the report first.')
        if not snap.get('can_request_refresh'):raise ViewError(snap.get('refresh_message','Refresh is unavailable'))
        n=snap['sequence']+1
        if not 2<=n<=MAX_RUNS or _key(_directory(self.path))!=self.identity:raise ViewError('Invalid refresh state')
        obj=_file(self.path/'session.json')
        if (obj is None or obj != (self.manifest, self.started)
                or _file(self.path/'closed.json') is not None or _file(self.path/f'result-{n}.json') is not None):
            raise ViewError('Session changed or closed')
        target=self.path/f'request-{n}.json'
        # Exclusive file creation; no path parameters, replacement or redirection.
        data=json.dumps({'session':self.manifest['session'],'operation':'refresh','sequence':n},separators=(',',':')).encode('utf-8')
        if len(data)>MAX_REQUEST_BYTES:raise ViewError('Fixed request exceeded budget')
        flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0)
        try:fd=os.open(target,flags,0o600)
        except FileExistsError:raise ViewError('A refresh is already pending') from None
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush()
        if _key(_directory(self.path))!=self.identity:raise ViewError('Folder identity changed')
        return {'status':'requested','sequence':n}
    def read(self,now=time.time):
        try:return self._read(now)
        except (OSError,ValueError,RuntimeError,TypeError):return {'status':'unavailable','banner':'REPORT UNAVAILABLE','detail':'No valid current session report; previous fields are hidden.','sequence':None,'rows':[],'closed':True}
    def _read(self,now):
        if _key(_directory(self.path))!=self.identity:raise ViewError('Folder identity changed')
        obj=_file(self.path/'session.json')
        if obj is None:return {'status':'waiting','banner':'WAITING FOR REPORT','detail':'No session report yet. This viewer does not access the game.','sequence':None,'rows':[],'closed':False}
        manifest,started=obj
        if (not isinstance(manifest.get('version'), str) or manifest['version'] not in SUPPORTED_VERSIONS
                or not isinstance(manifest.get('session'), str) or not re.fullmatch(r'[a-f0-9]{32}', manifest['session'])
                or type(manifest.get('max_runs')) is not int or manifest['max_runs'] != MAX_RUNS
                or manifest.get('measurement') != 'equipment-preview-header'
                or manifest.get('offline_user_confirmed') is not True or manifest.get('inventory') != 'unverified'):
            raise ViewError('Invalid equipment session manifest')
        if self.manifest is not None and (manifest != self.manifest or self.started != started):
            raise ViewError('Manifest changed')
        self.manifest, self.started = manifest, started
        present=[]
        for n in range(1,MAX_RUNS+1):
            obj=_file(self.path/f'result-{n}.json',include_digest=True)
            if obj is not None:
                if n!=len(present)+1:raise ViewError('Result sequence gap')
                d,mtime,raw_digest=obj
                if mtime + CLOCK_SKEW_SECONDS < (present[-1][1] if present else started):
                    raise ViewError('Invalid measurement time')
                previous = present[-1][0] if present else None
                codes,values,build,original_codes,plan,effect_detail=_validate_report(d,manifest,n,previous)
                digest=hashlib.sha256(json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()).hexdigest()
                if n in self.report_digests and self.report_digests[n]!=(digest,mtime):raise ViewError("Report was replaced")
                if n in self.report_raw_digests and self.report_raw_digests[n]!=raw_digest:raise ViewError('Report bytes were replaced')
                self.report_digests[n]=(digest,mtime)
                self.report_raw_digests[n]=raw_digest
                if (self.build is not None and build!=self.build) or (self.codes is not None and (original_codes!=self.codes or self.plan!=plan)):raise ViewError('Session declaration changed')
                if plan is not None and n>1 and d['preview_status']!='withheld':
                    baseline_values=present[0][3]
                    if any(values.get(r)!=baseline_values.get(r) for r in original_codes if r!=plan['role'] or n==3) or present[-1][0]['preview_status']=='withheld':raise ViewError('Transition controls differ')
                self.codes=original_codes;self.plan=plan;self.build=build;present.append((d,mtime,codes,values))
        if len(present)<self.highest:raise ViewError('Report disappeared')
        self.highest=len(present)
        closing=_file(self.path/'closed.json');closed=closing is not None
        if self.closed and not closed:
            raise ViewError('Session closure disappeared')
        if closing:
            self.closed = True
            cl,_=closing
            if cl.get('version')!=manifest['version'] or cl.get('session')!=manifest['session'] or type(cl.get('measurements')) is not int or cl['measurements']!=len(present):raise ViewError('Closure mismatch')
        current = now()
        historical = closed or current - started >= MAX_SESSION_SECONDS
        if not present:return {'status':'waiting','banner':'NO DATA','detail':'No completed measurement in this session.','sequence':None,'rows':[],'closed':historical}
        d,mtime,codes,values=present[-1];status=d['preview_status'];rows=[]
        for role in ROLES:
            code=codes.get(role);v=values.get(role);rows.append({'role':ROLE_LABELS[role],'code':code,'label':self.labels.get(code,code) if code else 'Unknown model','level':v[0] if v else None,'familiarity':v[1] if v else None})
        stale = not -CLOCK_SKEW_SECONDS <= current - mtime <= 150
        if status=='withheld':banner='PREVIEW WITHHELD';detail='No current fields were accepted; previous candidate values are hidden.'
        else:
            coverage = _coverage_text(d.get('scan') or d['discovery_scan'])
            source = 'Pinned cohort refresh' if status.endswith('pinned-refresh') else 'Candidate equipment preview'
            banner='LAST CAPTURE • NOT LIVE' if historical else 'CANDIDATE EQUIPMENT • NOT VERIFIED SLOTS'
            detail=f'{source} · {coverage}{effect_detail}. Ownership, slots and effects unverified.'
            if self.plan is not None:detail+=' · Controlled '+d['transition_phase']+' observation (not slot proof).'
            if not historical and stale:banner='OLDER CAPTURE • NOT LIVE'
        if _key(_directory(self.path))!=self.identity:raise ViewError('Folder changed during read')
        n=len(present);can_refresh=False;message='Closed or expired session' if historical else 'No pinned refresh available'
        if not historical and stale:
            message = 'Stale capture. Refresh disabled.'
        elif (not historical and manifest['version'] in REFRESH_VERSIONS and status != 'withheld'
              and manifest.get('operation') == 'refresh'
              and type(manifest.get('session_seconds')) is int and manifest['session_seconds'] == MAX_SESSION_SECONDS
              and type(manifest.get('minimum_seconds_between_starts')) is int
              and manifest['minimum_seconds_between_starts'] == MIN_INTERVAL_SECONDS):
            if n>=MAX_RUNS:message='Session refresh limit reached'
            elif current-started+MAX_MEASURE_SECONDS>=MAX_SESSION_SECONDS:message='Session is about to expire'
            else:
                request_path=self.path/f'request-{n+1}.json'
                try:request_path.lstat();message='Refresh pending (up to 120-second cooldown)'
                except FileNotFoundError:
                    can_refresh=True;message='Request next read (120-second minimum interval)'
                    if self.plan:
                        target=self.plan['alternate_code'] if n==1 else self.plan['original_code']
                        message=f"Manually equip {self.labels.get(target,target)} in {ROLE_LABELS[self.plan['role']]} first."
        return {'status':status,'banner':banner,'detail':detail,'sequence':n,'rows':rows,'closed':historical,'can_request_refresh':can_refresh,'refresh_message':message}


def launch_view(model,*,self_test=False,test_request=False):
    import tkinter as tk
    from tkinter import ttk
    try:root=tk.Tk()
    except tk.TclError as exc:raise ViewError('Native window unavailable') from exc
    root.title('Onibi | Equipment evidence');root.configure(bg='#171519');root.geometry('690x535');root.minsize(630,505)
    panel=tk.Frame(root,bg='#171519',padx=18,pady=14);panel.pack(fill='both',expand=True)
    tk.Label(panel,text='ONIBI  /  EQUIPMENT',font=('Segoe UI',18,'bold'),bg='#171519',fg='#f4e3c5').pack(anchor='w')
    banner=tk.Label(panel,font=('Segoe UI',10,'bold'),bg='#171519',fg='#e1bb79',anchor='w');banner.pack(fill='x',pady=(6,2))
    detail=tk.Label(panel,font=('Segoe UI',10),bg='#171519',fg='#c8c0bb',wraplength=640,justify='left',anchor='w');detail.pack(fill='x',pady=(0,12))
    style=ttk.Style(root);style.theme_use('clam');style.configure('Treeview',background='#242128',fieldbackground='#242128',foreground='#f1e2d1',rowheight=27,borderwidth=0,font=('Segoe UI',10));style.configure('Treeview.Heading',background='#3b3033',foreground='#e1bb79',font=('Segoe UI',10,'bold'));style.map('Treeview',background=[('selected','#584238')])
    tree=ttk.Treeview(panel,columns=('role','name','level','fam'),show='headings',height=11)
    for key,title,width,anchor in [('role','Declared role',115,'w'),('name','Known model',295,'w'),('level','Level',70,'center'),('fam','Weapon familiarity',130,'center')]:tree.heading(key,text=title);tree.column(key,width=width,anchor=anchor,stretch=(key=='name'))
    tree.tag_configure('unknown',foreground='#a69fa7');tree.pack(fill='both',expand=True)
    footer=tk.Frame(panel,bg='#171519');footer.pack(fill='x',pady=(12,0));sequence=tk.Label(footer,text='',bg='#171519',fg='#c8c0bb');sequence.pack(side='left')
    pin=tk.BooleanVar(root,False);tk.Checkbutton(footer,text='Keep above',variable=pin,command=lambda:root.attributes('-topmost',pin.get()),bg='#171519',fg='#e1bb79',selectcolor='#302b31',activebackground='#171519').pack(side='right')
    state={};timer=None
    refresh_note=tk.Label(footer,text='',bg='#171519',fg='#e1bb79',font=('Segoe UI',9));refresh_note.pack(side='bottom',anchor='w')
    def reload():
        nonlocal timer
        if timer is not None:root.after_cancel(timer);timer=None
        snap=model.read();state.clear();state.update(snap);banner.config(text=snap['banner']);detail.config(text=snap['detail']);sequence.config(text=f"Measurement {snap['sequence'] or '—'} • read-only report")
        for item in tree.get_children():tree.delete(item)
        for row in snap['rows']:
            tree.insert('', 'end',values=(row['role'],row['label'],row['level'] if row['level'] is not None else '—',row['familiarity'] if row['familiarity'] is not None else '—'),tags=('unknown',) if row['level'] is None else ())
        refresh_button.config(state='normal' if snap.get('can_request_refresh') else 'disabled');refresh_note.config(text=snap.get('refresh_message','Refresh unavailable'))
        if not snap['closed'] and not self_test:timer=root.after(2000,reload)
    def request():
        try:model.request_refresh()
        except (ValueError,RuntimeError,OSError):
            reload()
            refresh_note.config(text='Refresh unavailable or already pending');return
        reload()
    refresh_button=tk.Button(footer,text='Read game again',command=request,bg='#765640',fg='#fff1df',relief='flat',padx=8);refresh_button.pack(side='right',padx=5)
    tk.Button(footer,text='Reload report',command=reload,bg='#342c31',fg='#fff1df',relief='flat',padx=6).pack(side='right',padx=5)
    reload()
    if self_test:
        root.update_idletasks();count=len(tree.get_children())
        if test_request:refresh_button.invoke();root.update_idletasks()
        requested=test_request and state.get('refresh_message','').startswith('Refresh pending')
        root.destroy();return {'status':'pass','rows':count,'preview_status':state['status'],'live_verified':False,'refresh_button_verified':requested}
    root.mainloop();return {'status':'closed','live_verified':False}

def view_self_test(version):
    from tempfile import TemporaryDirectory
    from diagnostic_session import SessionFiles
    with TemporaryDirectory() as tmp:
        f=SessionFiles(Path(tmp)/'synthetic-view');declared=[{'role':r,'code':f'A0{i+1:02X}'} for i,r in enumerate(r for r in ROLES if r!='head')]
        f.publish('session.json',{'version':version,'session':f.token,'measurement':'equipment-preview-header','offline_user_confirmed':True,'inventory':'unverified','max_runs':MAX_RUNS})
        fields=[{'declared_role':d['role'],'declared_catalogue_code':d['code'],'level_candidate':60+i,'weapon_familiarity_candidate':10+i if d['role'] in WEAPONS else None} for i,d in enumerate(declared)]
        evidence = dict(measurement_kind='bounded-discovery', candidate_search_scope='partial-region-map-changed',
                        complete_candidate_cohorts=1, weapon_candidate_cohorts=1,
                        weapon_candidate_counts=[dict(role=role, header_hits_lower=1, cap_hit=False,
                                                      retained_candidates=1, unaccounted_hits=0) for role in sorted(WEAPONS)],
                        scan=dict(coverage_complete=False, stop='region-map-changed', read_bytes=9500,
                                  eligible_bytes=10000, regions_completed=1, skipped_changed_regions=1,
                                  eligible_regions=2, eligible_map_stable=None, eligible_map_recheck='not-attempted',
                                  final_map_added_or_changed_regions=None, final_map_removed_or_changed_regions=None))
        f.publish('result-1.json',{'version':version,'session':f.token,'sequence':1,'game':'nioh2.exe','build':{'executable_sha256':'a'*64,'executable_size':1},'status':'equipment-preview-observation','preview_status':'candidate-fields-observed-partial-scan','inventory':'unverified','live_layout_verified':False,'global_uniqueness_verified':False,**evidence,'declared_models':declared,'omitted_roles':['head'],'candidate_fields':fields})
        f.publish('closed.json',{'version':version,'session':f.token,'status':'user-stopped','measurements':1})
        model=EquipmentView(f.path,['A001|Synthetic Fists']);snap=model.read()
        if snap['rows'][0]['label']!='Synthetic Fists' or snap['rows'][0]['level']!=60 or snap['sequence']!=1 or not snap['closed']:raise ViewError('Synthetic report validation mismatch')
        result=launch_view(model,self_test=True)
        if result['rows']!=11 or result['preview_status']!='candidate-fields-observed-partial-scan':raise ViewError('Synthetic window mismatch')
        active=SessionFiles(Path(tmp)/'synthetic-active-view')
        active.publish('session.json',{'version':version,'session':active.token,'measurement':'equipment-preview-header','operation':'refresh','session_seconds':900,'minimum_seconds_between_starts':120,'offline_user_confirmed':True,'inventory':'unverified','max_runs':MAX_RUNS})
        active.publish('result-1.json',{'version':version,'session':active.token,'sequence':1,'game':'nioh2.exe','build':{'executable_sha256':'a'*64,'executable_size':1},'status':'equipment-preview-observation','preview_status':'candidate-fields-observed-partial-scan','inventory':'unverified','live_layout_verified':False,'global_uniqueness_verified':False,**evidence,'declared_models':declared,'omitted_roles':['head'],'candidate_fields':fields})
        click=launch_view(EquipmentView(active.path),self_test=True,test_request=True)
        if not click['refresh_button_verified'] or not active.request(2):raise ViewError('Synthetic refresh control mismatch')
        return {**result,'fixture':'synthetic-equipment-view','refresh_button_verified':True}

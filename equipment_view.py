"""Local read-only display of an explicitly selected equipment measurement.

No game handle, catalogue download, refresh requests or owned-inventory
promotion. Unknown/invalid/withheld evidence stays visibly unknown.
"""
from pathlib import Path
import hashlib,json,os,re,stat,time
from diagnostic_session import _directory,_key,_linked,MAX_RUNS,MAX_RESULT_BYTES
from equipment_observe import ROLES,WEAPONS,parse_models,MAX_LEVEL

SUPPORTED_VERSIONS={'0.1.45','0.1.46','0.1.47'}
ROLE_LABELS={'melee_1':'Melee I','melee_2':'Melee II','ranged_1':'Ranged I','ranged_2':'Ranged II','head':'Head','torso':'Torso','arms':'Arms','waist':'Waist','legs':'Legs','accessory_1':'Accessory I','accessory_2':'Accessory II'}

class ViewError(ValueError):pass

def _pairs(items):
    out={}
    for key,value in items:
        if key in out:raise ViewError('Duplicate JSON field')
        out[key]=value
    return out

def _file(path):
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
    return obj,before.st_mtime

def parse_labels(raw):
    result={}
    for value in raw or []:
        if not isinstance(value,str) or len(value.split('|',1))!=2:raise ViewError('Use code|display label')
        code,name=value.split('|',1);code=code.upper()
        if not re.fullmatch(r'[0-9A-F]{4}',code) or code in result or not 1<=len(name)<=80 or any(ord(c)<32 for c in name):raise ViewError('Invalid or duplicate label')
        result[code]=name
    if len(result)>11:raise ViewError('At most eleven labels')
    return result

def _validate_report(data,manifest,n):
    if data.get('version')!=manifest['version'] or data.get('session')!=manifest['session'] or type(data.get('sequence')) is not int or data['sequence']!=n or data.get('status')!='equipment-preview-observation' or data.get('inventory')!='unverified' or data.get('live_layout_verified') is not False or data.get('global_uniqueness_verified') is not False:raise ViewError('Wrong session, version or evidence type')
    build=data.get('build')
    if data.get('game')!='nioh2.exe' or not isinstance(build,dict) or not re.fullmatch(r'[a-f0-9]{64}',str(build.get('executable_sha256'))) or type(build.get('executable_size')) is not int or build['executable_size']<=0:raise ViewError('Missing exact game fingerprint')
    declared=data.get('declared_models')
    if not isinstance(declared,list) or any(not isinstance(x,dict) or set(x)!={'role','code'} for x in declared):raise ViewError('Invalid declared roles')
    try:models=parse_models([f"{d['role']}|{d['code']}" for d in declared])
    except (ValueError,RuntimeError) as exc:raise ViewError('Invalid declared roles') from exc
    if data.get('omitted_roles')!=[r for r in ROLES if r not in models]:raise ViewError('Inconsistent omitted roles')
    codes={r:c.hex().upper() for r,c in models.items()}
    status=data.get('preview_status');fields=data.get('candidate_fields')
    if status not in ('withheld','candidate-fields-observed','candidate-fields-observed-partial-scan','candidate-fields-observed-pinned-refresh') or not isinstance(fields,list):raise ViewError('Unknown preview status')
    if status=='withheld':
        if fields:raise ViewError('Withheld report contains fields')
        return codes,{},build
    values={}
    for item in fields:
        if not isinstance(item,dict) or set(item)!={'declared_role','declared_catalogue_code','level_candidate','weapon_familiarity_candidate'}:raise ViewError('Invalid candidate field shape')
        role=item['declared_role'];level=item['level_candidate'];fam=item['weapon_familiarity_candidate']
        if role not in codes or role in values or item['declared_catalogue_code']!=codes[role] or type(level) is not int or not 1<=level<=MAX_LEVEL or (role in WEAPONS and (type(fam) is not int or not 0<=fam<=999)) or (role not in WEAPONS and fam is not None):raise ViewError('Candidate field mismatch')
        values[role]=(level,fam)
    if set(values)!=set(codes):raise ViewError('Missing candidate fields')
    if status=='candidate-fields-observed-pinned-refresh':
        if n==1 or data.get('measurement_kind')!='pinned-cohort-refresh' or data.get('scan') is not None or data.get('refresh_read_bytes')!=32*len(codes):raise ViewError('Invalid pinned refresh evidence')
    else:
        scan=data.get('scan')
        if not isinstance(scan,dict) or scan.get('coverage_complete') is not (status=='candidate-fields-observed'):raise ViewError('Invalid coverage evidence')
    return codes,values,build

class EquipmentView:
    def __init__(self,path,labels=()):
        self.path=Path(path);self.identity=_key(_directory(self.path));self.labels=parse_labels(labels);self.manifest=None;self.highest=0;self.build=None;self.codes=None;self.report_digests={}
    def read(self,now=time.time):
        try:return self._read(now)
        except (OSError,ValueError,RuntimeError):return {'status':'unavailable','banner':'REPORT UNAVAILABLE','detail':'No valid current session report; previous fields are hidden.','sequence':None,'rows':[],'closed':True}
    def _read(self,now):
        if _key(_directory(self.path))!=self.identity:raise ViewError('Folder identity changed')
        obj=_file(self.path/'session.json')
        if obj is None:return {'status':'waiting','banner':'WAITING FOR REPORT','detail':'No session report yet. This viewer does not access the game.','sequence':None,'rows':[],'closed':False}
        manifest,started=obj
        if manifest.get('version') not in SUPPORTED_VERSIONS or not re.fullmatch(r'[a-f0-9]{32}',str(manifest.get('session'))) or manifest.get('measurement')!='equipment-preview-header' or manifest.get('offline_user_confirmed') is not True or manifest.get('inventory')!='unverified' or manifest.get('max_runs')!=MAX_RUNS:raise ViewError('Invalid equipment session manifest')
        if self.manifest is not None and manifest!=self.manifest:raise ViewError('Manifest changed')
        self.manifest=manifest
        present=[]
        for n in range(1,MAX_RUNS+1):
            obj=_file(self.path/f'result-{n}.json')
            if obj is not None:
                if n!=len(present)+1:raise ViewError('Result sequence gap')
                d,mtime=obj;codes,values,build=_validate_report(d,manifest,n)
                digest=hashlib.sha256(json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()).hexdigest()
                if n in self.report_digests and self.report_digests[n]!=digest:raise ViewError("Report was replaced")
                self.report_digests[n]=digest
                if (self.build is not None and build!=self.build) or (self.codes is not None and codes!=self.codes):raise ViewError('Session declaration changed')
                self.codes=codes;self.build=build;present.append((d,mtime,codes,values))
        if len(present)<self.highest:raise ViewError('Report disappeared')
        self.highest=len(present)
        closing=_file(self.path/'closed.json');closed=closing is not None
        if closing:
            cl,_=closing
            if cl.get('version')!=manifest['version'] or cl.get('session')!=manifest['session'] or type(cl.get('measurements')) is not int or cl['measurements']!=len(present):raise ViewError('Closure mismatch')
        expired=now()-started>900;historical=closed or expired
        if not present:return {'status':'waiting','banner':'NO DATA','detail':'No completed measurement in this session.','sequence':None,'rows':[],'closed':historical}
        d,mtime,codes,values=present[-1];status=d['preview_status'];rows=[]
        for role in ROLES:
            code=codes.get(role);v=values.get(role);rows.append({'role':ROLE_LABELS[role],'code':code,'label':self.labels.get(code,code) if code else 'Unknown model','level':v[0] if v else None,'familiarity':v[1] if v else None})
        if status=='withheld':banner='PREVIEW WITHHELD';detail='No current fields were accepted; previous candidate values are hidden.'
        else:
            scan=d.get('scan') or d.get('discovery_scan') or {};coverage='Partial discovery' if not scan.get('coverage_complete') else 'Completed observed-map discovery';source='Pinned cohort refresh' if status.endswith('pinned-refresh') else 'Candidate equipment preview'
            banner='LAST CAPTURE • NOT LIVE' if historical else 'CANDIDATE EQUIPMENT • NOT VERIFIED SLOTS'
            detail=f'{source} · {coverage} · known declared models only. Ownership, actual slots and effects are unverified.'
            if not historical and now()-mtime>150:banner='OLDER CAPTURE • NOT LIVE'
        if _key(_directory(self.path))!=self.identity:raise ViewError('Folder changed during read')
        return {'status':status,'banner':banner,'detail':detail,'sequence':len(present),'rows':rows,'closed':historical}


def launch_view(model,*,self_test=False):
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
    def reload():
        nonlocal timer
        if timer is not None:root.after_cancel(timer);timer=None
        snap=model.read();state.clear();state.update(snap);banner.config(text=snap['banner']);detail.config(text=snap['detail']);sequence.config(text=f"Measurement {snap['sequence'] or '—'} • read-only report")
        for item in tree.get_children():tree.delete(item)
        for row in snap['rows']:
            tree.insert('', 'end',values=(row['role'],row['label'],row['level'] if row['level'] is not None else '—',row['familiarity'] if row['familiarity'] is not None else '—'),tags=('unknown',) if row['level'] is None else ())
        if not snap['closed'] and not self_test:timer=root.after(2000,reload)
    tk.Button(footer,text='Reload report',command=reload,bg='#765640',fg='#fff1df',relief='flat',padx=10).pack(side='right',padx=8)
    reload()
    if self_test:
        root.update_idletasks();count=len(tree.get_children());root.destroy();return {'status':'pass','rows':count,'preview_status':state['status'],'live_verified':False}
    root.mainloop();return {'status':'closed','live_verified':False}

def view_self_test(version):
    from tempfile import TemporaryDirectory
    from diagnostic_session import SessionFiles
    with TemporaryDirectory() as tmp:
        f=SessionFiles(Path(tmp)/'synthetic-view');declared=[{'role':r,'code':f'A0{i+1:02X}'} for i,r in enumerate(r for r in ROLES if r!='head')]
        f.publish('session.json',{'version':version,'session':f.token,'measurement':'equipment-preview-header','offline_user_confirmed':True,'inventory':'unverified','max_runs':MAX_RUNS})
        fields=[{'declared_role':d['role'],'declared_catalogue_code':d['code'],'level_candidate':60+i,'weapon_familiarity_candidate':10+i if d['role'] in WEAPONS else None} for i,d in enumerate(declared)]
        f.publish('result-1.json',{'version':version,'session':f.token,'sequence':1,'game':'nioh2.exe','build':{'executable_sha256':'a'*64,'executable_size':1},'status':'equipment-preview-observation','preview_status':'candidate-fields-observed-partial-scan','inventory':'unverified','live_layout_verified':False,'global_uniqueness_verified':False,'scan':{'coverage_complete':False},'declared_models':declared,'omitted_roles':['head'],'candidate_fields':fields})
        f.publish('closed.json',{'version':version,'session':f.token,'status':'user-stopped','measurements':1})
        model=EquipmentView(f.path,['A001|Synthetic Fists']);snap=model.read()
        if snap['rows'][0]['label']!='Synthetic Fists' or snap['rows'][0]['level']!=60 or snap['sequence']!=1 or not snap['closed']:raise ViewError('Synthetic report validation mismatch')
        result=launch_view(model,self_test=True)
        if result['rows']!=11 or result['preview_status']!='candidate-fields-observed-partial-scan':raise ViewError('Synthetic window mismatch')
        return {**result,'fixture':'synthetic-equipment-view'}

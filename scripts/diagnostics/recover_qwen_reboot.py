#!/usr/bin/env python3
"""Read Qwen large-suite checkpoints, committed SQLite data and selected Ubuntu logs.
Run from the benchmark project as your usual user after the reboot. No inference.
"""
import argparse, datetime, gzip, hashlib, json, os, re, shutil, sqlite3, subprocess, sys, tarfile, tempfile
from pathlib import Path

ROOT = Path.cwd()
GIB = 1024**3
GROUP = re.compile(r'^(01-96k-medium|02-96k-budgets|03-96k-xhigh|04-128k-probes)$')
FAULT = re.compile(r'device lost from bus|SMU.*(hang|error)|MES failed|GPU reset|gpu fault|ring .*timeout|reg_write_reg_wait|VM_L2_PROTECTION_FAULT|PCIe Bus Error|AER:.*(Fatal|Uncorrected)|Hardware Error|machine check exception|out of memory|oom.kill|thermal shutdown|critical temperature|lockup|kernel panic|BUG:|watchdog:.*(stall|fail)|general protection fault|EDAC.*(CE |UE )', re.I)
END = re.compile(r'systemd-shutdown|reboot:|Shutting down|powering off|Reached target .*([Ss]hutdown|[Rr]eboot|[Pp]ower.off)|system is rebooting|Starting .*reboot|systemd-logind.*(power key|reboot|shutdown)|systemd-oomd|unattended-upgrades.*reboot|systemd-pstore|pstore:|unclean|journal.*corrupt',re.I)
def read(p):
    try: return Path(p).read_text(errors='replace').strip()
    except OSError: return ''
def obj(s):
    try: return json.loads(s) if isinstance(s,str) else s
    except Exception: return None
def bootid(v):
    s=str(v).lower().replace('-','')
    return s if re.fullmatch('[a-f0-9]{32}',s) else ''
def save(p, v):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(v if isinstance(v,str) else json.dumps(v,ensure_ascii=False,default=str,indent=1))
def metrics(rows):
    vals=[]
    for r in rows:
        d=obj(r.get('data')) or {}
        if not isinstance(d,dict):continue
        x={k:d.get(k) for k in ('gpu_edge_c','gpu_junction_c','gpu_mem_c','cpu_temp_c','watts','gpu_fan_rpm','busy_pct','placement','source','psi_full_avg10')}
        x.update(ts=r.get('ts'),fatal=r.get('fatal'))
        for key in ('ram_available','swap'):
            if isinstance(d.get(key),(int,float)):x[key+'_gib']=round(d[key]/GIB,4)
        if all(isinstance(d.get(k),(float,int)) for k in ('vram','vram_total')):
            x['free_vram_gib']=round((d['vram_total']-d['vram'])/GIB,4)
        vals.append(x)
    limits={}
    for k in ('gpu_edge_c','gpu_junction_c','gpu_mem_c','cpu_temp_c','watts','free_vram_gib','ram_available_gib'):
        a=[x[k] for x in vals if isinstance(x.get(k),(int,float))]
        if a:limits[k]=(min if 'gib' in k else max)(a)
    return dict(n=len(vals),peaks_and_min_free=limits,last_60=vals[-60:],fatal=[x for x in vals if x['fatal']][-10:])
def dbcopy(db, temp, ids, dest, notes):
    # Work on an isolated copy including any uncheckpointed WAL. Never open the original in SQLite.
    paths=[Path(str(db)+suffix) for suffix in ('','-wal','-journal')]
    def fingerprint():return [(p,p.stat().st_size,p.stat().st_mtime_ns) for p in paths if p.is_file()]
    files=fingerprint()
    if not db.is_file():raise ValueError('Missing results/bench.sqlite')
    if sum(s for p,s,t in files)+300*1024**2>shutil.disk_usage(temp).free:
        raise ValueError('Insufficient space to snapshot DB, using checkpoints only')
    for p,s,t in files:shutil.copyfile(p,temp/p.name)
    if files!=fingerprint():raise RuntimeError('Database changed during snapshot. Close other benchmarks first.')
    conn=sqlite3.connect(temp/db.name,timeout=4)
    conn.row_factory=sqlite3.Row
    try:
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.execute('PRAGMA query_only=ON')
        for folder,cid in ids:
            for table in ('samples','requests','events','releases','campaigns'):
                try:
                    columns=[x[1] for x in conn.execute('PRAGMA table_info('+table+')')]
                    key='id' if table=='campaigns' else next(k for k in ('campaign','campaign_id','cid') if k in columns)
                    order='id' if 'id' in columns else 'rowid'
                    rows=[dict(x) for x in conn.execute(f'SELECT * FROM {table} WHERE {key}=? ORDER BY {order}',(cid,))]
                    save(dest/folder/(table+'.json'),rows)
                    if table=='samples' and rows:save(dest/folder/'telemetry-summary.json',metrics(rows))
                except Exception as e:notes.append(f'{cid} {table}: {e}')
    finally:conn.close()

def logs(out, bid, current, notes):
    prefix=['/usr/bin/sudo','-n'] if Path('/usr/bin/sudo').exists() else []
    def run(args):
        for pre in ([prefix,[]] if prefix else [[]]):
            try:
                r=subprocess.run(pre+args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=40,
                                 text=True,errors='replace',env=dict(os.environ,LC_ALL='C'))
                if r.returncode==0:return r.stdout
                err=r.stderr.strip()[:300]
            except Exception as e:err=str(e)
        notes.append(f'{args[:6]} {err}')
        return ''
    def journal(*flags):
        return run(['/usr/bin/journalctl','--no-pager','-q',*flags])
    boots=journal('--list-boots')
    save(out/'boots.txt',boots)
    listed=re.findall(r'^\s*-?\d+\s+([a-f0-9]{32})\s',boots,re.M)
    if not bid:
        notes.append('No saved boot ID. Using previous boot as an unconfirmed candidate only.')
        bid='-1'
    if bid==current:notes.append('Suite belongs to current boot. Verify selected directory.')
    def j(b,*args):return journal('-b',b,'-o','short-monotonic',*args)
    # Match the final wall clock to boot uptime without assuming the RTC was correct.
    for scope,flags in [('system',[]),('kernel',['-k'])]:
        raw=journal('-b',bid,'-n','10','-o','json',*flags)
        stamps=[]
        for line in raw.splitlines():
            e=obj(line) or {}
            stamps.append({k:e.get(k) for k in ('__REALTIME_TIMESTAMP','__MONOTONIC_TIMESTAMP','_BOOT_ID','_COMM')})
        save(out/('last-'+scope+'-times.json'),stamps)
    kernel=j(bid,'-k','-n','5000')
    if not kernel.strip():notes.append('No kernel journal available for selected boot.')
    save(out/'test-kernel.log',kernel)
    save(out/'test-kernel-alerts.log','\n'.join(l for l in kernel.splitlines() if FAULT.search(l)))
    for label,flags in [('test-system',[]),('test-ollama',['-u','ollama.service'])]:
        raw=j(bid,'-n','600',*flags).splitlines()
        # Exclude general desktop messages, HTTP payloads and server environment dumps.
        if raw:save(out/(label+'-last-timestamp.txt'),raw[-1].split(']',1)[0]+']')
        select=[]
        for l in raw:
            if re.search(r'(server config|env[:=]|prompt["=:]|authorization|api[_-]?key|password|token=|sudo\[)',l,re.I):continue
            if label=='test-system':
                if not (FAULT.search(l) or END.search(l) or re.search('amdgpu|gpu reset|segfault|systemd-coredump|thermal|overheat',l,re.I)):continue
            elif not re.search(r'error|warn|runner|memory|offload|cache|level=ERROR|ROCm|/api/chat|timed out|truncat|flash.attention',l,re.I):continue
            select.append(l[:1500])
        save(out/(label+'.log'),'\n'.join(select))
    nextboot=current
    if bid in listed and listed.index(bid)+1<len(listed):nextboot=listed[listed.index(bid)+1]
    elif bid not in listed:notes.append('Next boot unverified. Using current boot for startup clues.')
    if nextboot:
        lines=j(nextboot,'-k').splitlines()+j(nextboot,'-u','systemd-pstore.service').splitlines()
        save(out/'after-reboot.log','\n'.join(l for l in lines if FAULT.search(l) or END.search(l) or re.search(r'Linux version |AER:|MCE:|EDAC|watchdog|reset reason|ramoops|recovering journal|recovery complete',l,re.I)))
    for folder in ('/sys/fs/pstore','/var/lib/systemd/pstore'):
        if not Path(folder).is_dir():continue
        names=run(['/usr/bin/ls','-1',folder]).splitlines()
        save(out/(Path(folder).parent.name+'-pstore-list.txt'),'\n'.join(names))
        for name in sorted(names)[-30:]:
            if re.fullmatch(r'(?:dmesg|console)-[A-Za-z0-9_.-]+',name):
                log=run(['/usr/bin/tail','-c','131072',folder+'/'+name])
                if log and '\x00' not in log:save(out/(Path(folder).parent.name+'-'+name+'.txt'),log)
    return [l for l in kernel.splitlines() if FAULT.search(l)][-4:]

def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('suite',nargs='?',type=Path)
    ap.add_argument('--list',action='store_true')
    a=ap.parse_args()
    if os.geteuid()==0:sys.exit('Run as your normal user. Only journal and pstore reads use existing sudo credentials.')
    dirs=sorted([p for p in (ROOT / 'results/suites').glob('qwen-large-*') if p.is_dir() and not p.is_symlink()],key=lambda p:(p/'launch.json' if (p/'launch.json').exists() else p).stat().st_mtime_ns,reverse=True)
    if not dirs:sys.exit('No qwen-large-* directories under results/suites. Check the project path and script name.')
    if a.list:
        for d in dirs:print(d.relative_to(ROOT), (obj(read(d/'launch.json')) or {}).get('start','?'))
        return
    suite=a.suite.resolve() if a.suite else dirs[0]
    if suite not in dirs:sys.exit('Select a qwen-large-* directory under results/suites.')
    print('Recovering',suite.name,flush=True)
    notes=[]
    diagnostics = Path.cwd() / "diagnostics"
    diagnostics.mkdir(mode=0o700, exist_ok=True)
    dest=Path(tempfile.mkdtemp(prefix='qwen-reboot-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-',dir=diagnostics))
    launch=obj(read(suite/'launch.json')) or {}
    bid=bootid(launch.get('boot'))
    current=bootid(read('/proc/sys/kernel/random/boot_id'))
    info=dict(suite=suite.name,launch=launch,current_boot=current,current_kernel=os.uname().release,blocks=[],notes=notes)
    ids=[]
    for f in sorted(suite.iterdir()):
        if f.is_symlink() or not f.is_dir() or not GROUP.fullmatch(f.name):continue
        b=dest/f.name
        for p in f.iterdir():
            if p.is_symlink() or not p.is_file():continue
            if p.name in ('status.json','plan.json','before.json','after.json','measurements.json','error.json','scorecard.json','latest-samples.json','kernel-live.txt','boot-check.txt','benchmark-c19.toml'):
                try: b.mkdir(exist_ok=True);shutil.copyfile(p,b/p.name)
                except OSError as e:notes.append(str(e))
        s=obj(read(b/'status.json')) or {}
        if not s:notes.append(f'{f.name} missing or invalid status. Check original archives.')
        if not bid:bid=bootid(s.get('boot'))
        cid=s.get('campaign')
        if type(cid) is int and cid>0:ids.append((f.name,cid))
        item={k:s.get(k) for k in ('campaign','state','stage','completed_requests','primary_error','first_kernel_error','active')}
        info['blocks'].append(dict(folder=f.name,**item))
        print(f.name,'campaign',cid,s.get('state'),s.get('stage'),'completed',s.get('completed_requests'))
        if s.get('active'):print('Last checkpoint:',s['active'].get('case'))
        if s.get('primary_error'):print('Recorded stop:',s['primary_error'])
    info['test_boot']=bid
    print('Test boot',bid or 'unknown',flush=True)
    try:info['last_matching_lines']=logs(dest/'system',bid,current,notes)
    except Exception as e:notes.append('System log collection: '+str(e))
    try:
        if ids:
            with tempfile.TemporaryDirectory(dir=ROOT) as temp:dbcopy(ROOT/'results/bench.sqlite',Path(temp),ids,dest,notes)
    except Exception as e:notes.append('Database snapshot: '+str(e))
    for block in info['blocks']:
        b=dest/block['folder']
        if not (b/'telemetry-summary.json').exists():
            rows=obj(read(b/'latest-samples.json'))
            if rows:save(b/'telemetry-summary.json',metrics(rows));notes.append(b.name+' uses older checkpoint samples only')
        summary=obj(read(b/'telemetry-summary.json')) or {}
        if summary:print(b.name,'samples',summary['n'],'peaks and minimum free GiB',summary['peaks_and_min_free'])
    if (suite/'qwen_large.py').is_file():info['runner_sha256']=hashlib.sha256((suite/'qwen_large.py').read_bytes()).hexdigest()
    save(dest/'overview.json',info)
    for n in notes:print('Note:',n)
    archive=dest.with_name(dest.name+'.tar.gz')
    with tarfile.open(archive,'x:gz',compresslevel=3) as t:t.add(dest,arcname=dest.name)
    with gzip.open(archive,'rb') as g:
        while g.read(1024**2):pass
    with tarfile.open(archive,'r:gz') as t:t.getmember(dest.name+'/overview.json')
    print('Review folder:',dest)
    print('Upload:',archive,flush=True)
if __name__=='__main__':main()

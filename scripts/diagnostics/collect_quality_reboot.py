#!/usr/bin/env python3
"""Read-only incident collector. Run as the normal Ubuntu user from the benchmark root."""
import datetime, json, os, re, sqlite3, subprocess, tarfile, tempfile
from pathlib import Path
from contextlib import closing

def main():
    os.umask(0o077)
    if os.geteuid()==0: raise SystemExit("Run as your normal user. Do not sudo the script.")
    base=Path.cwd()
    if not (base/'results').is_dir(): raise SystemExit("Run from ~/Projects/BenchmarkQwen3827B")
    diagnostics = Path.cwd() / "diagnostics"
    diagnostics.mkdir(mode=0o700, exist_ok=True)
    out=Path(tempfile.mkdtemp(prefix='quality-reboot-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'-',dir=diagnostics))
    def write(name,data):
        (out/name).write_text(data if isinstance(data,str) else json.dumps(data,ensure_ascii=False,indent=2))
    def run(name,args):
        try:
            r=subprocess.run(args,capture_output=True,text=True,errors='replace',timeout=25)
            write(name,r.stdout+('\n'+r.stderr if r.stderr else ''))
            return r.stdout
        except Exception as e:
            write(name,str(e));return ''
    privileged=False
    try:
        privileged=subprocess.run(['/usr/bin/sudo','-v'],timeout=90).returncode==0
    except Exception: pass
    prefix=['/usr/bin/sudo','-n'] if privileged else []
    if not privileged: print('Collecting with normal journal permissions. Some logs may be missing.')
    def journal(name,*args):
        return run(name,prefix+['/usr/bin/journalctl','--no-pager','-q',*args])
    boots=journal('boot-list.txt','--list-boots','-n','10')
    current=Path('/proc/sys/kernel/random/boot_id').read_text().strip().replace('-','')
    target=None
    suites=sorted((p for p in (base / 'results/suites').glob('quality-suite-????????-??????') if p.is_dir() and not p.is_symlink()),reverse=True)
    suite=next((x for x in suites if (x/'suite-status.json').is_file() or list(x.glob('*/status.json'))),None)
    info={'current_boot':current,'suite':suite.name if suite else None,'privileged_journal':privileged}
    ids=set()
    if suite:
        print('Reading',suite.name)
        for f in [suite/'suite-status.json',suite/'display-events.json',*sorted(suite.glob('*/status.json'))]:
            if f.is_file() and not f.is_symlink():
                try:
                    obj=json.loads(f.read_text())
                    write(f.parent.name+'-'+f.name,obj)
                    if f.name=='status.json': ids.add(int(obj['campaign']))
                except Exception as exc: write(f.parent.name+'-error.txt',str(exc))
        info['existing_archives']=[p.name for p in sorted(suite.glob('*.tar.gz'))]
        # Only read the latest checked campaign's committed data. Never modify/repack originals.
        if ids:
            cid=max(ids)
            info['campaign']=cid
            try:
                with closing(sqlite3.connect('file:results/bench.sqlite?mode=ro',uri=True,timeout=5)) as db:
                    db.row_factory=sqlite3.Row
                    db.execute('BEGIN')
                    row=db.execute('SELECT id,started,state,reason,metadata FROM campaigns WHERE id=?',(cid,)).fetchone()
                    meta=json.loads(row['metadata'])
                    raw=meta['system']['boot'].replace('-','').lower()
                    if re.fullmatch('[a-f0-9]{32}',raw): target=raw
                    info.update(db_state=row['state'],db_reason=row['reason'],campaign_start=row['started'])
                    for tbl,cols,limit in [('samples','*',600),('requests','id,step,seq,started,ended,state,spec,error',80),
                                           ('events','*',300),('releases','request,ts,verified',80)]:
                        rows=[dict(x) for x in db.execute(f'SELECT {cols} FROM {tbl} WHERE campaign=? ORDER BY rowid DESC LIMIT ?',(cid,limit))][::-1]
                        for item in rows:
                            for field in ('data','spec'):
                                if isinstance(item.get(field),str):
                                    try: item[field]=json.loads(item[field])
                                    except ValueError: pass
                        write(tbl+'.json',rows)
                        if tbl=='requests' and rows: print('Last recorded request',rows[-1]['id'],rows[-1]['state'])
            except Exception as exc: info['database_error']=str(exc)
            if not target:
                try:
                    saved=next(suite.glob(f'*-campaign-{cid}/database-rows.json'))
                    raw=json.loads(json.loads(saved.read_text())['campaigns'][0]['metadata'])['system']['boot'].replace('-','').lower()
                    if re.fullmatch('[a-f0-9]{32}',raw): target=raw
                except Exception: pass
    info['campaign_boot']=target
    if not target:
        for i in (-1,-2,-3):
            boot=re.search(r'^\s*'+str(i)+r'\s+([0-9a-f]{32})',boots,re.M)
            if boot and journal('service-check'+str(i)+'.txt','-b',boot[1],'-n','2','_SYSTEMD_USER_UNIT=ollabench-quality.service').strip():
                target=boot[1];break
    b=target or '-1'
    info['journal_boot']=b
    print('Reading journal for boot',b)
    journal('kernel-tail.txt','-k','-b',b,'-o','short-monotonic','-n','240')
    pattern='(?i)(amdgpu|dpcd|AER:|PCIe Bus Error|DPC:|hardware error|mce:|EDAC|watchdog|panic|oops:|BUG:|lockup|thermal|overheat|out of memory|oom.kill|power failure|pstore|recovering journal|unclean|machine check)'
    for label,boot in [('incident',b),('current','0')]:
        journal(label+'-kernel.txt','-k','-b',boot,'-o','short-monotonic','--grep',pattern,'-n','350')
    journal('quality-service.txt','-b',b,'-o','short-monotonic','-n','120','_SYSTEMD_USER_UNIT=ollabench-quality.service')
    journal('ollama-tail.txt','-b',b,'-u','ollama.service','-o','short-monotonic','-n','60')
    journal('system-end.txt','-b',b,'-o','short-monotonic','-n','100','_PID=1','+','_COMM=systemd-shutdow','+','_SYSTEMD_UNIT=systemd-logind.service','+','_SYSTEMD_UNIT=systemd-oomd.service','+','_COMM=systemd-journal')
    journal('last-timestamps.txt','-b',b,'-n','12','-o','json','--output-fields=_COMM,_SYSTEMD_UNIT')
    run('pstore-inventory.txt',prefix+['/usr/bin/ls','-l','/sys/fs/pstore','/var/lib/systemd/pstore'])
    write('summary.json',info)
    archive=out.with_suffix('.tar.gz')
    with tarfile.open(archive,'x:gz') as f: f.add(out,arcname=out.name)
    with tarfile.open(archive) as f: assert any(n.endswith('/summary.json') for n in f.getnames())
    print('Archive:',archive)
    if not target: print('Boot could not be matched automatically. Used previous recorded Ubuntu boot.')
if __name__=='__main__': main()

#!/usr/bin/env python3
"""Ubuntu Ollama settings and a local Qwen chat client. Launch as the ordinary user."""
import argparse, http.client, json, os, shlex, subprocess, sys, time
from pathlib import Path

MODEL='qwen3.8:27b'
SETTINGS=dict(OLLAMA_CONTEXT_LENGTH='32768',OLLAMA_KV_CACHE_TYPE='q4_0',
    OLLAMA_KEEP_ALIVE='5m',OLLAMA_NUM_PARALLEL='1',OLLAMA_MAX_LOADED_MODELS='1',
    OLLAMA_HOST='127.0.0.1:11434',OLLAMA_NO_CLOUD='1')
DROP=Path('/etc/systemd/system/ollama.service.d/99-z-qwen-local.conf')
CONF='[Service]\n'+''.join(f'Environment="{k}={v}"\n' for k,v in SETTINGS.items())
GPU=Path('/sys/bus/pci/devices/0000:03:00.0')
UNIT=Path('/etc/systemd/system/qwen-radeon-272.service')
# Fixed root-owned unit, with no executable or config under a user's home directory.
CODE="""from pathlib import Path; g=Path('/sys/bus/pci/devices/0000:03:00.0'); read=lambda p:p.read_text().strip(); assert read(g/'vendor')=='0x1002' and read(g/'device')=='0x744c'; p,=g.glob('hwmon/*/power1_cap'); assert read(p.parent/'power1_cap_default')=='303000000' and read(p.parent/'power1_cap_min')=='272000000'; assert read(p) in ('303000000','272000000'); p.write_text('272000000'+chr(10)); assert read(p)=='272000000'"""
GPU_UNIT=f"""[Unit]
Description=Apply 272 W to the verified discrete Radeon
After=systemd-modules-load.service
Before=ollama.service
StartLimitIntervalSec=90
StartLimitBurst=10

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -c "{CODE}"
Restart=on-failure
RestartSec=4s
RemainAfterExit=true

[Install]
WantedBy=multi-user.target
"""
def sudo(*args,content=None):
    subprocess.run(['sudo',*map(str,args)],input=content,text=True,check=True)
def ctl(*args):sudo('/usr/bin/systemctl',*args)
def install(path,content):
    if path.is_symlink():raise RuntimeError('Refusing symbolic link '+str(path))
    if path.exists():
        if path.read_text()!=content:raise RuntimeError('Existing file differs. Preserved '+str(path))
        return False
    if not path.parent.exists():sudo('/usr/bin/mkdir','-p',path.parent)
    sudo('/usr/bin/bash','-c','set -Ce; umask 022; cat > "$1"','install-config',path,content=content)
    return True
def remove(path,content):
    if path.is_symlink() or path.read_text()!=content:raise RuntimeError('File changed. Preserved '+str(path))
    sudo('/usr/bin/rm','--',path)
def api(path,payload=None,timeout=4):
    conn=http.client.HTTPConnection('127.0.0.1',11434,timeout=timeout)
    try:
        conn.request('GET' if payload is None else 'POST','/api/'+path,
            body=None if payload is None else json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        r=conn.getresponse()
        if r.status!=200:raise RuntimeError(f'Ollama HTTP {r.status} '+r.read(400).decode(errors='replace'))
        return json.load(r)
    finally:conn.close()
def env():
    raw=subprocess.check_output(['/usr/bin/systemctl','show','ollama.service','-p','Environment','--value'],text=True)
    return {k:v for k,v in (item.split('=',1) for item in shlex.split(raw) if '=' in item) if k in SETTINGS}
def verify():
    e=env()
    if any(e.get(k)!=v for k,v in SETTINGS.items()):raise RuntimeError('Wrong service settings: '+str(e))
    for _ in range(25):
        try:version=api('version')['version'];break
        except (OSError,http.client.HTTPException):time.sleep(.6)
    else:raise RuntimeError('Local Ollama did not come back')
    if not any(t.get('name')==MODEL for t in api('tags')['models']):raise RuntimeError('Missing local '+MODEL)
    print('Verified local Ollama',version)
    print(json.dumps(e,indent=2))
    print('Current loaded models:',[r.get('name') for r in api('ps')['models']])
def idle():
    if api('ps')['models']:raise RuntimeError('A model is loaded. Close clients and wait until ollama ps is empty.')
    if any(Path('/run/systemd/system/ollama.service.d').glob('*benchmark*')) or Path('/run/systemd/system/ollama.service.d/zz-ollabench-8h.conf').exists():
        raise RuntimeError('Active benchmark override detected')
def settings(undo=False):
    idle()
    if undo:
        if not DROP.exists():return print('No added override.')
        remove(DROP,CONF);ctl('daemon-reload');ctl('restart','ollama.service')
        return print('Previous configuration active.',env())
    new=install(DROP,CONF)
    try:
        ctl('daemon-reload');ctl('restart','ollama.service');verify()
    except BaseException:
        if new:
            remove(DROP,CONF);ctl('daemon-reload');ctl('restart','ollama.service')
            print('Removed new override and restarted the previous service.')
        raise
def gpu(undo=False):
    if undo:
        if not UNIT.exists():return print('No added GPU unit.')
        if UNIT.read_text()!=GPU_UNIT:raise RuntimeError('Unexpected unit, keeping it unchanged')
        ctl('disable','--now',UNIT.name);remove(UNIT,GPU_UNIT);ctl('daemon-reload')
        return print('Automatic cap removed. Current cap stays until reboot.')
    idle()
    hw,=GPU.glob('hwmon/*/power1_cap')
    if (GPU/'vendor').read_text().strip()!='0x1002' or (GPU/'device').read_text().strip()!='0x744c':
        raise RuntimeError('Unexpected PCI device')
    if [(hw.parent/n).read_text().strip() for n in ('power1_cap_default','power1_cap_min')]!=['303000000','272000000'] or hw.read_text().strip() not in ('303000000','272000000'):
        raise RuntimeError('GPU cap range or current setting differs')
    new=install(UNIT,GPU_UNIT)
    try:
        ctl('daemon-reload');ctl('enable',UNIT.name);ctl('restart',UNIT.name)
        if hw.read_text().strip()!='272000000':raise RuntimeError('Failed to verify cap')
        print('272 W verified. Applies to all uses of this GPU during Ubuntu boots.')
    except BaseException:
        if new:
            ctl('disable','--now',UNIT.name);remove(UNIT,GPU_UNIT);ctl('daemon-reload')
        raise
def chat():
    verify()
    messages=[]
    print('Qwen medium · 32K · 8192 generation · /new clears history · /bye exits')
    while True:
        try:q=input('You > ').strip()
        except EOFError:return
        if q=='/bye':return
        if q=='/new':messages=[];continue
        if not q:continue
        turn=messages+[dict(role='user',content=q)]
        print('Waiting for the local model...',flush=True)
        d=api('chat',dict(model=MODEL,stream=False,think='medium',messages=turn,keep_alive='5m',
              options=dict(num_ctx=32768,temperature=0.3,num_predict=8192)),timeout=900)
        answer=d.get('message',{}).get('content','')
        print(answer)
        if not d.get('done') or d.get('done_reason')!='stop' or not answer.strip():
            print('Incomplete response. Turn excluded from history. Try a shorter prompt or /new.');continue
        messages=turn+[dict(role='assistant',content=answer)]
        if d.get('prompt_eval_count',0)+d.get('eval_count',0)>22000:
            print('Long history. Consider /new before continuing to avoid losing earlier context.')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    m=p.add_mutually_exclusive_group(required=True)
    for name in ['apply','undo','check','chat','gpu-boot','undo-gpu']:m.add_argument('--'+name,action='store_true')
    a=p.parse_args()
    if os.geteuid()==0:raise SystemExit('Run python3 without sudo. Only configuration steps request sudo.')
    try:
        if a.apply or a.undo:settings(a.undo)
        elif a.gpu_boot or a.undo_gpu:gpu(a.undo_gpu)
        elif a.check:verify()
        else:chat()
    except KeyboardInterrupt:sys.exit(130)
    except Exception as e:sys.exit(str(e))

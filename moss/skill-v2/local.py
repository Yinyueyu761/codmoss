import os,sys,json,uuid,time,contextlib,subprocess,hashlib,shutil,io
from pathlib import Path
V=Path(__file__).resolve().parent
R=V.parent
sys.path.insert(0,str(R/'scripts'))
import moss_bridge as b
import psutil
C=b.DEPLOY/'ComfyUI'
S=R/'runtime/service.json'
NORMAL=b.launch_command()
def read(p):return json.loads(Path(p).read_text('utf-8-sig'))
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def say(**d):print(json.dumps(d,ensure_ascii=False),flush=True)
def atomic(p,data):
    t=p.with_name(uuid.uuid4().hex+'.tmp');t.write_bytes(data);os.replace(t,p)
def env():
    return dict(TEMP=str(R/'runtime/temp'),TMP=str(R/'runtime/temp'),TMPDIR=str(R/'runtime/temp'),OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='2',PYTHONUTF8='1',PYTHONIOENCODING='utf-8',PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1',TORCH_HOME=str(R/'cache/torch'),XDG_CACHE_HOME=str(R/'cache'),MPLCONFIGDIR=str(R/'cache/matplotlib'))
@contextlib.contextmanager
def lock():
    import msvcrt
    with (V/'job.lock').open('a+b') as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise RuntimeError('另一个技能操作正在执行')
        try:yield
        finally:f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
def listeners(port):return [x for x in psutil.net_connections(kind='tcp') if x.status=='LISTEN' and x.laddr.port==port]
def owner():
    ls=listeners(8189);s=read(S) if S.exists() else {}
    p=None
    try:
        if s and psutil.pid_exists(s['pid']):
            q=psutil.Process(s['pid'])
            if s['command']==NORMAL and s['base_url']==b.BASE and Path(q.exe())==b.PYTHON and q.cmdline()==s['command']:p=q
    except psutil.NoSuchProcess:pass
    if ls and (not p or len(ls)!=1 or ls[0].pid!=p.pid or ls[0].laddr.ip!='127.0.0.1'):raise RuntimeError('8189 归属不明，不操作')
    return p,bool(ls)
def idle(q):return not q['queue_running'] and not q['queue_pending']
def personal():
    if not listeners(8188):return 'offline'
    from urllib.request import build_opener,ProxyHandler
    try:
        with build_opener(ProxyHandler({})).open('http://127.0.0.1:8188/queue',timeout=3) as f:return 'idle' if idle(json.load(f)) else 'busy'
    except Exception:return 'unknown'
def guard(p,check_personal=False):
    if owner()!=(p,True) or not idle(b.request('GET','/queue',timeout=5)):raise RuntimeError('独立服务变更或正在运行任务')
    if check_personal and personal() not in ('offline','idle'):raise RuntimeError('个人队列忙或状态未知，请稍后再试')
def ensure():
    if personal() not in ('offline','idle'):raise RuntimeError('个人队列忙或状态未知')
    p,online=owner()
    if not p:
        for sub in ('runtime/temp','runtime/base','runtime/user','runtime/input','runtime/output','logs','cache'):(R/sub).mkdir(exist_ok=True,parents=True)
        if S.exists():
            (R/'runtime/backups').mkdir(exist_ok=True)
            shutil.copy2(S,R/'runtime/backups'/('service-'+uuid.uuid4().hex+'.json'))
        os.environ.update(env())
        pid,log=b.start()
        p=psutil.Process(pid);say(starting=pid,log=log)
    for i in range(150):
        if not p.is_running():raise RuntimeError('启动失败 '+read(S)['log'])
        if owner()==(p,True):
            try:b.request('GET','/system_stats',timeout=3)
            except OSError:pass
            else:guard(p,True);return p
        time.sleep(2)
    raise TimeoutError('服务尚未就绪，未重复启动 '+read(S)['log'])
def gpu():return [dict(name=d['name'],freeMiB=d['vram_free']//1048576) for d in b.request('GET','/system_stats')['devices']]
def free(p):
    guard(p);b.request('POST','/free',data={'unload_models':True,'free_memory':True});time.sleep(2);say(release_requested=True,devices=gpu())
def manage(cmd):
    if cmd=='start':say(ready=ensure().pid);return
    p,up=owner()
    if cmd=='status':
        say(service='online' if up else 'starting' if p else 'offline',pid=p.pid if p else None,personal=personal(),idle=idle(b.request('GET','/queue')) if up else None,devices=gpu() if up else [],disk_free_GiB=shutil.disk_usage(R).free//2**30);return
    if not up:
        if p:raise RuntimeError('仍在启动，不操作')
        say(service='offline');return
    if cmd=='free':free(p);return
    if cmd!='stop':raise ValueError(cmd)
    guard(p);time.sleep(.5);guard(p);p.terminate();p.wait(15);say(stopped=p.pid,port_free=not listeners(8189))

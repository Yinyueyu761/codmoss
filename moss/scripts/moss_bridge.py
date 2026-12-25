"""Runtime helpers for the isolated ComfyUI bridge."""
import datetime, hashlib, json, mimetypes, os, subprocess, uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
configured = os.environ.get('CODMOSS_COMFYUI_ROOT')
if not configured or not Path(configured).is_absolute():
    raise RuntimeError('请先设置 CODMOSS_COMFYUI_ROOT 为 ComfyUI 整合包根目录的绝对路径')
DEPLOY = Path(configured).resolve()
PYTHON = DEPLOY / 'python_embeded/python.exe'
BASE = 'http://127.0.0.1:8189'
LOCAL = build_opener(ProxyHandler({}))

def save(path,data):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8'); os.replace(tmp,path)

def request(method,path,data=None,raw=None,headers=None,timeout=30):
    if data is not None: raw=json.dumps(data,ensure_ascii=False).encode('utf-8'); headers={'Content-Type':'application/json'}
    try:
        with LOCAL.open(Request(BASE+path,data=raw,headers=headers or {},method=method),timeout=timeout) as res:
            body=res.read(); return json.loads(body) if 'json' in res.headers.get('Content-Type','') else body
    except HTTPError as e:
        raise RuntimeError('HTTP '+str(e.code)+' '+e.read(16000).decode('utf-8','replace')) from e

def launch_command():
    core = DEPLOY / 'ComfyUI'
    cmd=[str(PYTHON),'-s','-B',str(core/'main.py'),'--listen','127.0.0.1','--port','8189','--base-directory',str(ROOT/'runtime/base'),'--models-directory',str(core/'models'),'--input-directory',str(ROOT/'runtime/input'),'--output-directory',str(ROOT/'runtime/output'),'--temp-directory',str(ROOT/'runtime/temp'),'--user-directory',str(ROOT/'runtime/user'),'--database-url','sqlite:///'+str(ROOT/'runtime/user/comfyui.db').replace('\\','/'),'--disable-auto-launch','--disable-all-custom-nodes','--whitelist-custom-nodes','ComfyUI-SnapRef-Moss','--offline','--log-stdout']
    return cmd

def start():
    cmd = launch_command()
    if not PYTHON.is_file() or not Path(cmd[3]).is_file():
        raise RuntimeError('CODMOSS_COMFYUI_ROOT 下找不到内置 Python 或 ComfyUI/main.py')
    snapref = ROOT / 'runtime/base/custom_nodes/ComfyUI-SnapRef-Moss'
    if not (snapref / '__init__.py').is_file() or snapref.is_symlink() or snapref.is_junction():
        raise RuntimeError('请按 README 将兼容的 SnapRef 节点副本放入独立 runtime/base/custom_nodes（不要使用链接）')
    env = dict(os.environ, SNAPREF_MOSS_NO_DOWNLOAD='1', HF_HOME=str(ROOT / 'cache/huggingface'))
    log = ROOT / 'logs' / ('server-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8] + '.log')
    with log.open('xb') as fh:
        p = subprocess.Popen(cmd, cwd=ROOT / 'runtime/base', env=env, stdin=subprocess.DEVNULL,
                             stdout=fh, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        save(ROOT / 'runtime/service.json', {'pid': p.pid, 'command': cmd, 'log': str(log), 'base_url': BASE})
    except OSError:
        p.terminate()
        raise
    return p.pid, str(log)

def upload(path):
    path=Path(path); boundary='moss'+uuid.uuid4().hex
    image=path.read_bytes(); mime=mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    safe='ref-'+hashlib.sha256(image).hexdigest()[:16]+path.suffix.lower()
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{safe}"\r\nContent-Type: {mime}\r\n\r\n'.encode()+image+f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\nfalse\r\n--{boundary}--\r\n'.encode())
    res=request('POST','/upload/image',raw=body,headers={'Content-Type':'multipart/form-data; boundary='+boundary})
    return '/'.join(x for x in [res.get('subfolder',''),res['name']] if x)

def validate(workflow,info):
    for node_id,n in workflow.items():
        if n['class_type'] not in info:raise ValueError('Missing node '+n['class_type'])
        schema=info[n['class_type']]['input']; required=schema.get('required',{}); allowed={**required,**schema.get('optional',{})}
        for key in required:
            if key not in n['inputs']:raise ValueError(f'Missing {node_id}.{key}')
        for key,value in n['inputs'].items():
            if key not in allowed:raise ValueError(f'Unknown input {node_id}.{key}')
            if isinstance(value,list) and len(value)==2 and isinstance(value[0],str) and value[0] in workflow:continue
            spec=allowed[key][0]
            if isinstance(spec,list) and value not in spec:raise ValueError(f'Unavailable value {node_id}.{key}={value}')

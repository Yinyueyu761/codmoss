import sys,argparse
from pathlib import Path
D=Path(__file__).resolve().parent
if len(sys.argv)==1 or sys.argv[1] in ('help','生图帮助','-h','--help'):
    print((D/'help.md').read_text('utf8'));sys.exit(0)
sys.path.insert(0,str(D))
from sources import *
import secrets
os.environ.update(env())
if sys.argv[1]!='search':os.environ['NO_PROXY']='127.0.0.1,localhost'
def graph(a,job,p):
    refs=a.ref;snap=bool(refs);long=a.steps==28
    if long:
        kind='pose28' if a.pose else 'snapref28'
        template='moss-snapref-28-api.json'
    else:
        kind='pose' if a.pose else 'snapref' if snap else 'text8'
        template='moss-snapref-api.json' if snap else 'moss-text-8steps-api.json'
    wf=read(R/'workflows'/template)
    sampler=wf['8' if snap else '19']['inputs']
    expected=dict(steps=a.steps,cfg=4 if long else 1,sampler_name='euler',scheduler='simple',denoise=1)
    if any(sampler.get(k)!=val for k,val in expected.items()):raise ValueError(f'不是指定 {a.steps} 步工作流')
    if long:
        links=(sampler.get('model'),wf['7']['inputs'].get('model'),wf['11']['inputs'].get('model'))
        if links!=(['7',0],['11',0],['1',0]) or any('8stepslora' in n['inputs'].get('lora_name','').lower() for n in wf.values()) or any(n['class_type']=='MOSSImageControl' for n in wf.values()):
            raise ValueError('28 步模板必须为 Base → SnapRef → SkipLayer，且不预加载控制或加速 LoRA')
    elif '8stepslora' not in wf['61']['inputs']['lora_name'].lower():raise ValueError('不是指定 8 步工作流')
    seed=a.seed if a.seed!=None else secrets.randbits(48);sampler.update(seed=seed)
    wf['4']['inputs']['text']=a.prompt;wf['6' if snap else '7']['inputs'].update(width=a.width,height=a.height)
    out='10' if snap else '23';wf[out]['inputs']['filename_prefix']='codex/'+job.name+'/'+kind
    for i,src in enumerate(refs,1):
        dst=job/f'input{i}.png';prepare(src,dst);guard(p,True);wf['11']['inputs']['reference_'+str(i)]=b.upload(dst)
    if a.pose:
        src=posepath(a.pose);depth=job/'depth.png';say(depth_input=str(src))
        with (job/'depth.log').open('wb') as f:
            proc=subprocess.run([str(b.PYTHON),'-s','-B','-X','utf8',str(V/'depth.py'),str(src),str(depth)],cwd=job,stdout=f,stderr=subprocess.STDOUT,timeout=300,creationflags=subprocess.CREATE_NO_WINDOW)
        if proc.returncode:raise RuntimeError('深度预处理失败 '+str(job/'depth.log'))
        guard(p,True)
        def node(t,**kw):return dict(class_type=t,inputs=kw)
        wf['80']=node('LoadImage',image=b.upload(depth));wf['81']=node('ImageScale',image=['80',0],width=a.width,height=a.height,upscale_method='bicubic',crop='disabled')
        wf['82']=node('LoraLoaderModelOnly',model=['1' if long else '61',0],lora_name='moss_image_color_depth_control.safetensors',strength_model=1.0)
        wf['11']['inputs']['model']=['82',0]
        wf['83']=node('MOSSImageControl',positive=['4',0],negative=['5',0],vae=['3',0],strength=1.,start_percent=0.,end_percent=.5,depth_map=['81',0]);sampler.update(positive=['83',0],negative=['83',1])
    b.save(job/'request.json',wf);b.validate(wf,b.request('GET','/object_info',timeout=60));return wf,out,kind,seed

def generate(a):
    if not a.prompt.strip() or any(n%16 or not 256<=n<=2048 for n in (a.width,a.height)):raise ValueError('需要提示词，尺寸 256–2048，16 的倍数')
    if a.pose_control=='off' and a.pose:raise ValueError('已指定关闭姿势控制，请去掉 --pose')
    if a.pose_control=='on' and not a.pose:raise ValueError('开启姿势控制需要 --pose（动作图或图库 ID）')
    if len(a.ref)>4 or (a.pose or a.steps==28) and not a.ref:raise ValueError('控姿及 28 步角色一致性需 1–4 张同一人物参考图')
    for src in a.ref:
        if not Path(src).is_file():raise FileNotFoundError(src)
    if a.pose:posepath(a.pose)
    if shutil.disk_usage(R).free<3*2**30:raise RuntimeError('D 盘剩余不足 3 GiB')
    p=ensure();guard(p,True);devices=gpu();say(devices=devices)
    if devices and devices[0]['freeMiB']<1600:
        free(p)
        if gpu()[0]['freeMiB']<1600:raise RuntimeError('显存不足，未接触个人服务')
    (R/'jobs').mkdir(exist_ok=True)
    job=R/'jobs'/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);job.mkdir();say(job=str(job));rec=dict(ok=False,job=str(job),references=a.ref,pose=a.pose,steps=a.steps,pose_control=bool(a.pose),base_url=b.BASE)
    try:
        wf,out,kind,seed=graph(a,job,p);rec.update(kind=kind,seed=seed);atomic(job/'prompt.txt',a.prompt.encode('utf8'));guard(p,True)
        pid=b.request('POST','/prompt',data=dict(prompt=wf,client_id='moss-skill-'+uuid.uuid4().hex))['prompt_id'];rec.update(prompt_id=pid);b.save(job/'receipt.json',rec);say(submitted=pid)
        for _ in range(800):
            if owner()!=(p,True):raise RuntimeError('服务已变更')
            e=b.request('GET','/history/'+pid).get(pid)
            if e:break
            time.sleep(3)
        else:raise TimeoutError('仍未完成，未取消，请按 prompt_id 查进度，勿重复提交')
        b.save(job/'history.json',e)
        if not e['status']['completed'] or e['status']['status_str']!='success':raise RuntimeError('生成失败，请查 history.json')
        image=e['outputs'][out]['images'][0]
        if image['type']!='output':raise RuntimeError('未找到正式输出')
        data=b.request('GET','/view?'+url.urlencode({k:image[k] for k in ('filename','type','subfolder')}));dst=job/'result.png';preview=job/'preview.jpg'
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            if im.size!=(a.width,a.height) or im.format!='PNG':raise RuntimeError('输出尺寸或格式错误')
            atomic(dst,data);im=im.convert('RGB');im.thumbnail((1024,1024))
            for q in (82,68,48,30):
                buf=io.BytesIO();im.save(buf,'JPEG',quality=q)
                if buf.tell()<490000:break
            if buf.tell()>=490000:raise ValueError('预览过大')
            atomic(preview,buf.getvalue())
        rec.update(ok=True,file=str(dst),preview=str(preview),sha256=sha(dst),size=[a.width,a.height]);say(**rec)
    except Exception as exc:rec['error']=str(exc);raise
    finally:b.save(job/'receipt.json',rec)
    if not a.keep:
        try:free(p)
        except Exception as err:say(release_warning=str(err))

def main():
    ap=argparse.ArgumentParser();sub=ap.add_subparsers(dest='cmd',required=True)
    for c in ('status','free','stop','start'):sub.add_parser(c)
    s=sub.add_parser('search');s.add_argument('--wildlife',action='store_true');g=s.add_mutually_exclusive_group(required=True);g.add_argument('--query');g.add_argument('--url');s.add_argument('--count',type=int,choices=[1,2,3],default=1)
    sub.add_parser('poses').add_argument('query');gen=sub.add_parser('generate');gen.add_argument('--prompt',required=True);gen.add_argument('--ref',action='append',default=[]);gen.add_argument('--pose');gen.add_argument('--pose-control',choices=('on','off'),help='explicit pose switch (default: on when --pose is provided)');gen.add_argument('--steps',type=int,choices=(8,28),default=8);gen.add_argument('--width',type=int,default=768);gen.add_argument('--height',type=int,default=768);gen.add_argument('--seed',type=int);gen.add_argument('--keep',action='store_true');a=ap.parse_args()
    if a.cmd=='poses':say(poses=[(x['id'],x['姿势名称'],x['角度']) for x in poses(a.query)[:15]]);return
    if a.cmd=='search':find(a.query,a.url,a.count,a.wildlife);return
    with (contextlib.nullcontext() if a.cmd=='status' else lock()):
        if a.cmd=='generate':generate(a)
        else:manage(a.cmd)
if __name__=='__main__':
    try:main()
    except Exception as e:say(ok=False,error=str(e)[:1500]);sys.exit(1)
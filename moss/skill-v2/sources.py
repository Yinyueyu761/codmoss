from local import *
import requests,ipaddress,socket,urllib.parse as url
from PIL import Image, ImageOps
G=C/'custom_nodes/comfyui-pose-gallery/library'
def poses(q):
    rows=read(G/'data/pose-zh.json');words=q.casefold().split()
    return [x for x in rows if all(w in x['检索'].casefold() for w in words)]
def posepath(q):
    if Path(q).is_file():return Path(q).resolve()
    for x in poses(q):
        if x['id']==q:
            p=(G/x['原图']).resolve(strict=True)
            if p.is_relative_to(G):return p
    raise ValueError('请选择姿势 ID 或本地图片')
def prepare(src,dst):
    with Image.open(src) as im:
        if im.format not in ('PNG','JPEG','WEBP') or im.width*im.height>25000000 or min(im.size)<96:raise ValueError('参考图格式或尺寸不支持')
        rgb=ImageOps.exif_transpose(im).convert('RGB');rgb.thumbnail((2048,2048));rgb.save(dst)
        rgb.thumbnail((768,768));rgb.save(dst.with_suffix('.jpg'),quality=78)
def get(u,images=True):
    limit=16*1024*1024 if images else 2*1024*1024
    for _ in range(4):
        a=url.urlsplit(u)
        if a.scheme!='https' or not a.hostname or a.username!=None or a.port not in (None,443) or '\\' in u:raise ValueError('只支持公网 HTTPS')
        for addr in socket.getaddrinfo(a.hostname,443):
            ip=ipaddress.ip_address(addr[4][0])
            if ip.is_global:continue
            hosts={'api.inaturalist.org','inaturalist-open-data.s3.amazonaws.com','static.inaturalist.org','en.wikipedia.org','api.openverse.org','images.openverse.org','upload.wikimedia.org','live.staticflickr.com','images.unsplash.com','images.pexels.com','cdn.openverse.org'}
            if not (a.hostname in hosts and (ip in ipaddress.ip_network('198.18.0.0/15') or ip in ipaddress.ip_network('2001:2::/48')) and requests.utils.get_environ_proxies(u).get('https')):raise ValueError('非公网地址')
        with requests.get(u,stream=True,allow_redirects=False,timeout=(7,18),headers={'User-Agent':'MossLocalReference/2.0 (desktop image reference search; local ComfyUI client)'}) as res:
            if res.is_redirect:u=url.urljoin(u,res.headers['Location']);continue
            res.raise_for_status();mime=res.headers.get('Content-Type','').split(';')[0].lower()
            if images and mime not in ('image/png','image/jpeg','image/webp'):raise ValueError(mime)
            data=bytearray()
            for buf in res.iter_content(65536):
                data.extend(buf)
                if len(data)>limit:raise ValueError('文件过大')
            return bytes(data),u
    raise ValueError('重定向过多')
def find(q,link,count,wildlife=False):
    (V/'references').mkdir(exist_ok=True)
    folder=V/'references'/uuid.uuid4().hex[:12];folder.mkdir();items=[];errors=[]
    if link:rows=[{'url':link}]
    else:
        def candidates():
            try:
                api='https://api.openverse.org/v1/images/?'+url.urlencode(dict(q=q,page_size=3,mature='false'))
                yield from json.loads(get(api,False)[0])['results']
            except Exception as e:errors.append(str(e)[:140])
            try:
                api='https://en.wikipedia.org/w/api.php?'+url.urlencode(dict(action='query',format='json',generator='search',gsrsearch=q,gsrlimit=5,prop='pageimages',piprop='original|thumbnail',pithumbsize=800))
                pages=json.loads(get(api,False)[0])['query']['pages']
                for x in sorted(pages.values(),key=lambda x:x['index']):
                    src=x.get('original',{}).get('source','');thumb=x.get('thumbnail',{}).get('source','')
                    if not src.startswith('https://upload.wikimedia.org/'):continue
                    file=url.urlsplit(src).path.split('/')[-1]
                    yield dict(url=thumb or src,thumbnail=src if thumb else None,foreign_landing_url='https://en.wikipedia.org/wiki/File:'+file)
            except Exception as e:errors.append(str(e)[:140])
        def nature():
            try:
                api='https://api.inaturalist.org/v1/taxa?'+url.urlencode(dict(q=q,per_page=2))
                seen=set()
                for taxon in json.loads(get(api,False)[0])['results']:
                    photo=taxon.get('default_photo') or {};src=photo.get('medium_url','')
                    if not src.startswith('https://inaturalist-open-data.s3.amazonaws.com/') or src in seen:continue
                    seen.add(src)
                    yield dict(url=src,creator=photo.get('attribution'),license_url=photo.get('license_code'),foreign_landing_url='https://www.inaturalist.org/photos/'+str(photo['id']))
            except Exception as e:errors.append(str(e)[:140])
        import itertools
        rows=itertools.chain(nature(),candidates()) if wildlife else candidates()
    for row in rows:
        if row.get('mature'):continue
        for u in (row.get('url'),row.get('thumbnail')):
            if not u:continue
            try:
                data,final=get(u);p=folder/f'ref{len(items)+1}.png';prepare(io.BytesIO(data),p)
                items.append(dict(path=str(p),preview=str(p.with_suffix('.jpg')),source=row.get('foreign_landing_url'),creator=row.get('creator'),license=row.get('license_url'),download=final,sha256=sha(p)));break
            except Exception as e:errors.append(str(e)[:140])
        if len(items)>=count:break
    b.save(folder/'sources.json',dict(query=q,items=items,errors=errors));say(sources=str(folder/'sources.json'),items=items)
    if not items:raise RuntimeError('未获得有效图片 '+str(errors[:2]))
"""A bounded, representation-locked HTTP range reader for one selected Bilibili video track."""
from concurrent.futures import ThreadPoolExecutor,as_completed
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request
import ctypes,hashlib,json,os,re,shutil,threading,time
from core import atomic_json

MIN_BYTES=64*1024**2
SPLIT_REMAINDER=32*1024**2
def cdn(url):
    if not isinstance(url,str) or '\\' in url or any(ord(c)<33 or ord(c)==127 for c in url):
        return False
    try:
        u=urlsplit(url)
        return (u.scheme=='https' and u.port in (None,443) and not u.username and not u.password
                and any((u.hostname or '').endswith('.'+d) for d in ('bilivideo.com','bilivideo.cn')))
    except ValueError:
        return False

class Changed(Exception):pass
class RouteRejected(Changed):pass

class TrustedRedirect(HTTPRedirectHandler):
    max_redirections=4
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not cdn(newurl):raise RouteRejected('视频跳转到了未核验的媒体地址')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def open_trusted(url,headers,timeout):
    if not cdn(url):raise RouteRejected('视频媒体地址未通过核验')
    safe={k:v for k,v in headers.items() if k.lower() in ('user-agent','referer','origin','range','if-range','accept-encoding')}
    with_error=build_opener(ProxyHandler({}),TrustedRedirect())
    r=with_error.open(Request(url,headers=safe),timeout=timeout)
    if not cdn(r.geturl()):
        r.close()
        raise RouteRejected('视频媒体地址未通过核验')
    return r

def capture_routes(ydl):
    """Keep only backup URLs supplied beside the exact selected DASH track."""
    routes={}
    ie=ydl.get_info_extractor('BiliBili')
    parse=ie.extract_formats
    def extract(play):
        result=parse(play)
        rows=((play or {}).get('dash') or {}).get('video') or []
        for row in rows:
            if not isinstance(row,dict):continue
            url=row.get('baseUrl') or row.get('base_url') or row.get('url')
            values=row.get('backupUrl') or row.get('backup_url') or []
            if not cdn(url) or not isinstance(values,list):continue
            k=(url,row.get('codecs'))
            if k not in routes:routes[k]=tuple(dict.fromkeys(a for a in values if cdn(a) and a!=url))[:3]
        return result
    ie.extract_formats=extract
    return routes

def apply_routes(info,routes):
    for track in info.get('formats') or []:
        urls=routes.get((track.get('url'),track.get('vcodec')))
        if urls:track['_bili_same_track_routes']=urls

def eligible(task,info):
    return (task.get('site')=='bilibili' and not task.get('rate_kib') and not task.get('cookiefile')
            and info.get('protocol')=='https' and cdn(info.get('url')) and info.get('acodec')=='none'
            and info.get('vcodec') not in (None,'none') and not any(info.get(k) for k in ('fragments','has_drm','is_live','available_at','requested_formats','request_data'))
            and (info.get('filesize') or info.get('filesize_approx') or 0)>=MIN_BYTES)

@contextmanager
def slot():
    if os.name!='nt':yield False;return
    from ctypes import wintypes
    k=ctypes.WinDLL('kernel32',use_last_error=True);make=k.CreateMutexW
    make.argtypes=[ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR];make.restype=wintypes.HANDLE
    close=k.CloseHandle;close.argtypes=[wintypes.HANDLE];release=k.ReleaseMutex;release.argtypes=[wintypes.HANDLE]
    ctypes.set_last_error(0);h=make(None,True,'Local\\HAN_Bili_Large_Video_Ranges_28');owner=bool(h) and ctypes.get_last_error()!=183
    try:yield owner
    finally:
        if owner:release(h)
        if h:close(h)

def transfer(path,open_range,on_progress,min_size=MIN_BYTES,buffer=256*1024,adaptive=False,route_key=None):
    """Return False only before accepting a representation; transport/access errors propagate."""
    path=Path(path)
    if path.exists() or Path(str(path)+'.part').exists():return False
    with open_range(0,0,None) as resp:
        tag=resp.headers.get('ETag','');m=re.fullmatch(r'bytes 0-0/(\d+)',resp.headers.get('Content-Range',''))
        if resp.status!=206 or not m or not re.fullmatch(r'"[^"\r\n]+"',tag) or resp.headers.get('Content-Encoding','identity').lower()!='identity':return False
        total=int(m[1])
        if total<min_size or resp.headers.get('Content-Length')!='1' or len(resp.read(2))!=1:return False
    rid=hashlib.sha256((f'{tag}:{total}'+(':'+route_key() if route_key else '')).encode()).hexdigest()
    folder=path.parent/(path.name+'.ranges')/rid
    folder.mkdir(parents=True,exist_ok=True)
    # Keep every byte of the starting single connection. Increase parallelism only
    # after two slow observation windows; do not oscillate between modes.
    prefix=folder/'prefix';plan=folder/'split.json'
    length=0
    if adaptive:
        length=prefix.stat().st_size if prefix.is_file() else 0
        if length>total:raise Changed('任务临时前缀长度异常')
        if plan.exists():
            if json.loads(plan.read_text(encoding='utf8'))!=length:raise Changed('分段断点与前缀不一致')
        elif length<total:
            at=length;start=mark=last=time.monotonic();previous=at;slow=0
            with open_range(at,total-1,tag) as r:
                if (r.status!=206 or r.headers.get('ETag')!=tag or r.headers.get('Content-Range')!=f'bytes {at}-{total-1}/{total}' or
                    r.headers.get('Content-Length')!=str(total-at) or r.headers.get('Content-Encoding','identity').lower()!='identity'):
                    raise Changed('源站文件或分段响应变化，已停止')
                with prefix.open('ab' if length else 'wb') as fp:
                    while at<total:
                        data=r.read(min(buffer,total-at))
                        if not data or len(data)>total-at:raise IOError('媒体未完整接收，已保留断点')
                        fp.write(data);at+=len(data);now=time.monotonic()
                        if now-last>=1:
                            on_progress('原码流直连',downloaded=at,total=total,speed=(at-length)/max(.001,now-start));last=now
                        if now-mark>=2:
                            speed=(at-previous)/(now-mark)
                            slow=slow+1 if speed<12*1024**2 else 0;mark=now;previous=at
                            if slow>=2 and total-at>=SPLIT_REMAINDER and shutil.disk_usage(folder).free>=total+(total-at)+64*1024**2:break
                    fp.flush();os.fsync(fp.fileno())
                if at==total and r.read(1):raise Changed('媒体长度与服务器声明不符')
            length=at
            if length<total:
                atomic_json(plan,length)
                on_progress('单连接持续偏慢，启用原码流分段传输',downloaded=length,total=total)
        if length==total:
            if not prefix.is_file() or path.exists():raise Changed('轨道目标或断点异常')
            os.rename(prefix,path);return True
    parts=[(length+(total-length)*i//3,length+(total-length)*(i+1)//3) for i in range(3)]
    files=[folder/str(i) for i in range(3)]
    received=[f.stat().st_size if f.is_file() else 0 for f in files]
    # Completed ranges get cryptographic local receipts; unknown/incomplete ranges resume under If-Range.
    def digest(f):
        with f.open('rb') as h:return hashlib.file_digest(h,'sha256').hexdigest()
    for i,(lo,hi) in enumerate(parts):
        if not received[i]:continue
        f=files[i];receipt=f.with_suffix('.json')
        if received[i]>hi-lo or (received[i]==hi-lo and (not receipt.is_file() or receipt.read_text(encoding='utf8').strip()!=json.dumps(digest(f)))):
            f.unlink();receipt.unlink(missing_ok=True);received[i]=0
    start=last=time.monotonic();initial=sum(received);halt=threading.Event();lock=threading.Lock();errors=[]
    def notify(force=False):
        nonlocal last
        stamp=time.monotonic()
        if force or stamp-last>=1:
            n=sum(received);on_progress('原码流分段传输',downloaded=length+n,total=total,speed=(n-initial)/max(stamp-start,.001));last=stamp
    def fetch(i):
        lo,hi=parts[i];pos=lo+received[i];f=files[i]
        if pos==hi:return
        try:
            if halt.is_set():return
            with open_range(pos,hi-1,tag) as r:
                if (r.status!=206 or r.headers.get('ETag')!=tag or r.headers.get('Content-Range')!=f'bytes {pos}-{hi-1}/{total}' or
                    r.headers.get('Content-Length')!=str(hi-pos) or r.headers.get('Content-Encoding','identity').lower()!='identity'):
                    raise Changed('源站文件或分段响应变化，已停止拼接')
                with f.open('ab' if pos>lo else 'wb') as fp:
                    while pos<hi:
                        if halt.is_set():return
                        block=r.read(min(buffer,hi-pos))
                        if not block:raise IOError('分段未完整接收，已保留断点')
                        if len(block)>hi-pos:raise Changed('源站分段长度不一致')
                        fp.write(block);pos+=len(block)
                        with lock:received[i]+=len(block);notify()
                    if r.read(1):raise Changed('源站分段长度不一致')
                    fp.flush();os.fsync(fp.fileno())
            atomic_json(f.with_suffix('.json'),digest(f))
        except BaseException as exc:
            with lock:errors.append(exc);halt.set()
            raise
    with ThreadPoolExecutor(max_workers=3) as pool:
        fut=[pool.submit(fetch,i) for i in range(3)]
        for job in as_completed(fut):
            try:job.result()
            except BaseException:halt.set()
    if errors:
        raise next((e for e in errors if getattr(e,'status',None) in (401,403,412,429)),errors[0])
    with lock:notify(True)
    assembled=folder/'joined.tmp'
    with assembled.open('wb') as dest:
        if length:
            if prefix.stat().st_size!=length:raise Changed('临时前缀长度异常')
            with prefix.open('rb') as src:shutil.copyfileobj(src,dest,2*1024**2)
        for i,f in enumerate(files):
            if f.stat().st_size!=parts[i][1]-parts[i][0]:raise IOError('分段大小不完整，未输出')
            check=hashlib.sha256()
            with f.open('rb') as src:
                while block:=src.read(2*1024**2):check.update(block);dest.write(block)
            if json.loads(f.with_suffix('.json').read_text(encoding='utf8'))!=check.hexdigest():raise IOError('临时分段校验不一致，未输出')
        dest.flush();os.fsync(dest.fileno())
    if assembled.stat().st_size!=total:raise IOError('拼接长度错误')
    if path.exists():raise FileExistsError('轨道输出已存在')
    os.rename(assembled,path)
    for f in files:
        f.unlink(missing_ok=True);f.with_suffix('.json').unlink(missing_ok=True)
    prefix.unlink(missing_ok=True);plan.unlink(missing_ok=True)
    return True

def attach(ydl,task,progress):
    original=ydl.dl
    def dl(name,info,*args,**kwargs):
        if name!='-' and eligible(task,info) and ydl.params.get('proxy')=='' and not ydl.params.get('ratelimit'):
            with slot() as owned:
                if owned:
                    main=info['url']
                    choices=tuple(dict.fromkeys((main,*(a for a in (info.get('_bili_same_track_routes') or ()) if cdn(a)))))[:4]
                    headers={**(info.get('http_headers') or {}),'Accept-Encoding':'identity'}
                    timeout=ydl.params.get('socket_timeout') or 25
                    chosen=None
                    final_host=None
                    rejected=False
                    def get(lo,hi,tag):
                        nonlocal chosen, final_host, rejected
                        req={**headers,'Range':f'bytes={lo}-{hi}',**({'If-Range':tag} if tag else {})}
                        if chosen is not None:
                            r=open_trusted(chosen,req,timeout)
                            if urlsplit(r.geturl()).hostname!=final_host:
                                r.close()
                                raise RouteRejected('媒体线路在下载途中变化，已保留断点，未拼接')
                            return r
                        for url in choices:
                            try:r=open_trusted(url,req,timeout)
                            except RouteRejected:
                                rejected=True
                                continue
                            chosen=url
                            final_host=urlsplit(r.geturl()).hostname
                            if chosen!=main:progress('主线路不受信任，已改用 B 站提供的同轨备用线路')
                            return r
                        raise RouteRejected('B 站媒体跳转地址未通过核验，且无可用的可信备用线路')
                    if transfer(name,get,progress,adaptive=True,route_key=lambda:urlsplit(chosen).hostname+':'+final_host):return True,True
                    if rejected:raise RouteRejected('B 站同轨备用线路未通过分段完整性核验')
        return original(name,info,*args,**kwargs)
    ydl.dl=dl

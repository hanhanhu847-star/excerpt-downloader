"""One isolated process per media task. Never reads/decrypts Chrome databases."""
from __future__ import annotations
import copy, errno, hashlib, json, logging, os, re, secrets, shutil, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree
from core import (DEFAULT_QUALITY,quality_plan,quality_warnings,audio_best,metric,num,safe_name,date_name,sha256,atomic_json,
                  VIDEO_EXT,IMAGE_EXT,FOLDERS,clean_text,classify)

from common import archive_root

TASK = None
RESULT = {'files': [], 'warnings': [], 'failures': [], 'complete': False, 'partial': False}

def emit(message, **kw):
    print(json.dumps({'message': str(message), **kw}, ensure_ascii=False), flush=True)

def redact(message):
    return re.sub(r'https?://\S+','[媒体/网页地址]',str(message))

def warn(s):
    s=redact(s)
    if str(s) not in RESULT['warnings']: RESULT['warnings'].append(str(s))
    emit(s)

def failure(message, error):
    message=redact(message); error=redact(error)
    item={'media':message,'error':error}
    RESULT['failures'].append(item)
    emit(str(message)+'失败：'+str(error))

class Log:
    def debug(self,s):
        if not str(s).startswith('[debug]'): emit(redact(s))
    def warning(self,s): warn(s)
    def error(self,s): emit(redact(s))

def binary(tool, app=None):
    if app is None: app=(TASK or {}).get('app')
    if app is None: app=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent
    tools=Path(app)/'tools'
    p=tools/(tool+'.exe' if os.name=='nt' else tool)
    path=str(p) if p.exists() else shutil.which(tool)
    if not path: raise RuntimeError(f'缺少{tool}。先运行 Start.cmd 完成依赖检查。')
    return path

def probe(p, ffprobe=None):
    r=subprocess.run([str(ffprobe or binary('ffprobe')),'-v','error','-show_streams','-show_format','-of','json',str(p)],
                     capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90,
                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if r.returncode: raise RuntimeError('FFprobe不能识别已下载文件；未报告成功')
    d=json.loads(r.stdout); v=next((s for s in d.get('streams',[]) if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    if not v: raise RuntimeError('文件没有有效视频流')
    duration=num(d.get('format',{}).get('duration') or v.get('duration'))
    if duration<=0: raise RuntimeError('文件时长无法验证')
    if not num(v.get('width')) or not num(v.get('height')): raise RuntimeError('视频分辨率无法验证')
    return {'width':v.get('width'), 'height':v.get('height'), 'fps':num(v.get('avg_frame_rate')) or num(v.get('r_frame_rate')),
            'fps_rational':v.get('avg_frame_rate'), 'codec':v.get('codec_name'),
            'duration':duration, 'has_audio':any(s.get('codec_type')=='audio' for s in d.get('streams',[])),
            'container_stream_check':True, 'full_decode_check':False}

def inspect_file(p, ffprobe=None):
    """Reusable local verification for the authenticated browser file bridge."""
    p=Path(p)
    if p.suffix.lower() in VIDEO_EXT:
        actual=probe(p,ffprobe)
    elif p.suffix.lower() in IMAGE_EXT:
        from PIL import Image
        with Image.open(p) as im:
            actual={'width':im.width,'height':im.height,'format':im.format}
            im.verify()
    else: raise ValueError('不是受支持的媒体文件')
    return {'bytes':p.stat().st_size,'sha256':sha256(p),'actual':actual}

def store_file(p,root,base,ident,digest,*,bili_title=None):
    """Reserve names across worker processes and support another destination drive."""
    suffix=p.suffix
    for collision in range(10000):
        tail='' if collision==0 else '_'+safe_name(ident,30)+(f'_{collision}' if collision>1 else '')
        if bili_title is not None:
            from bili_names import bili_video_stem
            number='' if collision==0 else f'_{collision+1:02d}'
            dst=root/(bili_video_stem(bili_title,TASK['url'],root,suffix+'.archive.json',number)+suffix)
        else:dst=root/(base+tail+suffix)
        if dst.exists():
            if sha256(dst)==digest:
                p.unlink(); return dst
            continue
        try:
            with dst.open('xb'): pass
        except FileExistsError: continue
        try:
            try: os.replace(p,dst)
            except OSError as error:
                if error.errno!=errno.EXDEV and getattr(error,'winerror',None)!=17: raise
                stage=dst.with_name('.HAN-'+secrets.token_hex(12)+'.part')
                try:
                    with p.open('rb') as source,stage.open('xb') as target:
                        shutil.copyfileobj(source,target,4*1024*1024)
                        target.flush(); os.fsync(target.fileno())
                    if sha256(stage)!=digest: raise RuntimeError('跨盘复制校验失败；保留任务临时文件')
                    os.replace(stage,dst); p.unlink()
                finally:
                    if stage.exists(): stage.unlink()
            return dst
        except Exception:
            if dst.exists() and dst.stat().st_size==0: dst.unlink()
            raise
    raise RuntimeError('同名文件过多，无法找到安全的新文件名')

def verify_vidara_fps(p, actual, expected_fps, expected_duration):
    if not (TASK.get('vidara') and expected_duration and actual.get('fps')
            and actual.get('has_audio') and actual['fps'] > 0):
        raise RuntimeError('成品平均帧率低于选定流；需检查可变帧率，未冒充最高帧率完成')
    emit(f"Vidara 清单标注 {expected_fps:g} 帧，实测 {actual['fps']:.3f} 帧，正在完整解码核验")
    check = subprocess.run([str(binary('ffmpeg')), '-nostdin', '-v', 'error', '-xerror',
                            '-i', str(p), '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           timeout=max(300, expected_duration),
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if check.returncode or check.stderr.strip():
        raise RuntimeError('Vidara 文件解码有错误，已保留临时文件，未报告成功')
    actual['full_decode_check'] = True
    warn(f"Vidara 标注 {expected_fps:g} 帧，实际 {actual['fps']:.3f} 帧，时长及音视频解码核验通过")


def commit(p: Path, title, author, date, ident, num_index='', suffix='', selected=None, require_audio=False):
    site=TASK['site']; root=archive_root(TASK)
    title=str(title or ident); author=str(author or '作者未获取')
    clean_title,_=clean_text(title); clean_author,_=clean_text(author)
    if site in ('x','instagram'): root=root/safe_name((TASK.get('instagram_account') or clean_author) if site=='instagram' else clean_author,25)/('图片' if p.suffix.lower() in IMAGE_EXT else '视频')
    root.mkdir(parents=True,exist_ok=True)
    base=f'{safe_name(clean_title,40)} - {safe_name(clean_author,22)} - {date}' if site in ('bilibili','youtube','direct') else f'{safe_name(clean_author,32)}_{date}'
    if TASK.get('vidara'):base=f'{date} - {safe_name(clean_title,40)} - Vidara'
    elif site=='instagram':base=f'{date}_{num_index+"_" if num_index else ""}{safe_name(clean_author,32)}'
    elif num_index: base=f'{num_index}_'+base
    # Leave room for a collision suffix and .archive.json without Windows policy changes.
    base=safe_name(base,max(12,238-len(str(root))-len(p.suffix)-59))
    verified=inspect_file(p); actual=verified['actual']
    if p.suffix.lower() in VIDEO_EXT:
        if selected:
            expected_duration=num(selected.get('expected_duration'))
            if expected_duration and abs(actual['duration']-expected_duration)>2:
                raise RuntimeError('成品与播放清单时长不符，已保留临时文件，请检查分片完整性')
            expected_w,expected_h=num(selected.get('width')),num(selected.get('height'))
            if expected_w and expected_h and (actual['width']<expected_w or actual['height']<expected_h):
                raise RuntimeError('成品分辨率低于选定视频流，文件保留在任务临时目录')
            expected_fps=num(selected.get('fps'))
            if expected_fps and actual['fps']+max(.15,expected_fps*.01)<expected_fps:
                verify_vidara_fps(p, actual, expected_fps, expected_duration)
        if require_audio and not actual['has_audio']: raise RuntimeError('合并后缺少所选音轨')
    if p.suffix.lower() in VIDEO_EXT and actual.get('fps'):
        fps_label=f'{actual["fps"]:.3f}'.rstrip('0').rstrip('.')
        base+=f'（{fps_label}帧）'
    digest=verified['sha256']
    if site=='bilibili' and p.suffix.lower() in VIDEO_EXT:
        dst=store_file(p,root,base,ident,digest,bili_title=title)
    else:dst=store_file(p,root,base,ident,digest)
    record={'path':str(dst),'bytes':dst.stat().st_size,'sha256':digest,'actual':actual,
            'destination_root':str(Path(TASK['root']).resolve()),
            'source':TASK['url'], 'source_title':title,'display_title':clean_title,'author':author,
            'published_date':date,'stored_filename':dst.name,'download_temporary_filename':p.name,
            'source_original_filename':None,
            'image_policy':'网站提供的原图优先；未抹除已烧入的水印；未对图片重编码',
            'selected':{k:selected.get(k) for k in ('format_id','width','height','fps','vcodec','tbr')} if selected else None}
    atomic_json(dst.with_suffix(dst.suffix+'.archive.json'),record)
    if not any(f['path']==record['path'] for f in RESULT['files']): RESULT['files'].append(record)
    emit('已落盘并校验', file=record)
    return record

def restored(work, selected=None):
    """A retry reuses only the exact previously verified bytes for this source."""
    checkpoint=Path(work)/'committed.json'
    try:
        record=json.loads(checkpoint.read_text(encoding='utf-8')); p=Path(record['path'])
        if record['source']!=TASK['url'] or not p.is_file(): return False
        if not p.resolve().is_relative_to(archive_root(TASK).resolve()):return False
        if p.stat().st_size!=record['bytes'] or sha256(p)!=record['sha256']: return False
        if selected and any((record.get('selected') or {}).get(k)!=selected.get(k) for k in ('format_id','width','height','fps','vcodec')): return False
        if not any(f['path']==record['path'] for f in RESULT['files']): RESULT['files'].append(record)
        emit('复用之前已校验的文件',file=record)
        return True
    except (OSError,KeyError,TypeError,ValueError): return False

def opts(work: Path):
    import yt_dlp
    o={'quiet':True,'logger':Log(),'no_warnings':False,'noplaylist':True,
       'retries':3,'fragment_retries':3,'socket_timeout':25,'concurrent_fragment_downloads':4,
       'skip_unavailable_fragments':False,'continuedl':True,'overwrites':False,
       'format_sort':['res','fps','quality','vbr','abr'],'format_sort_force':True,
       'writesubtitles':False,'writeautomaticsub':False,'writecomments':False,
       'writethumbnail':False,'writeinfojson':False,'cachedir':str(Path(TASK['app'])/'runtime'/'ytcache'),
       'ffmpeg_location':str(Path(binary('ffmpeg')).parent),
       'outtmpl':str(work/'media.%(ext)s'), 'merge_output_format':'mp4/mkv',
       'progress_hooks':[progress]}
    if TASK.get('cookiefile'): o['cookiefile']=TASK['cookiefile']
    if TASK.get('site')=='bilibili':o['proxy']=''
    elif TASK.get('proxy'):o['proxy']=TASK['proxy']
    return o

_last=0

def progress(d):
    global _last
    if time.monotonic()-_last<1 and d.get('status')=='downloading': return
    _last=time.monotonic()
    emit('下载中' if d.get('status')=='downloading' else '媒体传输完成，等待合并和校验',
         downloaded=d.get('downloaded_bytes'),total=d.get('total_bytes') or d.get('total_bytes_estimate'),speed=d.get('speed'))

def save_info(info, title=None, author=None, date=None, serial=''):
    fs=info.get('formats') or ([info] if info.get('url') else [])
    selected=quality_plan(fs,TASK.get('quality',DEFAULT_QUALITY)); audio=audio_best(fs)
    for message in quality_warnings(fs): warn(message)
    if len(selected)>1: warn('最高分辨率和最高帧率不是同一流：分别保存两个版本，未补帧或放大')
    for i,v in enumerate(selected):
        extlabel=('分辨率最高' if i==0 else '帧率最高') if len(selected)>1 else ''
        try: save_format(info,v,audio,title,author,date,serial,extlabel)
        except Exception as e:
            failure(f'视频 {serial or info.get("id","media")} {extlabel}',e)
            if TASK.get('site')=='bilibili' and re.search(r'(?i)HTTP(?: Error)?[ :]+(?:401|403|412|429)\b',str(e)):break

def save_format(info,v,audio,title,author,date,serial,extlabel):
    import yt_dlp
    format_key=hashlib.sha256(str(v['format_id']).encode('utf-8')).hexdigest()[:12]
    work=Path(TASK['work'])/f'v_{safe_name(str(info.get("id","video")),35)}_{serial}_{format_key}'
    work.mkdir(parents=True,exist_ok=True)
    if restored(work,v): return
    needs_audio=v.get('acodec') in (None,'none') and audio is not None
    if v.get('acodec') in (None,'none') and audio is None:
        warn('该视频未暴露可下载音轨；成品记录音轨情况')
    fmt=str(v['format_id'])+('+'+str(audio['format_id']) if needs_audio else '')
    o=opts(work); o['format']=fmt
    # Format IDs may repeat across extractors: restrict to the selected objects.
    data=copy.deepcopy(info)
    for k in ['requested_formats','requested_downloads','format','format_id','url','ext','protocol','filepath','_filename','__postprocessors']:
        data.pop(k,None)
    data['formats']=[v]+([audio] if needs_audio else [])
    data['title']=title or info.get('title') or info.get('id','未获取标题')
    data['id']=str(info.get('id','media'))
    emit(f'选定 {num(v.get("width")):g}×{num(v.get("height")):g} / {num(v.get("fps")):g} fps；保持原码流')
    with yt_dlp.YoutubeDL(o) as ydl:
        if TASK.get('site')=='bilibili' and not TASK.get('rate_kib'):
            from bili_ranges import attach
            attach(ydl,TASK,emit)
        ydl.process_ie_result(data,download=True)
    files=[f for f in work.iterdir() if f.suffix.lower() in VIDEO_EXT and f.is_file()]
    final=[f for f in files if not re.search(r'\.f[^.]+\.',f.name)]
    if not final: raise RuntimeError('下载器退出，但没有找到合并后的成品')
    p=max(final,key=lambda f:f.stat().st_mtime)
    record=commit(p,data['title'],author or info.get('uploader') or info.get('channel'),
        info.get('post_date_label') if TASK.get('vidara') else date_name(date or info.get('timestamp') or info.get('upload_date')),info.get('id','media'),
        serial,extlabel,v,TASK.get('vidara') or needs_audio or v.get('acodec') not in (None,'none'))
    atomic_json(work/'committed.json',record)

def video_page():
    import yt_dlp
    work=Path(TASK['work']); o=opts(work)
    from bili_ranges import capture_routes,apply_routes
    with yt_dlp.YoutubeDL(o) as ydl:
        routes=capture_routes(ydl) if not TASK.get('cookiefile') and not TASK.get('rate_kib') else {}
        info=ydl.extract_info(TASK['url'],download=False)
    if not info: raise RuntimeError('没有提取到视频')
    if info.get('is_live'): raise RuntimeError('本版不自动录制直播，请使用已发布视频')
    if info.get('_type')=='playlist' or 'entries' in info:
        entries=[x for x in info.get('entries',[]) if x]
        if len(entries)!=1: raise RuntimeError('当前链接返回多个分P/视频，请打开具体分P链接后保存；不会擅自下载整个合集')
        info=entries[0]
    if routes:apply_routes(info,routes)
    save_info(info)

def gallery_page():
    """Use the maintained site's extractor; our code owns naming and final verification.
    Does not select an entire account, followers, likes, Stories, or private chats.
    """
    import gallery_dl.config as config
    from gallery_dl.job import Job
    from PIL import Image
    import yt_dlp
    category='twitter' if TASK['site']=='x' else 'instagram'
    base=('extractor',category)
    config.set(base,'retries',2); config.set(base,'timeout',25)
    config.set(base,'sleep-request',1.2 if category=='twitter' else 2.0)
    config.set(base,'quoted',False); config.set(base,'conversations',False)
    config.set(base,'retweets','original'); config.set(base,'ratelimit','abort')
    config.set(base,'videos','ytdl' if category=='twitter' else 'dash')
    config.set(base,'size',['orig','4096x4096','large','medium','small'])
    config.set(base,'cookies',TASK.get('cookiefile') or None)
    config.set(base,'proxy',TASK.get('proxy') or None)
    config.set(('extractor',),'user-agent',TASK.get('user_agent') or 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36')
    records=[]; seen_ytdl=set()
    class Capture(Job):
        def handle_directory(self,k): self.current=dict(k)
        def handle_url(self,url,k):
            if url.startswith('ytdl:') and not k.get('_ytdl_manifest'):
                # Twitter emits the same post once per video; yt-dlp returns all of them.
                if url in seen_ytdl: return
                seen_ytdl.add(url)
            if len(records)>=500: raise RuntimeError('单帖媒体数量超出保护上限')
            records.append((url,{**getattr(self,'current',{}),**k}))
        def handle_queue(self,url,k):
            # Avoid crawling arbitrary profiles, conversations or accounts.
            raise RuntimeError('提取器返回了嵌套页面，请改用该帖的原始链接')
    class GalleryLog(logging.Handler):
        def emit(self,record):
            message=record.getMessage()
            warn('站点提取器：'+message)
            if 'media unavailable' in message.lower() or 'error while extracting media' in message.lower():
                failure('帖子媒体采集',message)
    handler=GalleryLog(logging.WARNING); logger=logging.getLogger(category); logger.addHandler(handler)
    try:
        j=Capture(TASK['url']); code=j.run()
    finally: logger.removeHandler(handler)
    if code:
        failure('帖子采集','站点提取器拒绝了请求；检查 Cookie、登录验证或限流。错误码 '+str(code))
    if not records: raise RuntimeError('提取器没有返回媒体，未报告下载成功')
    for index,(url,k) in enumerate(records,1):
        try: save_gallery_record(j,index,url,k,len(records))
        except Exception as e: failure(f'帖子媒体 {index}',e)

def allowed_media_url(url):
    u=urlsplit(url); h=(u.hostname or '').lower()
    return u.scheme=='https' and not u.username and not u.password and u.port in (None,443) and any(h==d or h.endswith('.'+d) for d in ('twimg.com','cdninstagram.com','fbcdn.net','instagram.com'))

def resolve_b23(url):
    from common import session as make_session
    from urllib.parse import urljoin
    with make_session('bilibili',url) as session:
        for _ in range(6):
            host=(urlsplit(url).hostname or '').lower()
            if host!='b23.tv':
                site,canonical=classify(url)
                if site!='bilibili' or (urlsplit(canonical).hostname or '')=='b23.tv': raise ValueError('短链接没有指向B站视频')
                return canonical
            with session.get(url,stream=True,allow_redirects=False,timeout=25) as response:
                response.raise_for_status()
                if response.status_code not in (301,302,303,307,308) or not response.headers.get('Location'):
                    raise ValueError('短链接没有返回可验证的跳转，请粘贴完整B站视频链接')
                url=urljoin(url,response.headers['Location'])
                # Validate before the next HTTP request, including any intermediate host.
                site,canonical=classify(url)
                if site!='bilibili': raise ValueError('短链接指向了不受支持的页面')
                url=canonical
    raise ValueError('B站短链接跳转过多，请粘贴完整视频链接')

def download_direct(session,url,temp,retries=3,progress=None):
    """Resume source bytes only after validating Range and representation validators."""
    if not allowed_media_url(url): raise RuntimeError('媒体地址不在已允许的站点图片域名中')
    notify=progress or emit
    temp=Path(temp); meta_path=temp.with_name(temp.name+'.resume.json')
    source=hashlib.sha256(url.encode('utf-8')).hexdigest()
    previous={}
    try: previous=json.loads(meta_path.read_text(encoding='utf-8'))
    except (OSError,ValueError): pass
    if previous.get('source_sha256')!=source:
        # A renewed signed URL may describe a different representation: restart safely.
        if temp.exists(): temp.write_bytes(b'')
        previous={}
    restart=False
    for attempt in range(retries):
        if restart: previous={}
        offset=temp.stat().st_size if temp.exists() and not restart else 0
        headers={'Accept-Encoding':'identity'}
        if offset:
            headers['Range']=f'bytes={offset}-'
            etag=previous.get('etag')
            validator=(etag if etag and not etag.startswith('W/') else None) or previous.get('last_modified')
            if validator: headers['If-Range']=validator
        try:
            response=session.get(url,stream=True,timeout=30,headers=headers)
            if response.status_code==416 and offset:
                response.close()
                response=session.get(url,stream=True,timeout=30,headers={'Accept-Encoding':'identity'})
                offset=0
            with response as r:
                r.raise_for_status()
                if not allowed_media_url(getattr(r,'url',None) or url): raise RuntimeError('重定向后的媒体地址不在站点媒体域名中')
                if 'text/html' in r.headers.get('Content-Type','').lower(): raise RuntimeError('返回了网页，不是媒体')
                if r.headers.get('Content-Encoding','identity').lower() not in ('','identity'): raise RuntimeError('媒体响应被压缩，不能安全比较原始字节偏移')
                length=int(r.headers.get('Content-Length') or 0)
                total=length; append=False
                if r.status_code==206:
                    match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',r.headers.get('Content-Range',''))
                    if not match: raise RuntimeError('分块响应缺少有效 Content-Range；拒绝错位拼接')
                    start,end,total=map(int,match.groups())
                    if start!=offset or end<start or end>=total or (length and length!=end-start+1):
                        raise RuntimeError('媒体分块偏移或长度不匹配；拒绝错位拼接')
                    if previous.get('total') and total!=previous['total']:
                        restart=True
                        raise RuntimeError('媒体总长度变化；需要从头重试')
                    for old_key,new_key in (('etag','ETag'),('last_modified','Last-Modified')):
                        if previous.get(old_key) and r.headers.get(new_key) and previous[old_key]!=r.headers[new_key]:
                            restart=True
                            raise RuntimeError('媒体已改变；拒绝拼接两个版本')
                    append=bool(offset)
                elif r.status_code!=200: raise RuntimeError('媒体服务器返回了非完整/分块响应')
                if not append: offset=0
                previous={'source_sha256':source,'etag':r.headers.get('ETag'),'last_modified':r.headers.get('Last-Modified'),'total':total}
                restart=False
                atomic_json(meta_path,previous)
                count=0
                started=time.monotonic();last_progress=0
                with temp.open('ab' if append else 'wb') as w:
                    for b in r.iter_content(1024*1024):
                        if b:
                            w.write(b); count+=len(b)
                            stamp=time.monotonic()
                            if stamp-last_progress>=1:
                                notify('媒体下载中',downloaded=offset+count,total=total or None,speed=count/max(stamp-started,.001));last_progress=stamp
                if not count or (length and count!=length) or (total and temp.stat().st_size!=total):
                    raise RuntimeError('媒体字节长度不完整，保留已传输字节以续传')
                notify('媒体传输完成，正在核验',downloaded=offset+count,total=total or None,speed=count/max(time.monotonic()-started,.001))
                return temp
        except Exception as error:
            status=getattr(getattr(error,'response',None),'status_code',None)
            if status and 400<=status<500 and status!=408: raise
            if attempt+1>=retries: raise
            time.sleep(min(attempt+1,2))

def save_gallery_record(j,index,url,k,total):
    from PIL import Image
    import yt_dlp
    category='twitter' if TASK['site']=='x' else 'instagram'
    author_obj=k.get('author') or k.get('user') or k.get('owner') or {}
    author=(author_obj.get('name') if category=='twitter' else author_obj.get('username')) if isinstance(author_obj,dict) else author_obj
    author=author or k.get('username') or '作者未获取'
    title=k.get('title') or k.get('content') or k.get('description') or k.get('caption') or str(k.get('tweet_id') or k.get('post_shortcode') or '帖子')
    if isinstance(title,dict): title=title.get('text','帖子')
    title=(str(title).splitlines() or ['帖子'])[0][:250]
    date=k.get('date'); ident=str(k.get('media_id') or k.get('tweet_id') or k.get('shortcode') or index)
    serial=f'{index:02d}'
    if url.startswith('ytdl:') or k.get('_ytdl_manifest'):
        o=opts(Path(TASK['work']))
        with yt_dlp.YoutubeDL(o) as ydl:
            # Only the task's site-filtered cookie jar is forwarded.
            for cookie in j.extractor.session.cookies: ydl.cookiejar.set_cookie(cookie)
            manifest=k.get('_ytdl_manifest_data')
            if manifest and k.get('_ytdl_manifest')=='dash':
                generic=ydl.get_info_extractor('Generic')
                fmts,subs=generic._parse_mpd_formats_and_subtitles(ElementTree.fromstring(manifest),mpd_id='dash')
                headers=k.get('_http_headers') or k.get('_ytdl_manifest_headers')
                if headers:
                    for f in fmts: f['http_headers']=headers
                info={'id':ident,'title':title,'formats':fmts}
            else: info=ydl.extract_info(url[5:] if url.startswith('ytdl:') else url,download=False)
        if not info: raise RuntimeError('未读取到视频格式')
        if 'entries' in info:
            for n,entry in enumerate(info['entries'],1):
                if entry:
                    try: save_info(entry,title,author,date,serial+f'-{n}')
                    except Exception as e: failure(f'帖子媒体 {serial}-{n}',e)
                else: failure(f'帖子媒体 {serial}-{n}','源站返回空视频条目')
        else: save_info(info,title,author,date,serial)
        return
    work=Path(TASK['work'])/f'raw_{index}_{safe_name(ident,30)}'; work.mkdir(parents=True,exist_ok=True)
    if restored(work): return
    temp=work/'source.part'
    emit(f'保存媒体 {index}/{total}')
    candidates=[url]+list(k.get('_fallback') or [])
    prefetched=k.get('_local_prefetched')
    if prefetched and Path(prefetched).resolve()==temp.resolve() and temp.is_file():candidates=[]
    for candidate_number,candidate in enumerate(candidates):
        try:
            download_direct(j.extractor.session,candidate,temp)
            if candidate_number: warn('网站原图地址不可用，采用提取器提供的下一档源图；未重新编码')
            break
        except Exception as error:
            status=getattr(getattr(error,'response',None),'status_code',None)
            if status in (401,403,429):raise
            if candidate_number+1==len(candidates): raise
    ext=''
    try:
        with Image.open(temp) as im: ext={'JPEG':'.jpg','PNG':'.png','GIF':'.gif','WEBP':'.webp','AVIF':'.avif'}.get(im.format,'')
    except Exception: pass
    if not ext:
        p=temp.with_suffix('.mp4'); os.replace(temp,p); probe(p)
        warn('源站仅暴露一个直接视频文件，无法比较其他分辨率/帧率；记录成品实测信息')
    else:
        p=temp.with_suffix(ext); os.replace(temp,p)
    record=commit(p,title,author,date_name(date),ident,serial)
    atomic_json(work/'committed.json',record)

def main(taskfile=None):
    global TASK,RESULT,_last
    TASK=json.loads(Path(taskfile or sys.argv[1]).read_text(encoding='utf-8'))
    RESULT={'files':[],'warnings':[],'failures':[],'complete':False,'partial':False}; _last=0
    result=Path(TASK['work'])/'result.json'
    try:
        site,url=classify(TASK['url'])
        if site!=TASK['site'] or site not in ('bilibili','x','instagram'): raise ValueError('媒体任务站点与链接不一致')
        if (urlsplit(url).hostname or '').lower()=='b23.tv': url=resolve_b23(url)
        TASK['url']=url
        if TASK['site']=='bilibili': video_page()
        else: gallery_page()
        if not RESULT['files']: raise RuntimeError('没有生成并验证任何媒体文件')
        if RESULT['failures']:
            RESULT['error']=f'已验证 {len(RESULT["files"])} 个文件，{len(RESULT["failures"])} 项失败；可重试继续'
        else: RESULT['complete']=True
    except Exception as e:
        RESULT['error']=redact(e); emit('失败：'+redact(e))
    finally:
        RESULT['partial']=bool(RESULT['files']) and not RESULT['complete']
        atomic_json(result,RESULT)
    return 0 if RESULT['complete'] else 1

if __name__=='__main__': raise SystemExit(main())

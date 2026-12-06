"""Authenticated exact-post capture and bounded, resumable profile queue expansion."""
import copy,json,logging,re,time,threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit
from common import APP,DownloadError,redact,error_state,system_proxy,store_bytes,now
from core import DEFAULT_QUALITY,safe_name,date_name,sha256,num
import instagram_session

USER=re.compile(r'[A-Za-z0-9_.]{1,30}')
CODE=re.compile(r'[A-Za-z0-9_-]{3,80}')
RESERVED={'p','reel','reels','tv','accounts','explore','direct','stories','about','developer','legal','challenge','web'}

def profile_account(url):
    try:
        parts=urlsplit(url);name=parts.path.strip('/')
        if parts.hostname in ('instagram.com','www.instagram.com') and USER.fullmatch(name) and name.lower() not in RESERVED and name not in ('.','..'):return name
    except (ValueError,TypeError):pass
    return None

@contextmanager
def extraction(task):
    from gallery_dl import config
    cookies=instagram_session.load_cookies(task.get('app'))
    if not cookies:raise DownloadError('请点击“Instagram 登录”导入该站点的登录文件，再重试。','waiting_login')
    settings={'cookies':cookies,'cookies-update':False,'user-cache':False,'retries':0,'timeout':20,'sleep-request':6,'ratelimit':'abort','proxy':system_proxy(),'videos':'dash','audio':False,'previews':False,'metadata':False,'order-files':None}
    for key,value in settings.items():config.set(('extractor','instagram'),key,value)
    messages=[]
    class Handler(logging.Handler):
        def emit(self,record):messages.append(redact(record.getMessage()))
    logger=logging.getLogger();handler=Handler(logging.WARNING);logger.addHandler(handler)
    try:yield messages
    finally:
        logger.removeHandler(handler);config.set(('extractor','instagram'),'cookies',None);cookies.clear()

def extraction_error(messages):
    message='；'.join(messages[-3:]) or 'Instagram 未返回可用内容'
    state=error_state(message)
    if state=='waiting_login':return DownloadError('Instagram 登录已失效或需要重新验证；请正常登录后重新导入，本站后续任务已暂停。','waiting_login')
    if state=='rate_limited':return DownloadError('Instagram 限流，已停止请求并暂停本站后续任务；请稍后重试。','rate_limited')
    if state=='restricted':return DownloadError('Instagram 要求验证或限制了该内容；请在网站中正常检查访问权限。','restricted')
    return DownloadError('Instagram 提取失败：'+message,state)

def normalize_raw_post(raw,code,quality=DEFAULT_QUALITY):
    if not isinstance(raw,dict) or raw.get('code')!=code:raise DownloadError('返回的帖子身份不一致，已停止保存','restricted')
    raw=copy.deepcopy(raw)
    children=raw.get('carousel_media')
    items=children if isinstance(children,list) else [raw]
    declared=raw.get('carousel_media_count') if children is not None else 1
    if not isinstance(declared,int) or isinstance(declared,bool) or not 1<=declared<=100:
        declared=len(items) if items and (children is not None or raw.get('media_type') in (1,2)) else None
    for item in items:
        if not isinstance(item,dict):continue
        candidates=(item.get('image_versions2') or {}).get('candidates')
        if isinstance(candidates,list):candidates.sort(key=lambda x:(x.get('width') or 0)*(x.get('height') or 0),reverse=True)
        videos=item.get('video_versions')
        if isinstance(videos,list):
            def order(v):
                fps=next((num(v[k]) for k in ('fps','frame_rate','frameRate','framerate') if num(v.get(k))),0) if quality=='fps' else 0
                return (fps,num(v.get('width'))*num(v.get('height')),num(v.get('bitrate')))
            videos.sort(key=order)
    return raw,declared

def capture_post(task):
    # Retry only transient transport failures. Authentication, access checks and
    # rate limits remain user-visible and must not trigger another request.
    for attempt in range(3):
        try:return _capture_post_once(task)
        except DownloadError as exc:
            text=str(exc).lower()
            temporary=any(s in text for s in ('unexpected_eof','connection reset','connection aborted','connectionerror','readtimeout','connecttimeout','timed out','remote end closed'))
            if exc.state!='failed' or not temporary or attempt==2:raise
            time.sleep(6*(attempt+1))

def _capture_post_once(task):
    from gallery_dl.job import Job
    code=urlsplit(task['url']).path.strip('/').split('/')[-1]
    posts=[];records=[];expected=[]
    class Capture(Job):
        def handle_directory(self,k):posts.append(dict(k))
        def handle_url(self,url,k):records.append((url,dict(k)))
        def handle_queue(self,*args):raise DownloadError('整帖采集不接受其他页面队列','restricted')
    with extraction(task) as messages:
        job=Capture(task['url']);original=job.extractor._parse_post
        def parse(raw):
            normalized,count=normalize_raw_post(raw,code,task.get('quality',DEFAULT_QUALITY));expected.append(count)
            return original(normalized)
        job.extractor._parse_post=parse
        status=job.run()
        if status or len(posts)!=1 or len(expected)!=1 or not records:raise extraction_error(messages)
        proxy=system_proxy()
        if proxy:job.extractor.session.proxies.update({'http':proxy,'https':proxy})
        post=posts[0]
        if post.get('post_shortcode')!=code:raise DownloadError('帖子标识不一致，未保存','restricted')
        warnings=list(messages)
    return job,post,records,expected[0],warnings

def save_post(task,emit):
    import media,media_worker as mw
    job,post,records,expected,warnings=capture_post(task)
    emit('已读取当前帖子，开始整理媒体',event='instagram_metadata_ready')
    code=post['post_shortcode'];owner=post.get('username') or ''
    stamp=post.get('post_date');caption=post.get('description')
    if isinstance(stamp,datetime) and stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
    for warning in warnings:mw.warn(warning)
    if not USER.fullmatch(owner):mw.failure('作者','没有取得有效作者用户名')
    if not isinstance(stamp,datetime):mw.failure('发布时间','没有取得精确发布时间，未以下载日期代替')
    if not isinstance(caption,str):mw.failure('作者正文','没有取得作者正文或明确的空正文状态')
    positions=[k.get('num') for _,k in records]
    enumerated=expected is not None and positions==list(range(1,expected+1))
    if not enumerated:mw.failure('轮播完整性',f'源站总数 {expected if expected is not None else "未知"}；取得的原始序号 {positions}，未将捕获数量冒充总数')
    emit(f'Instagram @{owner}：源站 {expected if expected is not None else "未知"} 项，已读取 {len(records)} 项')
    media.metadata({'id':code,'title':(caption or '帖子').split('\n')[0],'title_source':'caption_first_line' if caption else 'placeholder_for_empty_caption','author':owner,'description':caption,'timestamp':stamp})
    saved=[];selected=[];manifest_items=[]
    mode=task.get('mode','all')
    for url,k in records:
        video=bool(k.get('video_url') or k.get('_ytdl_manifest') or url.startswith('ytdl:'))
        if mode!='text' and not (mode=='images' and video) and not (mode=='video' and not video):selected.append(k.get('num'))
    # Transfer only; verified naming/metadata/commit stays ordered on this thread.
    prefetch={};pool=None;stop=threading.Event()
    images=[(u,k) for u,k in records if k.get('num') in selected and not (k.get('video_url') or k.get('_ytdl_manifest') or u.startswith('ytdl:'))]
    if len(images)>1 and len(images)==len(selected) and not task.get('rate_kib'):
        from media_transfer import PhotoConnections
        connections=PhotoConnections(job.extractor.session)
        progress_lock=threading.Lock();amounts={};totals={};started=time.monotonic();last_emit=[0]
        def fetch_image(url,k):
            if stop.is_set():raise DownloadError('该帖已停止后续图片请求')
            ident=str(k.get('media_id') or k.get('tweet_id') or k.get('shortcode') or k['num'])
            work=Path(task['work'])/f'raw_{k["num"]}_{safe_name(ident,30)}';work.mkdir(parents=True,exist_ok=True)
            if (work/'committed.json').is_file():return None
            temp=work/'source.part'
            def progress(message,**kw):
                with progress_lock:
                    amounts[k['num']]=kw.get('downloaded',0);totals[k['num']]=kw.get('total') or 0
                    stamp=time.monotonic()
                    if stamp-last_emit[0]>=1:
                        emit('图片并行下载（最多3张）',downloaded=sum(amounts.values()),total=sum(totals.values()) if len(totals)==len(images) and all(totals.values()) else None,speed=sum(amounts.values())/max(stamp-started,.001));last_emit[0]=stamp
            try:
                mw.download_direct(connections.get(),url,temp,progress=progress)
                return str(temp)
            except Exception as exc:
                if error_state(exc) in ('rate_limited','waiting_login','restricted'):stop.set()
                raise
        pool=ThreadPoolExecutor(max_workers=3)
        prefetch={k['num']:pool.submit(fetch_image,u,k) for u,k in images}
        emit(f'开始并行下载 {len(images)} 张图片（最多同时3张），按原始顺序保存')
    for url,k in records:
        index=k.get('num')
        if not isinstance(index,int) or isinstance(index,bool) or not 1<=index<=100:continue
        is_video=bool(k.get('video_url') or k.get('_ytdl_manifest') or url.startswith('ytdl:'))
        kind='video' if is_video else 'image';mode=task.get('mode','all')
        if mode=='text' or (mode=='images' and is_video) or (mode=='video' and not is_video):continue
        before=len(mw.RESULT['failures']);file_start=len(mw.RESULT['files'])
        k=dict(k);k['date']=stamp;k['username']=owner
        try:
            if index in prefetch:k['_local_prefetched']=prefetch[index].result()
            mw.save_gallery_record(job,index,url,k,expected or len(records))
            newfiles=mw.RESULT['files'][file_start:]
            if len(mw.RESULT['failures'])==before and newfiles:
                saved.append(index)
                manifest_items.append({'index':index,'kind':kind,'files':[{'path':f['path'],'bytes':f['bytes'],'sha256':f['sha256'],'actual':f.get('actual')} for f in newfiles]})
            elif len(mw.RESULT['failures'])==before:mw.failure(f'媒体 {index}','没有取得已校验成品')
        except Exception as e:
            mw.failure(f'媒体 {index}',e)
            if error_state(e) in ('rate_limited','waiting_login','restricted'):break
    if pool:
        stop.set();pool.shutdown(wait=True,cancel_futures=True);connections.close()
    if task.get('mode','all')!='text' and not selected:mw.failure('内容选择','该帖没有所选类型的照片或视频')
    report={'source':task['url'],'post':code,'author':owner,'published_at':stamp.isoformat() if isinstance(stamp,datetime) else None,'caption_status':'empty' if caption=='' else 'captured' if isinstance(caption,str) else 'missing','expected_media_count':expected,'enumerated_positions':positions,'enumeration_complete':enumerated,'selected_positions':selected,'saved_positions':saved,'missing_positions':[i for i in selected if i not in saved],'media':manifest_items,'complete':not mw.RESULT['failures'],'downloaded_at':now()}
    account=task.get('instagram_account') or owner or '作者未获取'
    folder=Path(task['root'])/'Instagram'/safe_name(account,25)/'言论'
    path=store_bytes(json.dumps(report,ensure_ascii=False,indent=2).encode(),folder,code+'_整帖清单.json')
    mw.RESULT['files'].append({'path':str(path),'bytes':path.stat().st_size,'sha256':sha256(path)})
    mw.RESULT['instagram_summary']=report
    from instagram_timeline import build_timeline
    build_timeline(folder.parent)

def profile(task,emit):
    from gallery_dl.job import Job
    from gallery_dl.extractor.message import Message
    account=profile_account(task['url'])
    if not account or not task.get('instagram_profile'):raise DownloadError('请勾选“Instagram 主页批量”后添加账号主页','unsupported')
    found=[];seen=set();completed=[];failure=None;reported=[]
    with extraction(task) as messages:
        for section in ('posts','reels'):
            class IndexJob(Job):
                def handle_queue(self,url,k):
                    code=k.get('code')
                    if not isinstance(code,str) or not CODE.fullmatch(code):raise DownloadError('账号列表返回了无效帖子标识')
                    if code in seen:return
                    if len(seen)>=50000:raise DownloadError('账号超过50000条保护上限，保留已列出的任务，未声明完整')
                    stamp=k.get('published_timestamp')
                    if isinstance(stamp,bool) or not isinstance(stamp,(int,float)) or not 0<stamp<253402300799:stamp=None
                    seen.add(code);found.append({'url':url,'published_timestamp':stamp})
                    emit(f'@{account}：已发现 {len(found)} 个帖子，读取完毕后按发布时间从旧到新下载')
            job=IndexJob(f'https://www.instagram.com/{account}/{section}/')
            def items():
                ex=job.extractor;ex.login()
                iterator=ex.api.user_feed(account) if section=='posts' else ex.api.user_reels(account)
                for entry in iterator:
                    raw=entry.get('media',entry)
                    code=raw.get('code')
                    if not isinstance(code,str) or not CODE.fullmatch(code):raise DownloadError('账号列表中的帖子链接不完整，未标记全部完成')
                    yield Message.Queue,f'https://www.instagram.com/p/{code}/',{'code':code,'published_timestamp':raw.get('taken_at') or raw.get('created_at')}
            job.extractor.items=items
            emit(f'正在枚举 @{account} 的{section}，媒体将逐帖下载')
            status=job.run()
            user=getattr(job.extractor,'_user',None) or {}
            total=user.get('count_media') or user.get('media_count')
            if isinstance(total,int) and total>=0:reported.append(total)
            if status:
                failure=extraction_error(messages);break
            completed.append(section)
    if not found and failure:raise failure
    if not found:raise DownloadError('没有取得可访问的帖子；请检查主页内容和登录账号权限','restricted')
    if failure is None and reported and len(found)<max(reported):failure=DownloadError(f'主页报告 {max(reported)} 个帖子，当前只取得 {len(found)} 个；已保存取得的链接，未标记全部完成','partial')
    found.sort(key=lambda p:(p['published_timestamp'] is None,p['published_timestamp'] or 0,p['url']))
    if failure is None and any(p['published_timestamp'] is None for p in found):failure=DownloadError('部分帖子的列表未返回日期；这些帖子排在最后，下载时再次核验，未声明完整时间顺序','partial')
    for index,entry in enumerate(found,1):
        emit(f'@{account}：按发布时间从旧到新加入 {index}/{len(found)}',event='instagram_post',url=entry['url'],account=account)
    folder=Path(task['root'])/'Instagram'/safe_name(account,25)
    record={'source':task['url'],'account':account,'post_count':len(found),'reported_profile_count':max(reported) if reported else None,'posts':[p['url'] for p in found],'post_entries':found,'order':'oldest_first','completed_sections':completed,'enumeration_complete':failure is None,'created_at':now(),'message':'这是帖子索引；实际媒体下载状态以子任务为准。'}
    p=store_bytes(json.dumps(record,ensure_ascii=False,indent=2).encode(),folder,'主页索引.json')
    from instagram_timeline import build_timeline
    build_timeline(folder)
    result={'kind':'instagram_profile','files':[str(p)],'folder':str(folder),'complete':failure is None,'queue_state':'expanded' if failure is None else getattr(failure,'state','partial'),'message':f'已将 {len(found)} 个帖子加入子任务；'+('主页枚举完成，媒体下载请看子任务' if failure is None else str(failure)),'post_count':len(found),'rate_limited':bool(failure and failure.state=='rate_limited')}
    return result

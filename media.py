"""Media format selection, transfer, and verification for the desktop downloader."""
import io,json,logging,re,shutil,time
from pathlib import Path
import yt_dlp
import media_worker as mw
from core import date_name,quality_plan,sha256
from common import *
from retry_parts import SUBTITLE

BASE_OPTS=mw.opts
def options(work):
    o=BASE_OPTS(work)
    t=mw.TASK
    o.update(noplaylist=not t.get('playlist'),playlistend=int(t.get('limit',30))+1,lazy_playlist=True,
             retries=1,extractor_retries=1,fragment_retries=2,
             concurrent_fragment_downloads=8 if t.get('site') in ('youtube','bilibili') else 4 if t.get('site')=='instagram' else 2,noprogress=True,
             socket_timeout=20,sleep_interval_requests=1,sleep_interval=1,max_sleep_interval=2,
             ratelimit=(int(t.get('rate_kib',0))*1024 or None),cachedir=False)
    if t.get('site')=='bilibili':
        # Format selection is complete before media transfer. Keep API pacing and site cooldown.
        o.update(sleep_interval=0,max_sleep_interval=0)
    node=str(APP/'tools/node.exe') if (APP/'tools/node.exe').is_file() else shutil.which('node')
    if node:o['js_runtimes']={'node':{'path':node}}
    o['proxy']='' if domestic_route(t.get('site',''),t.get('url','')) else system_proxy() or None
    if t.get('vidara'):
        def backoff(attempt):
            return min(2 ** (attempt-1), 12)
        o.update(concurrent_fragment_downloads=2, socket_timeout=45,
                 retries=4, fragment_retries=3,
                 retry_sleep_functions={'http':backoff, 'fragment':backoff})
    return o
mw.opts=options

def _embedded_bili_pages(state):
    """Use the page's own public list only when its declared full count and order agree."""
    if not isinstance(state,dict) or state.get('error'):return None
    video=state.get('videoData')
    if not isinstance(video,dict):return None
    bid=video.get('bvid');pages=video.get('pages');total=video.get('videos')
    if not isinstance(bid,str) or not re.fullmatch(r'BV[0-9A-Za-z]+',bid):return None
    if type(total) is not int or not isinstance(pages,list) or not 0<len(pages)==total:return None
    if any(not isinstance(p,dict) or type(p.get('page')) is not int or p['page']!=i
           or type(p.get('cid')) is not int or p['cid']<=0 or not isinstance(p.get('part'),str)
           for i,p in enumerate(pages,1)):return None
    if len({p['cid'] for p in pages})!=total:return None
    return bid,pages

def _reuse_bili_pages(ydl):
    # Scope this adapter to one worker/extractor. Any unfamiliar shape uses yt-dlp unchanged.
    ie=ydl.get_info_extractor('BiliBili')
    search=getattr(ie,'_search_json',None);download=getattr(ie,'_download_json',None)
    if not callable(search) or not callable(download):return
    current=None
    def parse(pattern,document,name,video_id,*args,**kwargs):
        nonlocal current
        result=search(pattern,document,name,video_id,*args,**kwargs)
        if name=='initial state':current=_embedded_bili_pages(result)
        return result
    def retrieve(url,video_id,*args,**kwargs):
        nonlocal current
        if url=='https://api.bilibili.com/x/player/pagelist' and current and video_id==current[0] and (kwargs.get('query') or {}).get('bvid')==current[0]:
            _,pages=current;current=None
            return {'code':0,'data':pages}
        return download(url,video_id,*args,**kwargs)
    ie._search_json=parse;ie._download_json=retrieve

def metadata(info,serial='',only_missing=None):
    t=mw.TASK;site=t['site'];author=info.get('uploader') or info.get('channel') or info.get('author') or '作者未获取'
    title=info.get('title') or '标题未获取';ident=str(info.get('id') or hashlib.sha256(t['url'].encode()).hexdigest()[:12])
    root=archive_root(t)
    if site in ('x','instagram'):root=root/safe_name((t.get('instagram_account') or author) if site=='instagram' else author,25 if site=='instagram' else 40)/'言论'
    else:root=root/'文字与附属文件'
    stem=(serial+'_' if serial else '')+safe_name(title,38)+'_'+safe_name(ident,20)
    if site=='instagram':stem=date_name(info.get('timestamp'))+'_'+safe_name(title,24)+'_'+safe_name(ident,20)
    record={'title':title,'author':author,'source':t['url'],'published':info.get('timestamp') or info.get('upload_date'),'downloaded_at':now(),'original_order':serial or 1,'description':info.get('description'),'caption_available':info.get('description') is not None}
    if site=='instagram':record.update(title_source=info.get('title_source','caption_first_line'),published_display=date_name(record['published']),display_timezone='Asia/Shanghai',archive_account=t.get('instagram_account') or author)
    if t.get('vidara'):
        record.update(published=info.get('post_published'),published_display=info['post_date_label'])
    if only_missing is None and (t.get('description',True) or t.get('mode')=='text'):
        body=info.get('description')
        body='源站未提供简介/正文。' if body is None else body or '作者未填写正文。'
        displayed=record.get('published_display') or date_name(record['published'])
        text=f'# {title}\n\n作者：{author}\n来源：{t["url"]}\n发布时间：{displayed}\n\n'+body
        p=store_bytes(text.encode('utf-8'),root,stem+'.md');mw.RESULT['files'].append({'path':str(p),'bytes':p.stat().st_size,'sha256':sha256(p)})
    if only_missing is None:
        p=store_bytes(json.dumps(record,ensure_ascii=False,indent=2,default=str).encode(),root,stem+'.json')
        mw.RESULT['files'].append({'path':str(p),'bytes':p.stat().st_size,'sha256':sha256(p)})
    if t.get('thumbnail') and info.get('thumbnail') and (only_missing is None or '封面' in only_missing):
        if only_missing is not None:only_missing.discard('封面')
        try:
            from PIL import Image
            with session(site,t['url']) as client:b,_,_=fetch(info['thumbnail'],client,32*1024*1024)
            with Image.open(io.BytesIO(b)) as im:im.verify();ext={'JPEG':'.jpg','PNG':'.png','WEBP':'.webp'}.get(im.format)
            if not ext:raise DownloadError('封面图片格式未验证')
            p=store_bytes(b,root,stem+'_封面'+ext);mw.RESULT['files'].append({'path':str(p),'bytes':p.stat().st_size,'sha256':sha256(p)})
        except Exception as e:
            mw.failure('封面',e)
            if getattr(e,'state',None)=='rate_limited' or error_state(e)=='rate_limited':return
    if t.get('subtitles'):
        subs=info.get('subtitles') or {};wanted=[lang for lang in subs if lang.startswith(('zh','en'))]
        if not wanted and only_missing is None:mw.warn('源站未提供中文/英文人工字幕；未自动生成字幕')
        for lang in wanted[:4]:
            label='字幕 '+lang
            if only_missing is not None and label not in only_missing:continue
            choices=[x for x in subs[lang] if x.get('ext') in ('vtt','srt')]
            if not choices:continue
            sub=choices[0]
            if only_missing is not None:only_missing.discard(label)
            try:
                if isinstance(sub.get('data'),str):
                    b=sub['data'].encode('utf-8')
                else:
                    with session(site,t['url']) as client:b,_,_=fetch(sub['url'],client,16*1024*1024)
                caption=b.decode('utf-8-sig')
                if len(b)>16*1024*1024 or caption.lstrip().startswith('<') or not re.search(
                        r'(?m)^\s*(?:\d{2,}:)?\d{2}:\d{2}[,.]\d{3}\s+-->\s+(?:\d{2,}:)?\d{2}:\d{2}[,.]\d{3}',caption):
                    raise DownloadError('字幕没有有效时间轴，未保存')
                p=store_bytes(b,root,stem+'_'+safe_name(lang,15)+'.'+sub['ext']);mw.RESULT['files'].append({'path':str(p),'bytes':p.stat().st_size,'sha256':sha256(p)})
            except Exception as e:
                mw.failure('字幕 '+lang,e)
                if getattr(e,'state',None)=='rate_limited' or error_state(e)=='rate_limited':return

def retry_attachments():
    t=mw.TASK
    if t['site'] not in ('bilibili','youtube','direct') or t.get('playlist'):
        raise DownloadError('缺项补下载只支持单视频')
    plan=t['retry_attachments']
    pending=set(plan['labels'])
    if not pending or not all(x=='封面' or SUBTITLE.fullmatch(x) for x in pending):
        raise DownloadError('缺项列表无效')
    root=archive_root(t).resolve()
    for name in plan['files']:
        p=Path(name).resolve()
        if not p.is_relative_to(root) or not p.is_file() or not p.stat().st_size:
            raise DownloadError('已保存的文件发生变化，未补下载')
    opts=options(Path(t['work']))
    if t.get('subtitles') and t['site']=='bilibili':opts['writesubtitles']=True
    with yt_dlp.YoutubeDL(opts) as ydl:
        if t['site']=='bilibili':_reuse_bili_pages(ydl)
        # Only re-read the source metadata; never invoke save_info or download=True.
        info=ydl.extract_info(t['url'],download=False)
        if not info or 'entries' in info or info.get('is_live') or info.get('has_drm'):
            raise DownloadError('源站未返回可读取的单视频附件')
        mw.RESULT['files'].extend({'path':p} for p in plan['files'])
        metadata(info,only_missing=pending)
        for label in sorted(pending):
            mw.failure(label,'源站这次没有提供可用附件，或本轮停止请求')

def video():
    t=mw.TASK;opts=options(Path(t['work']));opts['extract_flat']='in_playlist'
    if t.get('subtitles') and t['site']=='bilibili':
        opts['writesubtitles']=True  # Request manual tracks at metadata extraction only.
    with yt_dlp.YoutubeDL(opts) as ydl:
        routes={}
        if t['site']=='bilibili':
            _reuse_bili_pages(ydl)
            from bili_ranges import capture_routes
            if not t.get('cookiefile') and not t.get('rate_kib'):routes=capture_routes(ydl)
        if t.get('vidara'):
            from vidara import extract
            info=extract(t,ydl,mw.emit)
        else:
            info=ydl.extract_info(t['url'],download=False)
        if not info:raise DownloadError('网站未返回视频信息')
        is_list='entries' in info
        if is_list and not t.get('playlist'):
            raise DownloadError('此链接包含分P/合集。请勾选“下载分P/播放列表”后再添加任务')
        entries=info.get('entries') if is_list else [info]
        count=0
        for index,item in enumerate(entries,1):
            if index>int(t.get('limit',30)):
                mw.failure('列表范围',f'超过本次选择的 {t.get("limit",30)} 项上限；列表未完整保存');break
            count+=1
            if not item:mw.failure(f'第 {index} 项','网站未返回可访问条目');continue
            try:
                if item.get('_type') in ('url','url_transparent') or not (item.get('formats') or item.get('url')):
                    item=ydl.extract_info(item.get('url') or item['webpage_url'],download=False)
                if 'entries' in item:raise DownloadError('嵌套列表尚未验证，请使用直接分P/单视频链接')
                if item.get('is_live'):raise DownloadError('当前为直播，本工具不自动录制直播','restricted')
                if item.get('has_drm'):raise DownloadError('视频含 DRM，不提供破解','restricted')
                serial=f'{index:03d}' if is_list else ''
                mw.emit(f'处理视频 {index}：'+str(item.get('title',''))[:130])
                if t.get('mode') not in ('text','images'):
                    if routes:
                        from bili_ranges import apply_routes
                        apply_routes(item,routes)
                    mw.save_info(item,serial=serial)
                    if t.get('vidara') and not mw.RESULT['files']:break
                blocked=next((f['error'] for f in mw.RESULT['failures'] if t['site']=='bilibili' and re.search(r'(?i)HTTP(?: Error)?[ :]+(?:401|403|412|429)\b',f.get('error',''))),None)
                if blocked:break
                metadata(item,serial)
                if any(error_state(f.get('error',''))=='rate_limited' for f in mw.RESULT['failures']):break
            except Exception as e:
                mw.failure(f'列表第 {index} 项',e)
                if error_state(e)=='rate_limited':break
    if not count:raise DownloadError('列表为空或全部条目不可访问')

def gallery():
    import gallery_dl.config as config
    from gallery_dl.job import Job
    t=mw.TASK;category='twitter' if t['site']=='x' else 'instagram';base=('extractor',category)
    for k,v in {'retries':1,'timeout':25,'sleep-request':2,'quoted':False,'conversations':False,'ratelimit':'abort','proxy':system_proxy(),'videos':'ytdl' if category=='twitter' else 'dash','size':['orig','4096x4096','large']}.items():config.set(base,k,v)
    records=[];metadata_records=[];extractor_errors=[]
    class Capture(Job):
        def handle_directory(self,k):self.current=dict(k);metadata_records.append(dict(k))
        def handle_url(self,url,k):
            if len(records)>=100:raise DownloadError('单帖超过100项，未标记完整')
            records.append((url,{**getattr(self,'current',{}),**k}))
        def handle_queue(self,url,k):raise DownloadError('不自动遍历账号、转帖或嵌套页面，请提供具体原帖链接','unsupported')
    class Handler(logging.Handler):
        def emit(self,r):
            message=redact(r.getMessage());extractor_errors.append(message);mw.warn(message)
    logger=logging.getLogger();handler=Handler(logging.WARNING);logger.addHandler(handler)
    j=Capture(t['url'])
    # gallery-dl passes its configured proxy to extractor requests, but our
    # original-byte download uses Session.get directly and needs the same route.
    try:code=j.run()
    finally:logger.removeHandler(handler)
    proxy=system_proxy()
    if proxy and j.extractor.session is not None:j.extractor.session.proxies.update({'http':proxy,'https':proxy})
    if code or not (records or metadata_records):
        reason='；'.join(extractor_errors[-3:])
        state=error_state(reason) if reason else 'restricted'
        if state=='waiting_login':message='网站要求登录，当前未授权该站点会话；没有取得完整帖子'
        elif state=='rate_limited':message='网站正在限流，已停止请求；请等待后再重试'
        elif state=='restricted':message='网站限制了本次读取；没有取得完整帖子'
        else:message='帖子提取失败：'+(reason or '网站未返回可用资料')
        raise DownloadError(message,state)
    k=records[0][1] if records else metadata_records[0]
    obj=k.get('author') or k.get('user') or k.get('owner') or {}
    author=(obj.get('name') or obj.get('username')) if isinstance(obj,dict) else str(obj)
    caption=k.get('content') or k.get('description') or k.get('caption')
    if isinstance(caption,dict):caption=caption.get('text')
    metadata({'id':k.get('tweet_id') or k.get('post_shortcode') or k.get('shortcode'),'title':str(caption or '帖子')[:65].split('\n')[0],'author':author,'description':caption,'timestamp':k.get('date')})
    if caption is None and t.get('mode') in ('all','text'):mw.failure('帖子正文','提取器未提供正文，不能宣称整帖完整')
    seen=set();saved=0
    for index,(url,k) in enumerate(records,1):
        video=url.startswith('ytdl:') or k.get('_ytdl_manifest') or k.get('extension') in ('mp4','webm')
        if t.get('mode')=='text' or (t.get('mode')=='images' and video) or (t.get('mode')=='video' and not video):continue
        if url.startswith('ytdl:') and url in seen:continue
        seen.add(url)
        try:mw.save_gallery_record(j,index,url,k,len(records));saved+=1
        except Exception as e:
            mw.failure(f'媒体 {index}',e)
            if error_state(e)=='rate_limited':break
    if t.get('mode')!='text' and not saved:raise DownloadError('帖子没有取得所选类型的媒体，未报告完成','waiting_login')

def run(task,emit):
    mw.TASK=task;mw.RESULT={'files':[],'warnings':[],'failures':[],'complete':False,'partial':False}
    mw.emit=lambda message,**kw:emit(redact(message),**kw)
    try:
        if task.get('retry_attachments'):
            retry_attachments()
        elif task['site'] in ('bilibili','youtube','direct'):video()
        elif task['site']=='instagram':
            from instagram_tasks import save_post
            save_post(task,emit)
        else:gallery()
    except Exception as e:
        if not mw.RESULT['files']:raise DownloadError(redact(e),getattr(e,'state',error_state(e))) from e
        mw.failure('剩余内容',e)
    if not mw.RESULT['files']:
        detail=next((f.get('error') for f in mw.RESULT['failures'] if f.get('error')),None)
        if task.get('vidara') and re.search(r'timed out|timeout',detail or '',re.I):
            raise DownloadError('Vidara 视频分片读取超时，已保留下载进度。请选中任务重试续传。')
        if detail:raise DownloadError(redact(detail),'restricted' if '412' in detail else error_state(detail))
        raise DownloadError('没有验证后的成品文件')
    errors=mw.RESULT['failures'];paths=[f['path'] for f in mw.RESULT['files']]
    rates=sorted({f.get('actual',{}).get('fps') for f in mw.RESULT['files'] if f.get('actual',{}).get('fps')})
    labels=' '.join('（'+f'{fps:.3f}'.rstrip('0').rstrip('.')+'帧）' for fps in rates)
    message=('已补存缺失项；原视频未重新下载' if task.get('retry_attachments') else '已保存并校验'+labels) if not errors else '部分内容已保存，点选查看缺项'
    ig=mw.RESULT.get('instagram_summary')
    if ig and not errors:message=f'Instagram 已保存 {len(ig["saved_positions"])}/{len(ig["selected_positions"])} 项所选媒体；整帖总数 {ig["expected_media_count"]}；正文与日期已核验'
    return {'files':paths,'complete':not errors,'folder':str(archive_root(task)),'warnings':mw.RESULT['warnings'],'message':message,'failures':errors,'rate_limited':any(error_state(f.get('error',''))=='rate_limited' for f in errors),'waiting_login':any(error_state(f.get('error',''))=='waiting_login' for f in errors)}

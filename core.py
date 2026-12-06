"""Shared, dependency-light helpers. No browser secrets are read automatically."""
from __future__ import annotations
import json, math, os, re, hashlib, tempfile, time
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode
from datetime import datetime, timezone, timedelta

VIDEO_EXT = {'.mp4','.mkv','.webm','.mov','.m4v','.flv','.ts'}
IMAGE_EXT = {'.jpg','.jpeg','.png','.webp','.gif','.avif'}
FOLDERS = {'bilibili':'B站视频','youtube':'YouTube','direct':'视频','x':'X','instagram':'Instagram','zhihu':'知乎回答与专栏','telegram':'Telegram'}

def safe_name(value: object, limit: int = 100) -> str:
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', str(value or '')).strip().rstrip('. ')
    if not value: value = '未获取'
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?', value): value = '_' + value
    return value[:limit].rstrip('. ') or '未获取'

def classify(raw: str) -> tuple[str, str]:
    # Full-match host and paths, not a permissive regex searching arbitrary text.
    u=urlsplit(raw.strip()); h=(u.hostname or '').lower(); p=u.path
    if u.scheme not in ('http','https') or u.username or u.password or u.port not in (None,80,443):
        raise ValueError('只接受正常的网站帖子/视频链接')
    if h in ('www.bilibili.com','bilibili.com'):
        m=re.fullmatch(r'/video/((?:BV[A-Za-z0-9]+)|(?:av\d+))/?',p)
        if m:
            page=parse_qs(u.query).get('p',[''])[0]
            return 'bilibili','https://www.bilibili.com/video/'+m[1]+('/?'+urlencode({'p':page}) if page.isdigit() else '/')
    if h=='b23.tv' and re.fullmatch(r'/[A-Za-z0-9]+/?',p): return 'bilibili','https://b23.tv'+p
    if h in ('x.com','www.x.com','twitter.com','www.twitter.com'):
        m=re.fullmatch(r'/(?:([\w]+)|i/web)/status/(\d+)(?:/(?:photo|video)/\d+)?/?',p)
        if m: return 'x',f'https://x.com/{m[1] or "i/web"}/status/{m[2]}'
    if h in ('www.instagram.com','instagram.com'):
        m=re.fullmatch(r'/(p|reel|reels|tv)/([\w-]+)/?',p)
        if m: return 'instagram',f'https://www.instagram.com/{"reel" if m[1]=="reels" else m[1]}/{m[2]}/'
    if h in ('zhihu.com','www.zhihu.com','zhuanlan.zhihu.com'):
        if re.fullmatch(r'/(?:p/\d+|collection/\d+|question/\d+/answer/\d+|answer/\d+)/?',p):
            return 'zhihu',f'https://{h}{p}'
    if h=='web.telegram.org': return 'telegram',raw.strip()
    raise ValueError('请打开 B站视频、X帖子、Ins帖子/Reel、知乎文章/回答/收藏夹，或Telegram Web')

def num(v) -> float:
    try:
        if isinstance(v,str) and '/' in v:
            a,b=v.split('/',1); n=float(a)/float(b)
        else: n=float(v or 0)
        return n if math.isfinite(n) and n>0 else 0.0
    except (ValueError,TypeError,ZeroDivisionError): return 0.0

def metric(f):
    w,h=num(f.get('width')),num(f.get('height'))
    return min(w,h) if w and h else max(w,h), num(f.get('fps'))

DEFAULT_QUALITY='fps'

def quality_plan(formats: list[dict], mode: str = DEFAULT_QUALITY) -> list[dict]:
    """Default to highest known native fps, then resolution. Historical dual jobs keep both extrema."""
    if mode not in ('dual','resolution','fps'): raise ValueError('画质模式应为 dual、resolution 或 fps')
    videos=video_formats(formats)
    if not videos: raise ValueError('没有可下载的非DRM视频流')
    def tie(f): return (num(f.get('quality')),num(f.get('tbr')),str(f.get('format_id')))
    r=max(videos,key=lambda f: (*metric(f),*tie(f)))
    known=[f for f in videos if num(f.get('fps'))]
    f=max(known,key=lambda v: (metric(v)[1],metric(v)[0],*tie(v))) if known else r
    out=[r]
    if mode=='fps': out=[f]
    elif mode=='dual' and metric(f)[1]>metric(r)[1] and metric(f)[0]<metric(r)[0]: out.append(f)
    return out

def video_formats(formats):
    return [f for f in formats if f.get('vcodec') not in (None,'none') and not f.get('has_drm') and f.get('format_id') and (f.get('url') or f.get('fragments'))]

def quality_warnings(formats):
    """Missing candidate metadata also prevents a complete maximum comparison."""
    videos=video_formats(formats); out=[]
    if any(not num(f.get('fps')) for f in videos):
        out.append('源站有视频候选未提供帧率；只能比较已知帧率，成品记录实测值')
    if any(not metric(f)[0] for f in videos):
        out.append('源站有视频候选未提供分辨率；只能比较已知规格，成品记录实测值')
    return out

def audio_best(formats):
    a=[f for f in formats if f.get('vcodec')=='none' and f.get('acodec') not in (None,'none') and not f.get('has_drm')]
    return max(a,key=lambda f:(num(f.get('quality')),num(f.get('abr') or f.get('tbr')),num(f.get('asr')))) if a else None

def date_name(v) -> str:
    if not v: return '日期未获取'
    try:
        if isinstance(v,(int,float)): d=datetime.fromtimestamp(v,timezone.utc)
        elif isinstance(v,datetime): d=v
        else:
            s=str(v)
            if re.fullmatch(r'\d{8}',s): return f'{s[:4]}-{s[4:6]}-{s[6:]}'
            d=datetime.fromisoformat(s.replace('Z','+00:00'))
        # Extractor timestamps are UTC when naive.
        if d.tzinfo is None: d=d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone(timedelta(hours=8))).strftime('%Y-%m-%d_%H-%M-%S')
    except (ValueError,TypeError,OverflowError): return safe_name(v,24)

def atomic_json(p: Path, d):
    p.parent.mkdir(parents=True,exist_ok=True)
    # Unique staging prevents independent controllers/checkpoints sharing one .new.
    # Windows scanners and synchronized folders may briefly hold the destination.
    t=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=p.parent,prefix=p.name+'.',suffix='.new',delete=False) as f:
            t=Path(f.name);json.dump(d,f,ensure_ascii=False,indent=2,default=str);f.flush();os.fsync(f.fileno())
        for attempt in range(8):
            try:os.replace(t,p);return
            except PermissionError:
                if attempt==7:raise
                time.sleep(min(.05*(attempt+1),.3))
    finally:
        if t is not None and t.exists():t.unlink()

def sha256(p: Path):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(4*1024*1024),b''): h.update(b)
    return h.hexdigest()

def clean_text(s: str) -> tuple[str, bool]:
    try:
        import ftfy
        t=ftfy.fix_text(s,unescape_html=False,uncurl_quotes=False,fix_latin_ligatures=False,fix_character_width=False,normalization='NFC')
    except ImportError:
        t=s  # Keep text when optional repair package is unavailable.
    t=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', '', t)
    return t,t!=s

"""Independent downloader primitives. No library database or browser session access."""
import hashlib, ipaddress, json, os, re, shutil, socket, time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qs, urlencode, urljoin, unquote
from datetime import datetime, timezone
import requests
from core import safe_name, atomic_json, sha256

APP=Path(__file__).resolve().parent
DEFAULT_ROOT=APP/'下载结果'
FOLDERS={'bilibili':'B站视频','youtube':'YouTube','x':'X','instagram':'Instagram','zhihu':'知乎回答与专栏','telegram':'Telegram','forum':'论坛图文','direct':'视频'}
def archive_root(task):
    root=Path(task['root'])/FOLDERS[task['site']]
    if task['site']=='bilibili' and task.get('bili_series'):
        from archive_rules import series_directory
        root=root.joinpath(*series_directory(task['bili_series']))
    return root

class DownloadError(RuntimeError):
    def __init__(self,message,state='failed'): super().__init__(message); self.state=state

def redact(value):
    value=re.sub(r'[\r\n]+',' ',str(value)).strip()
    value=re.sub(r'https?://[^\s<>"\']+','[网址]',value)
    return re.sub(r'(?i)(cookie|authorization|sessionid|auth_token|access_token|access_hash|file_reference|password)\s*[:=]\s*[^\s,;]+',r'\1=[已隐藏]',value)[:1400]

def error_state(message):
    s=str(message).lower()
    if any(x in s for x in ['429','too many requests','rate limit','please wait a few minutes','限流']): return 'rate_limited'
    if any(x in s for x in ['401','log in','login','sign in','cookies','登录']): return 'waiting_login'
    if any(x in s for x in ['403','captcha','challenge','checkpoint','drm','paywall','geo-restrict','not available in your country','会员','付费','验证码','受限','权限']): return 'restricted'
    if any(x in s for x in ['no space','disk full','磁盘空间','winerror 112','errno 28']): return 'no_space'
    return 'failed'

def public_url(raw, resolve=False, reject_secrets=True):
    try:
        u=urlsplit(raw.strip()); port=u.port
    except ValueError: raise DownloadError('网址格式不正确','unsupported')
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password or port not in (None,80,443):
        raise DownloadError('只接受普通 http/https 公开网址，不接受本机地址、账号密码或非标准端口','unsupported')
    host=u.hostname.lower()
    if host=='web.telegram.org':
        path=unquote(u.path).lower()
        if '/stream/' in path or any(key in path for key in ('access_hash','file_reference','inputdocumentfilelocation')):
            raise DownloadError('这是 Telegram 网页临时播放地址，依赖当前登录标签页，不能作为独立下载链接。请使用 Desktop 官方导出文件；在线读取正常消息链接需另行授权。','unsupported')
    if host=='localhost' or host.endswith(('.local','.localhost')): raise DownloadError('不能抓取本机或内网地址','unsupported')
    try:
        if not ipaddress.ip_address(host).is_global: raise DownloadError('不能抓取本机或内网地址','unsupported')
    except ValueError: pass
    if resolve:
        try: addresses=socket.getaddrinfo(host,port or (443 if u.scheme=='https' else 80),type=socket.SOCK_STREAM)
        except OSError as e: raise DownloadError('域名解析失败，请检查网络') from e
        if any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses): raise DownloadError('网址解析到内网，已停止','restricted')
    q=parse_qs(u.query,keep_blank_values=True)
    if reject_secrets and any(re.search(r'(?i)^(token|access_token|auth_token|session|sessionid|password|cookie|key|signature|sig)$',k) for k in q):
        raise DownloadError('该网址带会话或签名参数，请提供普通帖子/视频页面链接，避免凭据写入历史记录','unsupported')
    return urlunsplit((u.scheme,u.netloc,u.path,u.query,''))

def classify(raw):
    raw=public_url(raw); u=urlsplit(raw); h=u.hostname.lower(); p=u.path; q=parse_qs(u.query)
    if h in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):
        if h=='youtu.be' and re.fullmatch(r'/[\w-]{11}/?',p): return 'youtube','https://www.youtube.com/watch?v='+p.strip('/')
        if p=='/watch' and re.fullmatch(r'[\w-]{11}',q.get('v',[''])[0]):
            v={'v':q['v'][0]}
            if q.get('list'):v['list']=q['list'][0]
            return 'youtube','https://www.youtube.com/watch?'+urlencode(v)
        if p=='/playlist' and q.get('list'):return 'youtube','https://www.youtube.com/playlist?'+urlencode({'list':q['list'][0]})
        if re.fullmatch(r'/(shorts|live)/[\w-]{11}/?',p):return 'youtube','https://www.youtube.com'+p
        raise DownloadError('YouTube 请粘贴单视频或播放列表链接','unsupported')
    if h in ('bilibili.com','www.bilibili.com','b23.tv','space.bilibili.com'):
        if re.fullmatch(r'/video/(BV[\w]+|av\d+)/?',p) or h=='b23.tv' or re.fullmatch(r'/\d+/lists/\d+/?',p) or p.startswith('/medialist/play/'):
            return 'bilibili',raw
        raise DownloadError('B站请使用视频、分P或公开合集的具体链接','unsupported')
    if h in ('instagram.com','www.instagram.com'):
        m=re.fullmatch(r'/(p|reel|reels|tv)/([\w-]+)/?',p)
        if m:return 'instagram',f'https://www.instagram.com/{m[1]}/{m[2]}/'
        from instagram_tasks import profile_account
        account=profile_account(raw)
        if account:return 'instagram',f'https://www.instagram.com/{account}/'
        raise DownloadError('Instagram 请提供具体帖子、Reel 或个人主页链接','unsupported')
    if h in ('zhihu.com','www.zhihu.com','zhuanlan.zhihu.com'):
        qid=re.fullmatch(r'/question/([0-9]+)/answer/([0-9]+)/?',p)
        short=re.fullmatch(r'/answer/([0-9]+)/?',p)
        article=re.fullmatch(r'/p/([0-9]+)/?',p)
        if qid and h!='zhuanlan.zhihu.com':return 'zhihu',f'https://www.zhihu.com/question/{qid[1]}/answer/{qid[2]}'
        if short and h!='zhuanlan.zhihu.com':return 'zhihu',f'https://www.zhihu.com/answer/{short[1]}'
        if article and h=='zhuanlan.zhihu.com':return 'zhihu',f'https://zhuanlan.zhihu.com/p/{article[1]}'
        raise DownloadError('知乎请提供一条回答或一篇专栏文章链接；暂不支持整个问题、收藏夹或专栏主页。','unsupported')
    raise DownloadError('此公开版支持 B站、知乎、YouTube 和 Instagram。','unsupported')


def ensure_space(folder,needed=0):
    folder=Path(folder)
    ancestor=folder
    while not ancestor.exists():ancestor=ancestor.parent
    if shutil.disk_usage(ancestor).free < max(64*1024*1024,needed+32*1024*1024):
        raise DownloadError('磁盘空间不足，请更换保存位置或自行清理后重试','no_space')

def checked_root(value):
    p=Path(value).expanduser().resolve()
    if not p.is_absolute() or len(str(p))>135: raise DownloadError('保存目录过长，请选择较短路径（最多135个字符）')
    if p==p.parent:raise DownloadError('请选择磁盘中的文件夹，不直接保存到盘符根目录')
    ensure_space(p);p.mkdir(parents=True,exist_ok=True)
    return p

def fetch(url,session=None,limit=16*1024*1024):
    if session is None:
        with route_session('',url) as client:return fetch(url,client,limit)
    current=url
    for _ in range(6):
        public_url(current,True,False)
        try:
            r=session.get(current,timeout=(12,30),allow_redirects=False,stream=True,headers={'User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/155.0.0.0 Safari/537.36'})
            if r.status_code in (301,302,303,307,308):
                current=urljoin(current,r.headers.get('Location',''));r.close();continue
            if r.status_code in (401,403,429):
                status=r.status_code;r.close()
                state,reason={401:('waiting_login','需要有效登录'),403:('restricted','网站拒绝本次访问'),429:('rate_limited','网站限流，已停止本次请求')}[status]
                raise DownloadError(f'网站返回 HTTP {status}：{reason}',state)
            if r.status_code>=400:r.close();raise DownloadError(f'网页请求失败：HTTP {r.status_code}')
            data=bytearray()
            with r:
                for b in r.iter_content(131072):
                    data.extend(b)
                    if len(data)>limit:raise DownloadError('页面/图片超过体积限制，未保存截断文件')
            return bytes(data),current,r.headers.get('Content-Type','')
        except requests.RequestException as e:raise DownloadError('网络连接失败或超时：'+redact(type(e).__name__)) from e
    raise DownloadError('页面跳转过多，已停止')

def store_bytes(data,folder,name):
    from media_worker import store_file
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);ensure_space(folder,len(data))
    name=Path(name);digest=hashlib.sha256(data).hexdigest()
    staging=folder/'.下载临时';staging.mkdir(exist_ok=True)
    temp=staging/(os.urandom(8).hex()+'.part')
    with temp.open('xb') as f:f.write(data);f.flush();os.fsync(f.fileno())
    ready=temp.with_suffix(name.suffix);temp.rename(ready)
    return store_file(ready,folder,safe_name(name.stem,80),digest[:10],digest)

def plain_text(html):
    from bs4 import BeautifulSoup
    s=BeautifulSoup(html,'html.parser')
    for e in s.select('script,style,noscript,iframe,form'):e.decompose()
    return s.get_text('\n',strip=True)

def now():return datetime.now(timezone.utc).isoformat()

def system_proxy():
    """Reuse the active Windows HTTP proxy; never write proxy settings or PAC scripts."""
    if os.name!='nt':return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as k:
            if not winreg.QueryValueEx(k,'ProxyEnable')[0]:return None
            value=winreg.QueryValueEx(k,'ProxyServer')[0]
        if '=' in value:
            settings=dict(x.split('=',1) for x in value.split(';') if '=' in x)
            value=settings.get('https') or settings.get('http')
        if not value:return None
        value=value if '://' in value else 'http://'+value
        u=urlsplit(value)
        if u.scheme not in ('http','https','socks5','socks5h') or not u.hostname or u.username or u.password:return None
        return value
    except (OSError,ValueError):return None

def domestic_route(site='',source=''):
    """Choose the route from the source task, including its media on other CDNs."""
    if site in ('bilibili','zhihu'):return True
    if site not in ('','forum','direct'):return False
    host=(urlsplit(source or '').hostname or '').lower().rstrip('.')
    domestic=('cn','中国','xn--fiqs8s','bilibili.com','b23.tv','bilivideo.com','hdslb.com','biliimg.com','zhihu.com','zhimg.com','1314xt.com','faloo.com')
    return any(host==d or host.endswith('.'+d) for d in domestic)

def route_session(site='',source=''):
    s=requests.Session()
    if domestic_route(site,source):
        s.trust_env=False
        s.verify=os.environ.get('REQUESTS_CA_BUNDLE') or os.environ.get('CURL_CA_BUNDLE') or True
        return s
    proxy=system_proxy()
    if proxy:s.proxies.update({'http':proxy,'https':proxy})
    return s

session=route_session

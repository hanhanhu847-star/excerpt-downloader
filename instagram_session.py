"""Explicit Instagram-only import; credentials are stored with Windows user DPAPI."""
import ctypes,json,os,re,secrets,time
from pathlib import Path
from ctypes import wintypes
from common import APP,DownloadError

ALLOWED_NAMES={'sessionid','csrftoken','ds_user_id','ig_did','mid','rur','ig_nrcb','datr'}
MAX_BYTES=1024*1024

def parse_cookies(text):
    if not isinstance(text,str) or len(text.encode('utf-8'))>MAX_BYTES:
        raise DownloadError('登录文件过大或格式无效','waiting_login')
    result=[]
    for line in text.lstrip('\ufeff').splitlines():
        if line.startswith('#HttpOnly_'):line=line[10:]
        elif line.startswith('#') or not line.strip():continue
        fields=line.split('\t')
        if len(fields)!=7:continue
        domain,subdomains,path,secure,expiry,name,value=fields
        if domain.lstrip('.').lower() not in ('instagram.com','www.instagram.com') or name not in ALLOWED_NAMES:continue
        try:expires=int(expiry)
        except ValueError:continue
        if expires<0 or (expires and expires<=time.time()) or not value or len(value)>16384:continue
        if any(ord(ch)<32 for ch in value) or path!='/':continue
        result.append({'name':name,'value':value,'expires':expires})
    if not any(x['name']=='sessionid' for x in result):
        raise DownloadError('文件未包含有效的 Instagram 登录会话。请在正常登录 Instagram 后重新导出该站点的 Netscape Cookie 文件。','waiting_login')
    return result

class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]

def crypt(data,decrypt=False):
    if os.name!='nt':raise DownloadError('登录加密功能仅支持 Windows')
    raw=ctypes.create_string_buffer(data);source=Blob(len(data),ctypes.cast(raw,ctypes.POINTER(ctypes.c_ubyte)));out=Blob()
    dll=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    fn=dll.CryptUnprotectData if decrypt else dll.CryptProtectData
    second=ctypes.c_void_p if decrypt else wintypes.LPCWSTR
    fn.argtypes=[ctypes.POINTER(Blob),second,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)];fn.restype=wintypes.BOOL
    if not fn(ctypes.byref(source),None if decrypt else 'Unified Downloader Instagram',None,None,None,1,ctypes.byref(out)):
        raise DownloadError('Windows 无法解密登录状态，请使用本机当前 Windows 账户重新导入。' if decrypt else 'Windows 登录加密失败，未保存登录文件。','waiting_login')
    try:return ctypes.string_at(out.data,out.size)
    finally:kernel.LocalFree(out.data)

def vault_path(app=None):return Path(app or APP)/'runtime'/'private'/'instagram.dpapi'

def import_file(source,app=None):
    source=Path(source)
    if not source.is_file() or source.stat().st_size>MAX_BYTES:raise DownloadError('请选择不超过1MiB的本站 Netscape Cookie 文件','waiting_login')
    try:records=parse_cookies(source.read_text(encoding='utf-8-sig'))
    except (OSError,UnicodeError):raise DownloadError('无法读取登录文件，请使用 UTF-8 Netscape 格式','waiting_login') from None
    protected=crypt(json.dumps({'version':1,'cookies':records},separators=(',',':')).encode())
    target=vault_path(app);target.parent.mkdir(parents=True,exist_ok=True)
    stage=target.with_name('instagram.'+secrets.token_hex(8)+'.new')
    try:
        with stage.open('xb') as f:f.write(protected);f.flush();os.fsync(f.fileno())
        os.replace(stage,target)
    finally:
        if stage.exists():stage.unlink()
    return {'imported':True,'encrypted':True,'cookie_count':len(records)}

def load_cookies(app=None):
    path=vault_path(app)
    if not path.is_file():return {}
    if path.stat().st_size>MAX_BYTES:raise DownloadError('加密登录文件异常，请重新导入','waiting_login')
    try:
        data=json.loads(crypt(path.read_bytes(),True))
        result={x['name']:x['value'] for x in data['cookies'] if x['name'] in ALLOWED_NAMES and isinstance(x['value'],str) and (not x['expires'] or x['expires']>time.time())}
    except (OSError,ValueError,KeyError,TypeError):raise DownloadError('加密登录文件无效，请重新导入','waiting_login') from None
    if not result.get('sessionid'):raise DownloadError('Instagram 登录文件已过期，请重新导入后重试。','waiting_login')
    return result

def status(app=None):
    if not vault_path(app).is_file():return '未导入 Instagram 登录'
    try:load_cookies(app);return 'Instagram 登录已加密保存（网站有效性以实际下载为准）'
    except DownloadError:return 'Instagram 登录不可用，请重新导入'

def forget(app=None):
    path=vault_path(app)
    if path.exists():path.unlink()

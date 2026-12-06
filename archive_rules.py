"""Folder and duplicate identities, without scanning or removing existing media."""
import json
import re
from pathlib import Path
from urllib.parse import urlsplit, parse_qsl, urlencode
from core import safe_name

POSITIVE=re.compile(r'[1-9][0-9]{0,19}')
TRACK_BILI={'spm_id_from','vd_source','share_source','share_medium','share_plat','share_session_id',
            'share_tag','timestamp','unique_k','up_id','bbid','ts','buvid','mid','is_story_h5',
            'plat_id','is_up_choose','tid','from','from_spmid','seid'}


def series_directory(value):
    if not isinstance(value,(tuple,list)) or len(value)!=4:
        raise ValueError('B站归档系列信息无效。')
    uid,kind,num,title=value
    if not all(isinstance(x,str) for x in value) or not (POSITIVE.fullmatch(uid) and POSITIVE.fullmatch(num)) or kind not in ('season','series') or len(title)>500:
        raise ValueError('B站归档系列信息无效。')
    # IDs in the suffix let identically named catalogs remain distinct.
    return ('合集' if kind=='season' else '系列', f'{safe_name(title,32)} [{num}]')


def identity(site,url):
    u=urlsplit(url)
    if site=='bilibili':
        host=(u.hostname or '').lower()
        path=u.path.rstrip('/')
        if host in ('bilibili.com','www.bilibili.com') and re.fullmatch(r'/video/(?:BV[A-Za-z0-9]+|av[0-9]+)',path):
            host='www.bilibili.com'
        pairs=[(k,v) for k,v in parse_qsl(u.query,keep_blank_values=True)
               if k.lower() not in TRACK_BILI and not k.lower().startswith('utm_')]
        return host,path,urlencode(sorted(pairs))
    return url


def same_request(site, requested, previous):
    try:
        old=json.loads(previous)
        def config(o):
            out={k:v for k,v in o.items() if k not in ('rate_kib','bili_series')}
            if site in ('bilibili','youtube'):
                if out.get('mode','all') in ('all','video'):out['mode']='video'
                if not out.get('playlist'):
                    out.pop('limit',None)
                    out['playlist']=False
            return out
        return config(requested)==config(old)
    except (ValueError,TypeError,AttributeError):
        return False


def deliverables_present(row):
    try:
        paths=json.loads(row['result']).get('files')
        root=Path(row['root']).resolve()
        return bool(paths) and all(
            (p:=Path(name)).resolve().is_relative_to(root) and p.is_file() and p.stat().st_size>0
            for name in paths)
    except (OSError,ValueError,TypeError,RuntimeError):
        return False

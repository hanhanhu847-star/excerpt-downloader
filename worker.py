import json,sys,traceback
from pathlib import Path
from common import *

def emit(message,**extra):
    if extra.get('event')=='instagram_metadata_ready':
        print(json.dumps({'event':'instagram_metadata_ready'}),flush=True);return
    if extra.get('event')=='instagram_post':
        print(json.dumps({'event':'instagram_post','message':redact(message),'url':extra['url'],'account':extra['account']},ensure_ascii=False),flush=True);return
    print(json.dumps({'event':'progress','message':redact(message),**{k:v for k,v in extra.items() if k in ('downloaded','total','speed')}},ensure_ascii=False),flush=True)

def run(task):
    if task.get('zhihu_html'):return _run(task)
    direct=domestic_route(task['site'],task['url'])
    label='直连' if direct else '沿用系统网络'
    emit('正在读取来源 · '+label)
    result=_run(task)
    result['network_route']='direct' if direct else 'system'
    result['message']=result.get('message','')+' · '+label
    return result

def _run(task):
    checked_root(task['root']);Path(task['work']).mkdir(parents=True,exist_ok=True)
    site,url=classify(task['url'])
    if site!=task['site'] or site not in ('bilibili','youtube','zhihu','instagram'):
        raise DownloadError('站点与任务不一致或此版本未支持','unsupported')
    task['url']=url
    if site=='zhihu':
        from zhihu_archive import archive
        return archive(task,emit)
    if site=='instagram':
        from instagram_tasks import profile,profile_account
        if profile_account(url):return profile(task,emit)
    from media import run
    return run(task,emit)


if __name__=='__main__':
    try:
        task=json.loads(sys.stdin.read());result=run(task)
        print(json.dumps({'event':'result','state':result.get('queue_state') or ('done' if result['complete'] else 'partial'),**result},ensure_ascii=False,default=str),flush=True)
    except Exception as e:
        print(json.dumps({'event':'result','state':getattr(e,'state',error_state(e)),'complete':False,'files':[],'message':redact(e)},ensure_ascii=False),flush=True)
        sys.exit(1)

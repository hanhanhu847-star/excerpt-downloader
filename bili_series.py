"""Select a public Bilibili series and enqueue only its chosen videos."""
import queue
import re
import threading
import time
from typing import NamedTuple
from urllib.parse import urlsplit
from tkinter import ttk, messagebox
import tkinter as tk
import downloader_ui as ui

from common import redact, route_session, archive_root
from requests.exceptions import RequestException

BASE = 'https://api.bilibili.com'
CAT = '/x/polymer/web-space/seasons_series_list'
UID = re.compile(r'[1-9][0-9]{0,19}')
BV = re.compile(r'BV[0-9A-Za-z]{10}')
SIZE = 20
MAX_PAGES = 80


class Group(NamedTuple):
    uid: str
    kind: str
    id: str
    title: str
    total: int | None


class Video(NamedTuple):
    url: str
    title: str
    date: int


def identifier(value):
    s = str(value)
    if not UID.fullmatch(s):
        raise ValueError('请输入正确的数字 UID / 列表编号。')
    return s


def parse_input(raw):
    raw = raw.strip()
    if UID.fullmatch(raw):
        return raw, None
    u = urlsplit(raw)
    if u.scheme != 'https' or u.netloc.lower() != 'space.bilibili.com':
        raise ValueError('请填数字 UID、B站空间链接或该 UP 主的合集／系列链接。')
    m = re.fullmatch(r'/([1-9][0-9]{0,19})(?:/(?:lists(?:/([1-9][0-9]{0,19}))?|video|upload/video))?/?', u.path)
    if not m:
        raise ValueError('这不是支持的 B站空间或合集／系列链接。')
    if not m[2]:
        return m[1], None
    from urllib.parse import parse_qs
    kind = parse_qs(u.query).get('type', [''])[0]
    if kind not in ('series', 'season'):
        return m[1], None
    return m[1], Group(m[1], kind, m[2], ('合集' if kind == 'season' else '系列')+' '+m[2], None)


def bget(client, path, uid, params):
    url = f'https://space.bilibili.com/{uid}/lists'
    with client.get(BASE+path, params=params, headers={
        'Referer': url, 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    }, timeout=(7, 14), allow_redirects=False) as response:
        if response.status_code in (401,403,412,429) or 300 <= response.status_code < 400:
            raise ValueError(f'B站拒绝本次读取（HTTP {response.status_code}），未加入任何任务。')
        response.raise_for_status()
        raw = response.json()
    if raw.get('code') != 0:
        raise ValueError(f'B站未返回可读取的列表（代码 {raw.get("code")}），未加入任何任务。')
    if not isinstance(raw.get('data'), dict):
        raise ValueError('B站返回的列表格式不完整。')
    return raw['data']


def catalog(uid, get=bget, pause=time.sleep):
    uid = identifier(uid)
    groups = {}
    seen = set()
    with route_session('bilibili') as client:
        for num in range(1, MAX_PAGES+1):
            block = get(client,CAT,uid,{'mid':uid, 'page_num':num,'page_size':SIZE}).get('items_lists')
            if not isinstance(block,dict):
                raise ValueError('B站返回的合集目录格式不完整。')
            page_keys = []
            for kind, name in (('season','seasons_list'),('series','series_list')):
                members = block.get(name, [])
                if not isinstance(members,list):
                    raise ValueError('B站返回的合集目录格式不完整。')
                for row in members:
                    m = row['meta']
                    if identifier(m['mid']) != uid:
                        raise ValueError('目录中出现其他账号的合集，未读取。')
                    ident = identifier(m[kind+'_id'])
                    key = kind, ident
                    page_keys.append(key)
                    total = m.get('total')
                    groups.setdefault(key,Group(uid,kind,ident,str(m.get('name') or ident),
                                                total if type(total) is int and total>=0 else None))
            sig = tuple(sorted(page_keys))
            if not sig:
                return list(groups.values())
            if sig in seen:
                raise ValueError('B站重复返回同一页，目录未能核对完整。')
            seen.add(sig)
            # End on the API-declared terminal page (catalog total is page count).
            pg = block.get('page') or {}
            total = pg.get('total')
            if type(total) is int and 0 < total <= num:
                return list(groups.values())
            if total is None and len(page_keys)<SIZE:
                return list(groups.values())
            pause(.35)
    raise ValueError('目录页数超过安全上限；可直接粘贴单个合集或系列链接。')


def detail(group, get=bget, pause=time.sleep):
    uid, ident = identifier(group.uid), identifier(group.id)
    entries = {}
    scanned = 0
    skipped = 0
    expected = None
    seen = set()
    if group.kind not in ('series','season'):
        raise ValueError('列表类型无效。')
    with route_session('bilibili') as client:
        if group.kind == 'series':
            meta=get(client,'/x/series/series',uid,{'series_id':ident})['meta']
            if identifier(meta['mid']) != uid or identifier(meta['series_id']) != ident:
                raise ValueError('系列不属于该 UID。')
            group=group._replace(title=str(meta.get('name') or group.title))
        for page in range(1,MAX_PAGES+1):
            if group.kind == 'season':
                payload=get(client,'/x/polymer/web-space/seasons_archives_list',uid,
                    {'mid':uid,'season_id':ident,'page_num':page,'page_size':SIZE,'sort_reverse':'false'})
                meta=payload['meta']
                if identifier(meta['mid']) != uid or identifier(meta['season_id']) != ident:
                    raise ValueError('合集不属于该 UID。')
                group=group._replace(title=str(meta.get('name') or group.title))
            else:
                payload=get(client,'/x/series/archives',uid,{'mid':uid,'series_id':ident,'pn':page,'ps':SIZE,'sort':'desc'})
            pager=payload.get('page') or {}
            total=pager.get('total')
            if type(total) is not int or total<0 or (expected is not None and total!=expected):
                raise ValueError('B站没有返回稳定的总数，请重新读取预览。')
            expected=total
            rows=payload.get('archives')
            if not isinstance(rows,list) or (not rows and scanned<expected):
                raise ValueError('B站返回的选定列表不完整；未把部分结果加入队列。')
            signature=tuple(str(x.get('bvid') or x.get('aid')) for x in rows)
            if signature and signature in seen:
                raise ValueError('B站重复返回同一页，未加入任务。')
            seen.add(signature)
            for x in rows:
                if x.get('state',0)!=0 or x.get('ugc_pay') or x.get('is_stein_gate') or x.get('interactive_video'):
                    skipped+=1
                    continue
                bid = str(x.get('bvid') or '')
                aid = str(x.get('aid') or '')
                video_id=bid if BV.fullmatch(bid) else ('av'+aid if UID.fullmatch(aid) else '')
                if not video_id:
                    skipped+=1
                    continue
                date=x.get('pubdate')
                if video_id in entries:
                    skipped+=1
                else:
                    entries[video_id]=Video('https://www.bilibili.com/video/'+video_id,
                      str(x.get('title') or video_id), date if type(date) is int else 0)
            scanned+=len(rows)
            if scanned==expected:
                return group,list(entries.values()),skipped
            if scanned>expected:
                raise ValueError('列表总数在读取期间变化，请重新读取预览。')
            pause(.35)
    raise ValueError('该列表超过安全读取上限，请分开下载。')


def show(root, engine, options, destination, finished):
    dlg=tk.Toplevel(root)
    dlg.title('B站系列批量下载')
    dlg.configure(background=ui.BG)
    dlg.geometry('850x600')
    dlg.minsize(650,440)
    dlg.transient(root)
    frame=ttk.Frame(dlg,padding=14)
    frame.pack(fill='both',expand=True)
    banner=ttk.Frame(frame,style='Hero.TFrame',padding=(15,9))
    banner.pack(fill='x',pady=(0,12))
    ttk.Label(banner,text='BILIBILI  /  COLLECTIONS',style='HeroTag.TLabel').pack(anchor='w')
    ttk.Label(banner,text='B站系列批量',style='HeroTitle.TLabel').pack(anchor='w')
    ttk.Label(banner,text='查找 UP 主  /  预览选定列表  /  只下载选中的视频',style='HeroSub.TLabel').pack(anchor='w')
    top=ttk.Frame(frame)
    top.pack(fill='x')
    text=tk.StringVar()
    status=tk.StringVar(value='输入 UID 或空间链接；也可以直接粘贴某个合集／系列链接。')
    entry=ttk.Entry(top,textvariable=text)
    entry.pack(side='left',fill='x',expand=True)
    combo=ttk.Combobox(frame,state='readonly')
    combo.pack(fill='x',pady=(12,5))
    bottom=ttk.Frame(frame)
    bottom.pack(side='bottom',fill='x')
    ttk.Label(frame,textvariable=status,wraplength=600,style='Muted.TLabel').pack(side='bottom',fill='x',pady=5)
    view=ttk.Frame(frame)
    view.pack(fill='both',expand=True)
    # Make the list a child of its viewport so Tk does not paint a sibling frame over it.
    values=ttk.Treeview(view, columns=('title','video'),show='headings',selectmode='extended')
    ui.table_tags(values)
    values.heading('title',text='视频标题（Ctrl 或 Shift 多选）')
    values.heading('video',text='稿件号')
    values.column('video',width=135,stretch=False)
    scroll=ttk.Scrollbar(view,orient='vertical',command=values.yview)
    scroll.pack(side='right',fill='y')
    values.pack(side='left',fill='both',expand=True)
    values.configure(yscrollcommand=scroll.set)
    state={'groups':[], 'items':[], 'group':None, 'busy':False}
    replies=queue.Queue()

    def clear():
        for i in values.get_children():
            values.delete(i)
        state.update(items=[],group=None)
        enqueue.configure(state='disabled')
        selectall.configure(state='disabled')

    def start(tag,fn,arg):
        if state['busy']: return
        state['busy']=True
        clear()
        load.configure(state='disabled')
        preview.configure(state='disabled')
        status.set('正在读取 B站公开列表…')
        def work():
            try: replies.put((tag,fn(arg),None))
            except RequestException as exc:
                replies.put((tag,None,'暂时连不上 B站；请稍后重试。' if exc.response is None else f'B站返回 HTTP {exc.response.status_code}，未加入任务。'))
            except Exception as exc: replies.put((tag,None,redact(exc)))
        threading.Thread(target=work,daemon=True).start()

    def lookup(event=None):
        if state['busy']: return
        try: uid, direct=parse_input(text.get())
        except ValueError as exc:
            status.set(str(exc));return
        combo.set('')
        combo.configure(values=[])
        state['groups']=[]
        if direct: start('detail',detail,direct)
        else: start('catalog',catalog,uid)

    def peek(event=None):
        i=combo.current()
        if 0<=i<len(state['groups']):
            start('detail',detail,state['groups'][i])

    def select_everything():
        values.selection_set(values.get_children())

    def submit():
        selected=set(values.selection())
        items=[v for ix,v in enumerate(state['items']) if str(ix) in selected]
        if not items:
            status.set('先选择要下载的视频。');return
        try:
            group=state['group']
            opts=dict(options(),mode='video',instagram_profile=False,
                      bili_series=[group.uid,group.kind,group.id,group.title])
            root_path=destination()
            archive_path=archive_root({'root':root_path,'site':'bilibili','bili_series':opts['bili_series']})
        except (ValueError,tk.TclError) as exc:
            status.set(redact(exc));return
        if not messagebox.askyesno('确认加入队列',
            f'{state["group"].title}\n选中 {len(items)} 个投稿，只加入这些视频。\n新文件归档到：{archive_path}',
            parent=dlg):
            return
        created=reused=0
        errors=[]
        for item in items:
            try:
                _,new=engine.add(item.url,root_path,opts)
                created+=int(new)
                reused+=int(not new)
            except Exception as exc: errors.append(redact(exc))
        result=f'新增 {created} 条，跳过重复 {reused} 条'+(f'，失败 {len(errors)} 条：'+errors[0] if errors else '。')
        status.set(result)
        finished(result)
        if created or reused: enqueue.configure(state='disabled')

    def tick():
        try:
            tag, res, err=replies.get_nowait()
        except queue.Empty:
            dlg.after(100,tick);return
        state['busy']=False
        load.configure(state='normal')
        preview.configure(state='normal' if state['groups'] else 'disabled')
        if err:
            status.set(err)
        elif tag=='catalog':
            state['groups']=res
            combo.configure(values=[f'{"合集" if g.kind=="season" else "系列"}｜{g.title}｜{g.total if g.total is not None else "?"} 个｜{g.id}' for g in res])
            if res:
                combo.current(0)
                preview.configure(state='normal')
                status.set(f'找到 {len(res)} 个，选择后点「预览视频」。')
            else: status.set('这个空间没有返回公开合集或系列。')
        else:
            group,items,skipped=res
            state.update(items=items,group=group)
            for ix, video in enumerate(items):
                values.insert('', 'end',iid=str(ix),values=(video.title,video.url.rsplit('/',1)[-1]),tags=ui.tags(ix))
            if items:
                select_everything()
                enqueue.configure(state='normal')
                selectall.configure(state='normal')
            status.set(f'{group.title}：可加入 {len(items)} 个投稿'+(f'，跳过 {skipped} 条重复、不可用或不支持的项目' if skipped else '')+'。')
        dlg.after(100,tick)

    load=ttk.Button(top,text='查找合集／系列',style='Soft.TButton',command=lookup)
    load.pack(side='left',padx=(8,0))
    preview=ttk.Button(bottom,text='预览视频',command=peek,state='disabled')
    preview.pack(side='left')
    selectall=ttk.Button(bottom,text='全选',command=select_everything,state='disabled')
    selectall.pack(side='left',padx=8)
    enqueue=ttk.Button(bottom,text='下载选中视频',style='Accent.TButton',command=submit,state='disabled')
    enqueue.pack(side='right')
    combo.bind('<<ComboboxSelected>>',peek)
    entry.bind('<Return>',lookup)
    entry.focus_set()
    dlg.after(100,tick)

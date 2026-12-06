"""Chinese native Windows UI; no listening web server and no private-library integration."""
import json,os,ctypes,webbrowser
from pathlib import Path
from datetime import datetime
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from common import APP,DEFAULT_ROOT,atomic_json,redact,classify
from queue_engine import Engine,STATES
from retry_parts import partial_reasons,partial_summary,missing_plan
from core import DEFAULT_QUALITY
from clipboard_input import ClipboardLinkText
import downloader_ui as ui

CAPABILITIES='''Windows 预览版 · 支持范围

B站：公开单视频，可选分P与合集；系列入口支持按 UP 主或系列链接预览、勾选。
YouTube：公开单视频及可访问的播放列表；部分格式依赖 FFmpeg 与 Node.js。
知乎：接受单篇回答、专栏文章链接，也可导入 Chrome 保存的完整 HTML。在线读取可能受限；问题批量暂未开放。
Instagram：接受单帖/轮播或明确勾选的主页批量。登录文件由你手动选择；不读取浏览器或要求密码。

可保存来源提供的封面、简介与中英文人工字幕。本工具不生成字幕。
不处理受访问权限限制的内容。遇到限流暂停后再试。
已保存视频仅缺封面或人工字幕时，可点“只重试缺项”。'''


def task_time(value):
    return datetime.fromtimestamp(value).strftime('%Y-%m-%d %H:%M:%S') if value else '—'

def result_time(row):
    if row['state'] in ('queued', 'running'):
        return '—'
    if row['state'] == 'interrupted':
        return '未完成'
    return task_time(row['updated'])

def main():
    ui.enable_native_dpi()
    mutex=None
    if os.name=='nt':
        import hashlib
        ctypes.windll.kernel32.CreateMutexW.restype=ctypes.c_void_p
        mutex=ctypes.windll.kernel32.CreateMutexW(None,False,'Local\\UnifiedForumDownloader_'+hashlib.sha256(str(APP).encode()).hexdigest()[:16])
        if ctypes.windll.kernel32.GetLastError()==183:
            messagebox.showinfo('统一下载器','下载器已经打开，请切换到现有窗口。');return
    root=tk.Tk();root.withdraw();root.title('摘录下载器 · 视频 / 文字 / 图片');ui.size_main_window(root)
    icon = APP/'unified-downloader-ticket-dense-b.ico'
    if not icon.is_file(): icon = APP/'unified-downloader-windows.ico'
    if not icon.is_file(): icon = APP/'unified-downloader.ico'
    if icon.is_file():
        root.iconbitmap(default=str(icon))
        root.iconbitmap(str(icon))
    if os.name == 'nt' and icon.is_file():
        root.withdraw()
        try:
            from windows_taskbar import taskbar_identity
            taskbar_identity(root, icon, APP/'Start.vbs')
        except OSError as exc:
            import logging
            logging.warning('Taskbar icon: %s', exc)
    ui.setup(root)
    engine=Engine();frame=ttk.Frame(root,padding=14);frame.pack(fill='both',expand=True)
    counts=ui.ticket_header(frame,icon)
    form=ttk.Frame(frame,style='Card.TFrame',padding=(14,9));form.pack(fill='x',pady=(14,0))
    ui.section_title(form,'01','添加下载',on_paper=True)
    ttk.Label(form,text='复制网页链接，再点「粘贴链接」。多个链接每行一个。',style='Guide.TLabel').pack(anchor='w',pady=(3,6))
    text=ClipboardLinkText(form,height=2,font=(ui.FONT,12),wrap='word',**ui.text_surface(),on_status=lambda message:info.set(message));text.pack(fill='x')
    controls=ttk.Frame(form,style='Panel.TFrame');controls.pack(fill='x',pady=(7,0))
    top=ttk.Frame(form,style='Panel.TFrame');top.pack(fill='x',pady=(7,0))
    mode=tk.StringVar(value='全部内容');ttk.Label(top,text='内容',style='Panel.TLabel').pack(side='left');ttk.Combobox(top,textvariable=mode,values=['全部内容','视频','文字/简介','图片'],width=12,state='readonly').pack(side='left',padx=6)
    playlist=tk.BooleanVar(value=False);ttk.Checkbutton(top,text='下载分P/播放列表',variable=playlist,style='Panel.TCheckbutton').pack(side='left',padx=8)
    ttk.Label(top,text='最多',style='Panel.TLabel').pack(side='left');limit=tk.IntVar(value=30);ttk.Spinbox(top,from_=1,to=200,textvariable=limit,width=5).pack(side='left');ttk.Label(top,text='项',style='Panel.TLabel').pack(side='left')
    thumb=tk.BooleanVar(value=True);desc=tk.BooleanVar(value=True);subs=tk.BooleanVar(value=False)
    for label,v in [('封面',thumb),('简介/正文',desc),('人工字幕（中/英）',subs)]:ttk.Checkbutton(top,text=label,variable=v,style='Panel.TCheckbutton').pack(side='left',padx=4)
    destrow=ttk.Frame(form,style='Panel.TFrame');destrow.pack(fill='x',pady=(6,0));dest=tk.StringVar(value=str(DEFAULT_ROOT))
    config=APP/'runtime'/'preferences.json'
    try:dest.set(json.loads(config.read_text(encoding='utf-8')).get('output',str(DEFAULT_ROOT)))
    except (OSError,ValueError):pass
    ttk.Label(destrow,text='保存位置',style='Panel.TLabel').pack(side='left');ttk.Entry(destrow,textvariable=dest).pack(side='left',fill='x',expand=True,padx=6)
    def choose():
        p=filedialog.askdirectory(title='选择新增下载的保存位置',initialdir=dest.get())
        if p:dest.set(p)
    ttk.Button(destrow,text='选择…',command=choose).pack(side='left')
    from instagram_session import status as ig_status,import_file as ig_import,forget as ig_forget
    igrow=ttk.Frame(form,style='Panel.TFrame');igrow.pack(fill='x',pady=(6,0))
    igprofile=tk.BooleanVar(value=False)
    ttk.Checkbutton(igrow,text='Instagram 主页批量（全部帖子 + Reels）',variable=igprofile,style='Panel.TCheckbutton').pack(side='left')
    igstate=tk.StringVar(value=ig_status());ttk.Label(igrow,textvariable=igstate,style='PanelMuted.TLabel').pack(side='left',padx=8)
    def ig_login():
        dialog=tk.Toplevel(root);dialog.title('Instagram 登录管理');dialog.geometry('660x250');dialog.transient(root)
        content=ttk.Frame(dialog,padding=18);content.pack(fill='both',expand=True)
        ttk.Label(content,text='仅导入你正常登录 Instagram 后导出的本站 Netscape Cookie 文件。\n不读取其他网站、不要求密码。登录文件用当前 Windows 账户加密保存。\n登录过期或网站要求验证时，请在 Instagram 正常处理后重新导入。',wraplength=620).pack(anchor='w',pady=(0,12))
        def choose_login():
            path=filedialog.askopenfilename(parent=dialog,title='选择 Instagram 的 Netscape Cookie 文件',filetypes=[('Netscape Cookie','*.txt'),('所有文件','*.*')])
            if not path:return
            try:
                ig_import(path);engine.resume_login();igstate.set(ig_status());info.set('Instagram 登录已加密导入；可添加新任务，或选中原失败任务点击重试。');dialog.destroy()
            except Exception as e:messagebox.showerror('导入未完成',redact(e),parent=dialog)
        def remove_login():
            if messagebox.askyesno('移除本机登录','删除本工具保存的 Instagram 加密登录副本？原始文件和下载内容不受影响。',parent=dialog):
                ig_forget();igstate.set(ig_status());dialog.destroy()
        ttk.Button(content,text='选择登录文件并加密导入',command=choose_login).pack(anchor='w',pady=5)
        ttk.Button(content,text='打开 Instagram 正常登录',command=lambda:webbrowser.open('https://www.instagram.com/')).pack(anchor='w',pady=5)
        ttk.Button(content,text='移除本工具的登录副本',command=remove_login).pack(anchor='w',pady=5)
    ttk.Button(igrow,text='Instagram 登录…',command=ig_login).pack(side='right')
    destrow.pack_configure(after=controls)
    info=tk.StringVar(value='需要字幕时勾选「人工字幕（中/英）」，只保存源站提供的字幕。')
    def options():return {'mode':{'全部内容':'all','视频':'video','文字/简介':'text','图片':'images'}[mode.get()],'playlist':playlist.get(),'limit':limit.get(),'quality':DEFAULT_QUALITY,'thumbnail':thumb.get(),'description':desc.get(),'subtitles':subs.get(),'rate_kib':rate.get(),'instagram_profile':igprofile.get()}
    def add():
        values=[x.strip() for x in text.get('1.0','end').splitlines() if x.strip()]
        if not values:messagebox.showinfo('添加链接','请先粘贴一个或多个具体页面链接。');return
        errors=[];created=0;reused=0
        for value in values[:100]:
            try:
                _,new=engine.add(value,dest.get(),options());created+=int(new);reused+=int(not new)
            except Exception as e:errors.append(redact(e))
        if len(values)>100:errors.append('单次最多100条，多出的链接未加入')
        if created or reused:atomic_json(config,{'output':dest.get()})
        info.set(f'新增 {created} 条，跳过重复 {reused} 条。'+('；'.join(errors) if errors else ''))
        if errors:messagebox.showwarning('部分链接未加入','\n'.join(errors[:5]))
        refresh()
    ttk.Button(controls,text='粘贴链接',command=text.paste_replace).pack(side='left',padx=(0,8))
    ttk.Button(controls,text='开始下载',style='Accent.TButton',command=add).pack(side='left')
    def zhihu_import():
        p=filedialog.askopenfilename(parent=root,title='选择 Chrome 保存的知乎网页',filetypes=[('保存的网页','*.html *.htm')])
        if not p:return
        try:
            _,created=engine.add('',dest.get(),options(),zhihu_html=p)
            if created:atomic_json(config,{'output':dest.get()})
            info.set('已加入本地知乎网页，不会联网。' if created else '同一个本地网页已在队列。')
            refresh()
        except Exception as exc:
            messagebox.showerror('知乎网页没有导入',redact(exc),parent=root)
    ttk.Button(controls,text='导入知乎网页…',command=zhihu_import).pack(side='left',padx=8)
    def open_bili_series():
        from bili_series import show
        def update_series(message):
            info.set(message)
            refresh()
        show(root,engine,options,dest.get,update_series)
    ttk.Button(destrow,text='B站系列批量…',style='Soft.TButton',command=open_bili_series).pack(side='left',padx=(8,0))
    ttk.Label(controls,text='限速 KiB/s（0 不限）',style='PanelMuted.TLabel').pack(side='left',padx=(10,3));rate=tk.IntVar(value=0);ttk.Spinbox(controls,from_=0,to=1048576,textvariable=rate,width=7).pack(side='left')
    ttk.Button(controls,text='支持范围',command=lambda:messagebox.showinfo('能力与限制',CAPABILITIES)).pack(side='right')
    ttk.Label(form,textvariable=info,style='PanelMuted.TLabel',wraplength=800).pack(anchor='w',pady=(5,0))
    heading=ttk.Frame(frame);heading.pack(fill='x',pady=(10,6))
    ui.section_title(heading,'02','下载队列',side='left')
    ttk.Label(frame,text='完成后选中任务，再点下方「打开结果文件夹」。',style='Muted.TLabel').pack(anchor='w',pady=(0,5))
    list_frame=ttk.Frame(frame,style='Panel.TFrame');list_frame.pack(fill='both',expand=True)
    list_frame.grid_rowconfigure(0,weight=1);list_frame.grid_columnconfigure(0,weight=1)
    columns=('site','state','created','finished','message','url')
    table=ttk.Treeview(list_frame,columns=columns,show='headings',height=3,selectmode='browse')
    table['displaycolumns']=('site','state','message','created','finished','url')
    ui.table_tags(table)
    for c,title,width in [('site','站点',88),('state','状态',99),('created','添加时间',154),('finished','结果时间',154),('message','进度 / 结果',280),('url','来源',320)]:
        table.heading(c,text=title);table.column(c,width=ui.pixels(root,width+10 if c in ('created','finished') else width),minwidth=ui.pixels(root,150 if c in ('created','finished') else 60),stretch=c in ('message','url'))
    vscroll=ttk.Scrollbar(list_frame,orient='vertical',command=table.yview)
    hscroll=ttk.Scrollbar(list_frame,orient='horizontal',command=table.xview)
    table.configure(yscrollcommand=vscroll.set,xscrollcommand=hscroll.set)
    table.grid(row=0,column=0,sticky='nsew')
    vscroll.grid(row=0,column=1,sticky='ns');hscroll.grid(row=1,column=0,sticky='ew')
    detail_frame=ttk.Frame(frame,style='Panel.TFrame')
    detail_frame.pack(fill='x',side='bottom',before=list_frame,pady=(7,6))
    details=tk.Text(detail_frame,height=4,wrap='word',font=(ui.FONT,11),state='disabled',**ui.text_surface())
    detail_scroll=ttk.Scrollbar(detail_frame,orient='vertical',command=details.yview)
    details.configure(yscrollcommand=detail_scroll.set)
    detail_scroll.pack(side='right',fill='y')
    details.pack(side='left',fill='both',expand=True)
    last_detail=object()
    def selected():
        ids=table.selection();return engine.get(ids[0]) if ids else None
    def stop_downloads(batch=False):
        try:
            row=selected() if batch else None
            if batch and not row:
                info.set('请选中 Instagram 主页或该批次的任意帖子。')
                return
            count=engine.stop_tasks(row['id'] if row else None,batch=batch)
            info.set(f'已终止 {count} 条任务，已下载的文件保留。' if count else '没有需要终止的任务。')
        except Exception as exc:
            messagebox.showerror('终止任务',redact(exc))
        refresh()
    stop_all=ttk.Button(heading,text='终止全部任务',style='Danger.TButton',command=stop_downloads)
    stop_all.pack(side='right')
    ttk.Button(heading,text='终止选中批次',command=lambda:stop_downloads(True)).pack(side='right',padx=8)
    def show_detail(event=None):
        nonlocal last_detail
        row=selected()
        key=(row['id'],row['state'],row['updated'],row['message'],row['result']) if row else None
        if key==last_detail:return
        last_detail=key
        details.configure(state='normal');details.delete('1.0','end')
        retry_missing_button.configure(state='normal' if row and missing_plan(row,json.loads(row['options'])) else 'disabled')
        if not row: details.insert('end','选中一条任务，这里显示来源、完整进度和保存位置。')
        if row:
            result=json.loads(row['result'])
            summary=partial_summary(row) if row['state']=='partial' else row['message']
            reasons=[redact(x) for x in partial_reasons(row)] if row['state']=='partial' else []
            details.insert('end',row['url']+'\n'+summary+'\n保存位置：'+result.get('folder',row['root'])+'\n'+'\n'.join(reasons+result.get('warnings',[])))
            details.insert('end',f"\n添加时间：{task_time(row['created'])}　结果时间：{result_time(row)}（本机时间）")
        details.configure(state='disabled')
    table.bind('<<TreeviewSelect>>',show_detail)
    buttons=ttk.Frame(frame);buttons.pack(fill='x',side='bottom',before=detail_frame)
    def action(kind):
        row=selected()
        if not row:messagebox.showinfo('选择任务','请先点选一条任务。');return
        try:
            if kind=='retry':engine.retry(row['id'])
            elif kind=='retry_missing':engine.retry(row['id'],only_missing=True)
            elif kind=='cancel':engine.cancel(row['id'])
            else:
                folder=Path(json.loads(row['result']).get('folder',row['root']))
                if not folder.exists():folder=Path(row['root'])
                os.startfile(str(folder))
            refresh()
        except Exception as e:messagebox.showerror('操作未完成',redact(e))
    for label,kind in [('打开结果文件夹','folder'),('重试选中任务','retry'),('取消选中任务','cancel')]:ttk.Button(buttons,text=label,command=lambda k=kind:action(k)).pack(side='left',padx=(0,8))
    retry_missing_button=ttk.Button(buttons,text='只重试缺项',state='disabled',command=lambda:action('retry_missing'))
    retry_missing_button.pack(side='left',padx=(0,8))
    def refresh():
        rows=engine.rows()
        for key in counts:
            counts[key].set(str(sum(row['state']==key for row in rows)))
        active=sum(row['state'] in ('queued','running') for row in rows)
        stop_all.configure(text=f'终止全部任务（{active}）',state='normal' if active else 'disabled')
        old=list(table.get_children())
        oldset=set(old)
        top_fraction=table.yview()[0]
        first_visible=round(top_fraction*len(old))
        new_ids=[row['id'] for row in rows]
        for ix,row in enumerate(rows):
            message=row['message']
            if row['state']=='partial':message=partial_summary(row)
            values=(row['site'],STATES.get(row['state'],row['state']),task_time(row['created']),result_time(row),message,row['url'])
            tag=ui.tags(ix,row['state'])
            if row['id'] in oldset:
                if tuple(map(str,table.item(row['id'],'values')))!=values or tuple(table.item(row['id'],'tags'))!=tag:
                    table.item(row['id'],values=values,tags=tag)
            else:table.insert('',ix,iid=row['id'],values=values,tags=tag)
        if old and new_ids!=old and 0<first_visible<len(old) and old[first_visible] in new_ids:
            table.yview_moveto(new_ids.index(old[first_visible])/len(new_ids))
        show_detail()
    def tick():refresh();root.after(1000,tick)
    def close():
        running=any(x['state'] in ('running','queued') for x in engine.rows())
        if running and not messagebox.askyesno('退出下载器','正在运行的任务会取消，临时文件保留；排队任务下次启动继续。确定退出？'):return
        engine.close();root.destroy()
    root.protocol('WM_DELETE_WINDOW',close);root.deiconify();tick();root.mainloop()
    if mutex:ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(mutex))

if __name__=='__main__':main()

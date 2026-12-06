import hashlib,json,os,sqlite3,subprocess,sys,threading,time,uuid
from pathlib import Path
from common import *
from retry_parts import missing_plan
from archive_rules import series_directory, identity, same_request, deliverables_present

STATES={'queued':'排队中','running':'下载中','done':'完成','partial':'部分保存','failed':'失败','waiting_login':'等待登录','restricted':'受限','rate_limited':'限流，请稍后重试','unsupported':'尚不支持','no_space':'空间不足','cancelled':'已取消','interrupted':'上次中断，待重试'}
STATES['expanded']='主页已展开，查看子任务'
class Engine:
    def __init__(self,runtime=None,parallel=2,start=True):
        self.runtime=Path(runtime or APP/'runtime');self.runtime.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.runtime/'queue.sqlite3',check_same_thread=False);self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL');self.lock=threading.RLock();self.stop_event=threading.Event();self.processes={}
        self.parallel=max(1,min(2,parallel))
        self.login_paused=set();self.site_next={}
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,key TEXT UNIQUE,site TEXT,url TEXT,root TEXT,options TEXT,state TEXT,message TEXT,result TEXT,created REAL,updated REAL,retry_after REAL DEFAULT 0)')
        if 'retry_missing' not in {r[1] for r in self.db.execute('PRAGMA table_info(jobs)')}:
            self.db.execute('ALTER TABLE jobs ADD COLUMN retry_missing INTEGER NOT NULL DEFAULT 0')
        self.db.execute("UPDATE jobs SET state='interrupted',message='上次程序退出时任务未完成；可重试，已验证文件不会覆盖' WHERE state='running'");self.db.commit()
        self.threads=[]
        if start:
            for n in range(self.parallel):
                t=threading.Thread(target=self.loop,name=f'download-{n}',daemon=True);t.start();self.threads.append(t)
    def rows(self):
        with self.lock:return [dict(x) for x in self.db.execute('SELECT * FROM jobs ORDER BY created DESC')]
    def get(self,ident):
        with self.lock:
            row=self.db.execute('SELECT * FROM jobs WHERE id=?',(ident,)).fetchone()
            return dict(row) if row else None
    def add(self,url,root,options=None,*,zhihu_html=None):
        root=str(checked_root(root));options=dict(options or {})
        # Only product options may reach persistence. No tokens, headers, cookies or proxy credentials.
        allowed=('mode','playlist','limit','quality','description','thumbnail','subtitles','rate_kib','instagram_profile','instagram_account','instagram_batch','bili_series')
        options={k:v for k,v in options.items() if k in allowed}
        options['limit']=max(1,min(200,int(options.get('limit',30))))
        options['rate_kib']=max(0,min(1048576,int(options.get('rate_kib',0))))
        if options.get('mode','all') not in ('all','text','images','video'):raise DownloadError('内容类型无效')
        if zhihu_html:
            from zhihu_archive import saved_source
            path=Path(zhihu_html).resolve()
            if not path.is_file() or path.suffix.lower() not in ('.html','.htm'):
                raise DownloadError('请选择 Chrome 保存的知乎 HTML/HTM 网页')
            site,url=classify(saved_source(path))
            if site!='zhihu':raise DownloadError('所选文件不是知乎回答或专栏文章')
            options['zhihu_html']=str(path)
        else:site,url=classify(url)
        if site not in ('bilibili','youtube','zhihu','instagram'):
            raise DownloadError('本版仅支持 B站、知乎、YouTube 与 Instagram','unsupported')
        if site=='bilibili' and 'bili_series' in options:
            try: series_directory(options['bili_series'])
            except ValueError as exc: raise DownloadError(str(exc)) from exc
        else: options.pop('bili_series',None)
        if site=='instagram':
            from instagram_tasks import profile_account,USER
            if profile_account(url) and not options.get('instagram_profile'):raise DownloadError('账号主页请先勾选“Instagram 主页批量”，再加入队列','unsupported')
            if options.get('instagram_account') and not USER.fullmatch(options['instagram_account']):raise DownloadError('Instagram 归档账号无效')
            if options.get('instagram_batch') and not re.fullmatch('[0-9a-f]{12}',options['instagram_batch']):raise DownloadError('Instagram 批次标识无效')
            if not profile_account(url):options.pop('instagram_profile',None)
        else:options.pop('instagram_profile',None);options.pop('instagram_account',None);options.pop('instagram_batch',None)
        raw=json.dumps({'url':url,'root':root,'options':options},sort_keys=True,ensure_ascii=False)
        key=hashlib.sha256(raw.encode()).hexdigest()
        with self.lock:
            old=self.db.execute('SELECT * FROM jobs WHERE key=?',(key,)).fetchone()
            if old:
                if old['state']=='done' and not deliverables_present(old):
                    self._retry(old['id'])
                    return old['id'],True
                return old['id'],False
            if site!='instagram':
                lookup=identity(site,url)
                candidates=self.db.execute("""SELECT * FROM jobs WHERE site=? AND root=? COLLATE NOCASE
                    AND state IN ('queued','running','done') ORDER BY created DESC""",(site,root))
                for row in candidates:
                    if identity(site,row['url']) != lookup or not same_request(site,options,row['options']):
                        continue
                    if row['state']!='done' or deliverables_present(row):
                        return row['id'],False
            ident=uuid.uuid4().hex[:12];now_=time.time()
            self.db.execute('INSERT INTO jobs(id,key,site,url,root,options,state,message,result,created,updated,retry_after) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(ident,key,site,url,root,json.dumps(options,ensure_ascii=False),'queued','等待处理','{}',now_,now_,0));self.db.commit()
        return ident,True
    def update(self,ident,**fields):
        allowed={'state','message','result','retry_after','retry_missing'}
        assert set(fields)<=allowed
        fields['updated']=time.time()
        with self.lock:
            self.db.execute('UPDATE jobs SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',list(fields.values())+[ident]);self.db.commit()
    def retry(self,ident,*,only_missing=False):
        with self.lock:
            if ident in self.processes:
                raise DownloadError('任务正在收尾，请稍后重试')
            return self._retry(ident,only_missing=only_missing)
    def _retry(self,ident,*,only_missing=False):
        row=self.get(ident)
        if not row:raise DownloadError('任务不存在')
        if row['state'] in ('running','queued'):return
        if row['retry_after']>time.time():raise DownloadError(f'网站限流退避中，请在 {int(row["retry_after"]-time.time())} 秒后再重试','rate_limited')
        if only_missing and missing_plan(row,json.loads(row['options'])) is None:
            raise DownloadError('只重试缺项适用于视频已保存、仅封面或字幕缺失的单视频。此任务可用“重试选中任务”。')
        self.resume_login(row['site'])
        self.update(ident,state='queued',retry_missing=int(only_missing),
                    message='已排队，只补存缺失的封面或字幕' if only_missing else '重新排队；只有底层支持的媒体分片可续传')
    def resume_login(self,site='instagram'):
        with self.lock:self.login_paused.discard(site)
    def cancel(self,ident):
        return self.stop_tasks(ident)

    def stop_tasks(self, ident=None, *, batch=False):
        """Freeze the selection and cancel it before another worker can claim a row."""
        with self.lock:
            parent = None
            if ident is not None:
                selected = self.get(ident)
                if not selected:
                    return 0
                options = json.loads(selected['options'])
                if selected['site']=='instagram':
                    if options.get('instagram_profile'):
                        parent = ident
                    elif batch:
                        parent = options.get('instagram_batch')
                if batch and not parent:
                    raise DownloadError('请选中 Instagram 主页任务或该主页下的任意帖子。')
            targets = []
            groups = set()
            for row in self.db.execute("SELECT id,site,options FROM jobs WHERE state IN ('queued','running')"):
                owner = json.loads(row['options']).get('instagram_batch') if row['site']=='instagram' else None
                if ident is None or row['id'] in (ident,parent) or (parent and owner==parent):
                    targets.append(row['id'])
                    if owner:
                        groups.add(owner)
            if not targets:
                return 0
            if parent or ident is None:
                targets.extend(r['id'] for r in self.db.execute(
                    "SELECT id FROM jobs WHERE site='instagram' AND state='expanded'") if r['id'] in groups)
            with self.db:
                self.db.executemany("UPDATE jobs SET state='cancelled',message=?,updated=? WHERE id=? "
                                    "AND state IN ('queued','running','expanded')",
                                    [('已终止，已保存文件和临时分片保留',time.time(),key) for key in targets])
            workers = [self.processes[key] for key in targets if key in self.processes]
        for proc in workers:
            if proc.poll() is not None:
                continue
            if os.name=='nt':
                subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],
                               capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
            if proc.poll() is None:
                proc.terminate()
        return len(targets)

    def claim(self):
        with self.lock:
            counts=dict(self.db.execute("SELECT site,COUNT(*) FROM jobs WHERE state='running' GROUP BY site"))
            if sum(counts.values())>=self.parallel:return None
            cooling={r[0] for r in self.db.execute('SELECT DISTINCT site FROM jobs WHERE retry_after>?',(time.time(),))}
            for row in self.db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created"):
                site=row['site'];limit=2 if site in ('youtube','bilibili') else 1
                if site in self.login_paused or self.site_next.get(site,0)>time.monotonic():continue
                if site in cooling or counts.get(site,0)>=limit:continue
                row=dict(row);self.update(row['id'],state='running',message='正在读取来源信息');return row
            return None
    def loop(self):
        while not self.stop_event.wait(.35):
            row=self.claim()
            if row:
                try:self.execute(row)
                except Exception as e:
                    if self.get(row['id'])['state']!='cancelled':self.update(row['id'],state=error_state(e),message=redact(e))
    def execute(self,row):
        ident=row['id'];task=json.loads(row['options']);task.update(site=row['site'],url=row['url'],root=row['root'],app=str(APP),work=str(self.runtime/'work'/ident))
        if self.get(ident)['state']=='cancelled':return
        selective = bool(row.get('retry_missing'))
        if selective:
            plan = missing_plan({**row,'state':'partial'},task)
            if plan is None:
                self.update(ident,state='partial',retry_missing=0,message='已有文件已变更，未补下载；请先检查结果目录')
                return
            task['retry_attachments']=plan
        env=os.environ.copy();env.update(PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
        p=subprocess.Popen([sys.executable,'-X','utf8','-B',str(APP/'worker.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',env=env,cwd=APP,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        with self.lock:self.processes[ident]=p
        if self.get(ident)['state']=='cancelled':
            p.kill();p.wait();p.stdin.close();p.stdout.close()
            with self.lock:self.processes.pop(ident,None)
            return
        result=None;metadata_ready=None
        try:
            p.stdin.write(json.dumps(task,ensure_ascii=False));p.stdin.close()
            for line in p.stdout:
                try:event=json.loads(line)
                except (ValueError,TypeError):continue
                if self.get(ident)['state']=='cancelled':continue
                if event.get('event')=='instagram_metadata_ready':
                    if row['site']=='instagram' and not task.get('instagram_profile'):metadata_ready=time.monotonic()
                elif event.get('event')=='progress':
                    message=event.get('message','')
                    if event.get('total') and event.get('downloaded') is not None:message+=f' {event["downloaded"]/event["total"]:.1%}'
                    speed=event.get('speed')
                    if isinstance(speed,(int,float)) and speed>0:message+=f' · {speed/1048576:.2f} MiB/s'
                    with self.lock:
                        if self.get(ident)['state']=='running':self.update(ident,message=redact(message))
                elif event.get('event')=='instagram_post':
                    with self.lock:
                        if self.get(ident)['state']!='running':continue
                        from instagram_tasks import profile_account
                        if row['site']!='instagram' or not profile_account(row['url']):raise DownloadError('非主页任务不能展开其他帖子')
                        child_site,child_url=classify(event.get('url',''))
                        if child_site!='instagram' or profile_account(child_url):raise DownloadError('主页子任务必须是具体 Instagram 帖子')
                        child=json.loads(row['options']);child.pop('instagram_profile',None);child['instagram_account']=profile_account(row['url']);child['instagram_batch']=ident
                        child_id,created=self.add(child_url,row['root'],child)
                        if not created:
                            previous=self.get(child_id)
                            if previous['state'] in ('cancelled','interrupted','failed','waiting_login','partial','restricted') and previous['retry_after']<=time.time():self.retry(child_id)
                        self.update(ident,message=redact(event.get('message','正在展开主页')))
                elif event.get('event')=='result':result=event
            p.wait()
            if self.get(ident)['state']=='cancelled':return
            if selective and (not result or result.get('state') not in ('done','partial')):
                previous = json.loads(row['result'])
                previous['message']='补下载未完成；原文件保留'
                previous['warnings']=[redact((result or {}).get('message','工作进程意外退出'))]
                previous['rate_limited']=(result or {}).get('state')=='rate_limited'
                self.finish(ident,row['site'],'partial',previous,metadata_ready)
                return
            if not result:self.update(ident,state='failed',message='工作进程意外退出；临时文件保留，可重试');return
            state=result.get('state','failed')
            if state not in STATES:state='failed'
            if state=='expanded' and result.get('kind')!='instagram_profile':state='failed';result['message']='任务类型与主页展开结果不一致'
            if state in ('done','partial','expanded'):
                paths=result.get('files',[])
                if not paths or any(not Path(x).is_file() or not Path(x).resolve().is_relative_to(Path(row['root']).resolve()) for x in paths):state='failed';result['message']='结果文件未通过存在性/保存目录检查'
            self.finish(ident,row['site'],state,result,metadata_ready)
        finally:
            if p.stdout:p.stdout.close()
            with self.lock:self.processes.pop(ident,None)
    def finish(self,ident,site,state,result,metadata_ready):
        # Set the gate before another queue thread can claim the next job.
        with self.lock:
            if self.get(ident)['state']=='cancelled':return
            limited=state=='rate_limited' or bool(result.get('rate_limited'))
            if site=='instagram':
                blocked=state in ('waiting_login','restricted') or result.get('waiting_login') or any(
                    error_state(f.get('error','')) in ('waiting_login','restricted') for f in result.get('failures',[]) if isinstance(f,dict))
                end=time.monotonic()
                since=metadata_ready if state=='done' and not limited and not blocked and metadata_ready is not None else end
                self.site_next[site]=max(end,since+6)
                if blocked:self.login_paused.add(site)
            self.update(ident,state=state,message=redact(result.get('message','')),result=json.dumps(result,ensure_ascii=False),retry_missing=0,retry_after=time.time()+900 if limited else 0)
    def close(self):
        self.stop_event.set()
        for row in self.rows():
            if row['state']=='running':self.cancel(row['id'])
        for t in self.threads:t.join(timeout=5)
        with self.lock:self.db.close()

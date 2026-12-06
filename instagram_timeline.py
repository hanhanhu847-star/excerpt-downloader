"""Regenerate a local chronological view without moving or renaming media."""
import html,json,os,tempfile
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import quote,urlsplit

MARKER='<!-- HAN-INSTAGRAM-TIMELINE-V1 -->'

def timestamp(value):
    try:
        d=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        if d.tzinfo is None:d=d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except (TypeError,ValueError,OverflowError):return None

def build_timeline(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    metadata={};manifests={}
    for p in (folder/'言论').glob('*.json'):
        try:d=json.loads(p.read_text(encoding='utf-8'))
        except (OSError,ValueError):continue
        source=d.get('source','')
        if not isinstance(source,str) or urlsplit(source).hostname!='www.instagram.com':continue
        table=manifests if 'expected_media_count' in d else metadata
        if source not in table or str(d.get('downloaded_at',''))>str(table[source].get('downloaded_at','')):table[source]=d
    entries=[]
    for source,d in metadata.items():
        m=manifests.get(source,{});stamp=timestamp(d.get('published'))
        media=[]
        for item in sorted(m.get('media',[]),key=lambda x:x.get('index',0)):
            for file in item.get('files',[]):
                try:
                    p=Path(file['path']).resolve();relative=p.relative_to(folder.resolve())
                    if p.is_file():media.append((item['index'],item['kind'],quote(relative.as_posix()),p.name))
                except (KeyError,ValueError,OSError):pass
        entries.append({'stamp':stamp,'data':d,'manifest':m,'media':media,'source':source})
    entries.sort(key=lambda x:(x['stamp'] is None,x['stamp'] or 0,x['source']))
    indexes=[]
    for p in folder.glob('主页索引*.json'):
        try:indexes.append(json.loads(p.read_text(encoding='utf-8')))
        except (OSError,ValueError):pass
    index=max(indexes,key=lambda x:x.get('created_at','')) if indexes else {}
    expected=index.get('reported_profile_count');listed=index.get('post_count')
    warning=(f'主页显示 {expected} 篇，目前列出 {listed} 篇，仍有数量缺口。' if isinstance(expected,int) and isinstance(listed,int) and expected>listed else '')
    if index and not index.get('enumeration_complete'):warning+=' 主页枚举尚未确认完整。'
    esc=lambda x:html.escape(str(x or ''))
    cards=[]
    for entry in entries:
        d=entry['data'];m=entry['manifest']
        status='所选内容已保存' if m.get('complete') else '未完整保存，请检查队列'
        links=''.join(f'<li><a href="{esc(href)}">{i:02d} · {"视频" if kind=="video" else "图片"} · {esc(name)}</a></li>' for i,kind,href,name in entry['media'])
        cards.append(f'<article><time>{esc(d.get("published_display") or "发布时间未取得")}</time><span class="status">{status}</span><h2>{esc(d.get("title"))}</h2><p>作者：{esc(d.get("author"))} · <a href="{esc(entry["source"])}">原帖</a></p><details><summary>完整发帖内容</summary><p class="caption">{esc(d.get("description") if d.get("description") is not None else "正文未取得")}</p></details><ol>{links}</ol></article>')
    doc=MARKER+f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>@{esc(folder.name)} · 发布时间轴</title>
<style>body{{max-width:1000px;margin:40px auto;padding:0 22px;font:16px/1.7 "Segoe UI","Microsoft YaHei",sans-serif;color:#223047;background:#f3f5f8}}h1{{font-size:28px}}h2{{font-size:20px;overflow-wrap:anywhere}}article{{background:white;border-left:4px solid #3774b5;padding:20px;margin:20px 0;border-radius:6px}}time{{font-weight:700}}.status{{float:right;color:#526374}}.caption{{white-space:pre-wrap;overflow-wrap:anywhere}}a{{color:#1e609c;overflow-wrap:anywhere}}.warning{{color:#91451a}}ol{{padding-left:20px}}</style>
<h1>@{esc(folder.name)} · 发布时间轴</h1><p>从旧到新排列 · 北京时间 · 已保存正文记录 {len(entries)} 篇</p><p class="warning">{esc(warning)}</p><p>照片和视频按帖子内原始序号链接。此页是本地索引，刷新页面即可看到新保存的内容；历史文件保持原位。</p>{''.join(cards) or '<p>已开始读取主页，等待帖子保存。</p>'}</html>'''
    target=folder/'时间轴.html'
    if target.exists() and not target.read_text(encoding='utf-8',errors='replace').startswith(MARKER):target=folder/'下载器生成的时间轴.html'
    if target.exists() and not target.read_text(encoding='utf-8',errors='replace').startswith(MARKER):raise ValueError('时间轴文件名被其他文件占用，未覆盖')
    with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=folder,prefix='.timeline-',suffix='.tmp',delete=False) as f:
        f.write(doc);f.flush();os.fsync(f.fileno());temp=Path(f.name)
    try:os.replace(temp,target)
    finally:
        if temp.exists():temp.unlink()
    return target

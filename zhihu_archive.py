"""Archive only a selected Zhihu answer/article, optionally from a user-saved HTML file."""
import hashlib
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup
from docx import Document
from docx.shared import Inches
from PIL import Image

from common import DownloadError, FOLDERS, classify, fetch, now, redact, safe_name, session, sha256, store_bytes

MAX_HTML = 32 * 1024 * 1024
MAX_IMAGE = 48 * 1024 * 1024
SUFFIX = {'JPEG': '.jpg', 'PNG': '.png', 'WEBP': '.webp', 'GIF': '.gif', 'AVIF': '.avif'}


def _source(url):
    site, out = classify(url)
    if site != 'zhihu':
        raise DownloadError('请选择知乎回答或专栏文章。', 'unsupported')
    return out


def _saved_url(head):
    m = re.search(rb'saved from url=\([0-9]{4,6}\)(https?://[^\s<>]+)', head, re.I)
    if not m:
        raise DownloadError('没有找到浏览器保存的原始链接。请从具体回答或专栏文章用 Chrome「网页，全部」保存。', 'unsupported')
    return _source(m.group(1).decode('ascii'))


def saved_source(path):
    p = Path(path).resolve(strict=True)
    if p.suffix.lower() not in ('.html', '.htm') or not p.is_file():
        raise DownloadError('请选择本地保存的 HTML 网页。', 'unsupported')
    if p.stat().st_size > MAX_HTML:
        raise DownloadError('HTML 超过 32 MiB，未导入。', 'unsupported')
    with p.open('rb') as f:
        return _saved_url(f.read(8192))


def _asset(container, src):
    if not container or not src:
        return None
    raw = urlsplit(src)
    if raw.scheme or raw.netloc or raw.query or raw.fragment:
        return None
    rel = Path(unquote(raw.path))
    if rel.is_absolute() or rel.drive or '..' in rel.parts:
        return None
    root = container.with_name(container.stem + '_files')
    candidate = container.parent / rel
    try:
        if root.is_symlink() or root.is_junction():
            return None
        boundary = root.resolve(strict=True)
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(boundary) or not resolved.is_file():
            return None
        for part in (candidate, *candidate.parents):
            if part == root.parent:
                break
            if part.is_symlink() or part.is_junction():
                return None
        if resolved.stat().st_size > MAX_IMAGE:
            return None
        return resolved
    except OSError:
        return None


def _remote_img(u, base):
    url = urljoin(base, u or '')
    p = urlsplit(url)
    h = p.hostname or ''
    if p.scheme == 'https' and (h.endswith('.zhimg.com') or h == 'zhimg.com') and not p.username and not p.password:
        return url
    return None


def parse(raw, target, saved=None):
    soup = BeautifulSoup(raw, 'html.parser')
    p = urlsplit(target)
    aid = re.search(r'/answer/([0-9]+)$', p.path)
    if aid:
        def matches(n):
            if n.get('name') == aid[1]:
                return True
            return any(re.search(r'/answer/' + aid[1] + r'/?$', item.get('content','') or item.get('href',''))
                       for item in n.select('[itemprop=url]'))
        hits = [n for n in soup.select('.AnswerItem') if matches(n)]
        if len(hits) != 1:
            raise DownloadError('没有唯一找到链接指向的回答，不保存同页的其他答案。', 'restricted')
        scope = hits[0]
        title = soup.select_one('h1.QuestionHeader-title')
        body = scope.select_one('.RichContent-inner .RichText.ztext')
    else:
        refs = [(n.get('href') or n.get('content') or '') for n in soup.select('link[rel=canonical],meta[property="og:url"]')]
        if refs and not any(urlsplit(ref).path.rstrip('/') == p.path for ref in refs):
            raise DownloadError('文章与原链接不一致。', 'restricted')
        scope = soup.select_one('article.Post-Main, main, article') or soup
        title = scope.select_one('h1.Post-Title') or soup.select_one('h1.Post-Title')
        body = scope.select_one('.Post-RichTextContainer .RichText.ztext,.Post-RichTextContainer')
    if title is None or body is None or scope.select_one('.ContentItem-more,.RichContent-collapsedText'):
        raise DownloadError('未取得完整正文，可能是折叠、登录验证或页面改版。', 'restricted')
    if not body.get_text(strip=True) and not body.select_one('img'):
        raise DownloadError('正文为空。', 'restricted')
    for e in body.select('script,style,noscript,iframe,form,.RichContent-actions,.comment,.Comments-container'):
        e.decompose()
    pictures = []
    for img in body.select('img'):
        src = img.get('src','')
        remote = _remote_img(img.get('data-original') or img.get('data-actualsrc') or img.get('data-src') or src, target)
        if not saved and remote is None and src.startswith('data:'):
            img.decompose()
            continue
        pictures.append((remote, _asset(saved,src)))
    author = scope.select_one('.AuthorInfo-name,[itemprop=author] [itemprop=name]')
    stamp = scope.select_one('[itemprop=datePublished],time[datetime],.ContentItem-time')
    votes = scope.select_one('[itemprop=upvoteCount]')
    vs = votes.get('content','') if votes else ''
    return {
        'title': title.get_text(' ',strip=True),
        'author': (author.get('content') or author.get_text(' ',strip=True)) if author else None,
        'published': (stamp.get('content') or stamp.get('datetime') or stamp.get_text(' ',strip=True)) if stamp else None,
        'votes': int(vs) if vs.isdigit() else None,
        'body': body, 'pictures': pictures,
    }


def _read_image(local, url, source, offline):
    if offline:
        if local is None:
            raise FileNotFoundError('网页保存件未包含本图')
        with local.open('rb') as f:
            data = f.read(MAX_IMAGE + 1)
    else:
        if url is None:
            raise ValueError('无可验证的知乎图源')
        with session('zhihu',source) as s:
            data, final, _ = fetch(url,s,MAX_IMAGE)
        if not _remote_img(final,source):
            raise ValueError('图片的域名不在知乎图片范围内')
    if len(data) > MAX_IMAGE:
        raise ValueError('图片过大')
    with Image.open(io.BytesIO(data)) as im:
        ext = SUFFIX.get(im.format)
        im.verify()
    if not ext:
        raise ValueError('未知的图片格式')
    return data, ext


def archive(task, emit):
    target = _source(task['url'])
    local = task.get('zhihu_html')
    if local:
        p = Path(local).resolve(strict=True)
        if saved_source(p) != target:
            raise DownloadError('保存件的原页面已改变。', 'restricted')
        with p.open('rb') as f:
            raw = f.read(MAX_HTML+1)
        if len(raw)>MAX_HTML or _saved_url(raw[:8192])!=target:
            raise DownloadError('保存件已改变或超过大小限制。', 'restricted')
    else:
        p = None
        with session('zhihu',target) as s:
            raw, final, _ = fetch(target,s,MAX_HTML)
        final = _source(final)
        a = re.search(r'/answer/([0-9]+)$',target)
        b = re.search(r'/answer/([0-9]+)$',final)
        if final != target and not (a and b and a[1]==b[1]):
            raise DownloadError('知乎跳转到了另一篇文章或回答。', 'restricted')
    parsed = parse(raw, target,p)
    title = parsed['title']
    root = Path(task['root']) / FOLDERS['zhihu']
    key = hashlib.sha256(target.encode()).hexdigest()[:10]
    folder = root / (safe_name(title, 48) + '_' + key)
    mode = task.get('mode','all')
    if mode not in ('all','text','images'):
        raise DownloadError('知乎支持文字、图片或全部内容，不提取视频。','unsupported')
    pictures = parsed['pictures']
    hits, missing = {}, []
    if mode != 'text':
        for i, (remote, stored) in enumerate(pictures,1):
            try:
                blob, ext = _read_image(stored,remote,target,bool(p))
                hits[i] = store_bytes(blob,folder/'图片',f'{i:04d}{ext}')
                emit(f'图片 {i}/{len(pictures)} 已校验')
            except Exception as e:
                missing.append({'index':i,'message':redact(e)})
                from common import error_state
                if not p and error_state(e) == 'rate_limited':
                    missing.extend({'index':k,'message':'站点限流，未请求'} for k in range(i+1,len(pictures)+1))
                    break
    files = list(hits.values())
    if mode != 'images':
        lines = [f'作者：{parsed["author"] or "未获取"}', f'时间：{parsed["published"] or "未获取"}',
                 f'来源：{target}']
        if parsed['votes'] is not None:
            lines.append(f'赞同：{parsed["votes"]}')
        doc = Document(); doc.add_heading(title, 0)
        for line in lines:
            doc.add_paragraph(line)
        i = 0
        for node in parsed['body'].find_all(['p','h1','h2','h3','li','img','pre','blockquote']):
            if node.name == 'img':
                i += 1
                if i in hits:
                    try:
                        doc.add_picture(str(hits[i]), width=Inches(5.7))
                    except Exception:
                        doc.add_paragraph('原图：图片/'+hits[i].name)
                elif mode != 'text':
                    doc.add_paragraph(f'图片 {i} 未保存')
            elif not node.find_parent(['p','li','pre','blockquote']):
                body_text = node.get_text(' ',strip=True)
                if body_text:
                    doc.add_paragraph(body_text)
        body = parsed['body'].get_text('\n',strip=True)
        if not parsed['body'].find(['p','h1','h2','h3','li','pre','blockquote']):
            doc.add_paragraph(body)
        buf = io.BytesIO(); doc.save(buf)
        files.append(store_bytes(buf.getvalue(),folder,'正文.docx'))
        files.append(store_bytes(('\n'.join([title,*lines,'',body])+'\n').encode('utf-8-sig'),folder,'正文.txt'))
    if not files and not missing:
        raise DownloadError('这篇正文没有图片。','unsupported')
    manifest = {'title':title,'source':target,'published':parsed['published'],'author':parsed['author'],
                'votes':parsed['votes'],'archived_at':now(),'input':'saved_html' if p else 'online',
                'mode':mode,'images_expected':len(pictures),'images_saved':len(hits),
                'missing_images':missing,'complete':not missing,
                'files':[{'name':str(f.relative_to(folder)),'sha256':sha256(f),'bytes':f.stat().st_size} for f in files]}
    files.append(store_bytes(json.dumps(manifest,ensure_ascii=False,indent=2).encode(),folder,'归档记录.json'))
    return {'title':title,'files':[str(f) for f in files],'folder':str(folder),'complete':not missing,
            'failures':missing,'message':('图文已保存' if not missing else f'图片 {len(hits)}/{len(pictures)}，部分保存') + (' · 本地网页' if p else '')}

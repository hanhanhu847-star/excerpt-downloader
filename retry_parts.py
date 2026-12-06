"""Plain-language task results and narrowly scoped attachment retries."""
import json
import re
from pathlib import Path

SUBTITLE = re.compile(r'字幕 (?:zh|en)[A-Za-z0-9_-]{0,29}\Z')
MEDIA_SUFFIXES = frozenset(('.mp4', '.mkv', '.webm', '.m4v', '.mov', '.ts', '.flv'))

def result_for(row):
    try:
        obj = json.loads(row.get('result') or '{}')
        return obj if isinstance(obj, dict) else {}
    except (TypeError, ValueError):
        return {}

def item_label(value):
    text = str(value or '')
    if text.startswith('字幕'):
        return '字幕'
    if text.startswith('视频'):
        return '视频'
    if text.startswith('封面'):
        return '封面'
    if '正文' in text:
        return '正文'
    if '列表' in text or text.startswith('第 '):
        return '列表条目'
    if '图片' in text:
        return '图片'
    if '媒体' in text:
        return '媒体'
    return '其他内容'

def partial_summary(row):
    result = result_for(row)
    problems = result.get('failures') or []
    labels = list(dict.fromkeys(item_label(x.get('media')) for x in problems if isinstance(x, dict)))
    if not labels:
        if result.get('missing_images'):
            return '正文已保存，部分图片未保存'
        return '已保存一部分，点选查看详情'
    files = result.get('files') or []
    has_video = any(isinstance(f, str) and Path(f).suffix.lower() in MEDIA_SUFFIXES for f in files)
    prefix = '视频已保存' if has_video and '视频' not in labels and '列表条目' not in labels else '部分内容已保存'
    return prefix + '，' + '、'.join(labels[:3]) + '未全部保存'

def partial_reasons(row):
    result = result_for(row)
    out = []
    for item in (result.get('failures') or [])[:12]:
        if isinstance(item, dict):
            out.append(f'{item.get("media") or "未保存项"}：{item.get("error") or "未取得详细原因"}')
    for item in (result.get('missing_images') or [])[:12]:
        if isinstance(item, dict):
            out.append(f'图片 {item.get("index", "?")}：{item.get("message") or "未取得详细原因"}')
    return out or ['有内容未完全保存。可检查结果文件夹及以下提示。']

def missing_plan(row, options):
    # A failed attachment does not identify its original playlist entry.
    # Only process runs where all failures identify attachments of one video.
    if row.get('state') != 'partial' or row.get('site') not in ('bilibili', 'youtube', 'direct'):
        return None
    if options.get('playlist') or options.get('mode', 'all') not in ('video', 'all'):
        return None
    result = result_for(row)
    if result.get('rate_limited'):
        return None  # Further selected attachments might never have been attempted.
    try:
        labels = list(dict.fromkeys(item['media'] for item in result['failures']))
        if not labels or not all(label == '封面' or SUBTITLE.fullmatch(label) for label in labels):
            return None
        if any(not options.get('thumbnail' if label == '封面' else 'subtitles') for label in labels):
            return None
        root = Path(row['root']).resolve()
        paths = [Path(name).resolve() for name in result['files']]
        if not any(p.suffix.lower() in MEDIA_SUFFIXES for p in paths):
            return None
        if any(not p.is_relative_to(root) or not p.is_file() or not p.stat().st_size for p in paths):
            return None
        return {'labels': labels, 'files': [str(p) for p in paths]}
    except (OSError, RuntimeError, TypeError, KeyError, ValueError):
        return None

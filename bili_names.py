"""Original Bilibili title with Windows-compatible filename handling."""
import re

def bili_video_stem(title,source,folder,ext,tail=''):
    # Keep the episode wording. Remove only the extractor's exact "title pNN title" duplicate.
    raw=str(title or '').strip()
    repeat=re.fullmatch(r'(.+?)\s+[pP]\d{1,4}\s+\1',raw)
    if repeat:raw=repeat.group(1).strip()
    raw=raw.translate(str.maketrans('\\/:*?"<>|','＼／：＊？＂＜＞｜'))
    raw=re.sub(r'[\x00-\x1f\x7f]+',' ',raw).strip().rstrip('. ')
    if not raw:
        bid=re.search(r'/(BV[0-9A-Za-z]{10}|av[1-9]\d*)(?:[/?#]|$)',source or '')
        raw=bid.group(1) if bid else 'B站视频'
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(?:\..*)?',raw):raw='_'+raw
    units=lambda x:len(x.encode('utf-16-le'))//2
    limit=min(160,238-units(str(folder))-1-units(ext)-units(tail))
    if limit<8:raise ValueError('保存目录过长，无法以原片名保存')
    cap=[]
    for c in raw:
        limit-=units(c)
        if limit<0:break
        cap.append(c)
    return (''.join(cap).rstrip('. ') or 'B站视频')+tail


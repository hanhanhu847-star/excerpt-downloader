import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import media
import media_worker as mw

class CaptionTests(unittest.TestCase):
    def test_extractor_inline_manual_and_ignoring_generated_tracks(self):
        good='1\n00:00:01,000 --> 00:00:02,000\n字幕测试\n'
        with tempfile.TemporaryDirectory() as tmp:
            task=dict(site='bilibili',url='https://www.bilibili.com/video/BV123',root=tmp,mode='video',description=False,subtitles=True)
            result={'files':[],'warnings':[],'failures':[]}
            data={'title':'fixture','id':'fixture','subtitles':{
                'zh-CN':[{'ext':'srt','data':good}],
                'en':[{'ext':'srt','data':'not a caption'}],
                'ai-zh':[{'ext':'srt','data':good}],
                'danmaku':[{'ext':'xml','data':good}],
            },'automatic_captions':{'en':[{'ext':'srt','data':good}]}}
            with patch.object(mw,'TASK',task),patch.object(mw,'RESULT',result),patch.object(mw,'emit'),patch.object(media,'fetch',side_effect=AssertionError('inline subtitles must not fetch')):
                media.metadata(data)
            files=list(Path(tmp).rglob('*.srt'))
            self.assertEqual(len(files),1)
            self.assertTrue(files[0].name.endswith('_zh-CN.srt'))
            self.assertEqual(files[0].read_text(encoding='utf-8'),good)
            self.assertEqual([item['media'] for item in result['failures']],['字幕 en'])

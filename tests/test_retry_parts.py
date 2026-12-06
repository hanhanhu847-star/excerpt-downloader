import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import media
from common import DownloadError, archive_root
from queue_engine import Engine
from retry_parts import missing_plan, partial_summary, partial_reasons

URL = 'https://www.bilibili.com/video/BV1234567890'

class PartialRetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base/'output'
        self.engine = Engine(runtime=self.base/'queue',start=False)
        self.addCleanup(self.engine.close)
        self.opts = dict(mode='all', thumbnail=True, subtitles=True)
        self.job, _ = self.engine.add(URL,self.root,self.opts)
        self.video = archive_root(dict(site='bilibili',root=self.root))/'video.mp4'
        self.video.parent.mkdir()
        self.video.write_bytes(b'test fixture: prior verified video')
        self.prior = {'files':[str(self.video)],'failures':[{'media':'字幕 zh-CN','error':'链接过期'}]}
        self.engine.update(self.job,state='partial',message='raw exception representation',result=json.dumps(self.prior))

    def test_plain_summary_and_retry_flag(self):
        row = self.engine.get(self.job)
        self.assertEqual(partial_summary(row),'视频已保存，字幕未全部保存')
        self.assertEqual(partial_reasons(row),['字幕 zh-CN：链接过期'])
        self.engine.retry(self.job,only_missing=True)
        claimed = self.engine.claim()
        self.assertEqual(claimed['retry_missing'],1)
        self.assertEqual(json.loads(claimed['options'])['mode'],'all')

    def test_reject_limit_playlist_and_missing_original(self):
        row = self.engine.get(self.job)
        self.assertIsNone(missing_plan(row,{**self.opts,'playlist':True}))
        limited = json.dumps({**self.prior,'rate_limited':True})
        self.assertIsNone(missing_plan({**row,'result':limited},self.opts))
        self.video.unlink()
        with self.assertRaises(DownloadError):
            self.engine.retry(self.job,only_missing=True)

    def test_pause_scope_of_cancel(self):
        second,_=self.engine.add(URL+'?p=2',self.root,self.opts)
        self.engine.retry(self.job,only_missing=True)
        self.assertEqual(self.engine.cancel(self.job),1)
        self.assertEqual(self.engine.get(second)['state'],'queued')
        self.assertEqual(self.engine.get(self.job)['state'],'cancelled')
        self.assertTrue(self.video.is_file())

    def test_fetch_only_failed_subtitle_and_keep_old_video(self):
        task = dict(self.opts,site='bilibili',url=URL,root=str(self.root),work=str(self.base/'work'),app=str(self.base),
                    retry_attachments=missing_plan(self.engine.get(self.job),self.opts))
        info = {'id':'fixture','title':'Sample','thumbnail':'https://example.org/cover.png',
                'subtitles':{'en':[{'url':'https://example.org/en.vtt','ext':'vtt'}],
                             'zh-CN':[{'url':'https://example.org/zh.vtt','ext':'vtt'}]}}
        before=self.video.read_bytes()
        with patch.object(media.yt_dlp,'YoutubeDL') as construct, \
             patch.object(media,'fetch',return_value=(b'WEBVTT\n\n00:01.000 --> 00:02.000\nTest caption\n','','')) as fetch, \
             patch.object(media.mw,'save_info',side_effect=AssertionError('video download called')):
            extractor = construct.return_value.__enter__.return_value
            extractor.extract_info.return_value=info
            result=media.run(task,lambda *_args,**_kw:None)
            extractor.extract_info.assert_called_once_with(URL,download=False)
            self.assertTrue(result['complete'])
            self.assertEqual(len(result['files']),2)
            self.assertEqual(Path(result['files'][0]),self.video)
            self.assertEqual(self.video.read_bytes(),before)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(fetch.call_args.args[0],'https://example.org/zh.vtt')

    def test_absent_attachment_remains_partial(self):
        task=dict(self.opts,site='bilibili',url=URL,root=str(self.root),work=str(self.base/'work'),app=str(self.base),
                  retry_attachments=missing_plan(self.engine.get(self.job),self.opts))
        with patch.object(media.yt_dlp,'YoutubeDL') as construct, patch.object(media,'fetch') as fetch:
            construct.return_value.__enter__.return_value.extract_info.return_value={'id':'fixture','title':'Sample'}
            result=media.run(task,lambda *_args,**_kw:None)
            fetch.assert_not_called()
            self.assertFalse(result['complete'])
            self.assertEqual(result['failures'][0]['media'],'字幕 zh-CN')
            self.assertEqual(result['files'],[str(self.video)])


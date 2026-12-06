import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from common import APP, DEFAULT_ROOT, DownloadError, classify
from queue_engine import Engine
from worker import _run
from zhihu_archive import archive, saved_source

ANSWER = 'https://www.zhihu.com/question/1/answer/222'
ARTICLE = 'https://zhuanlan.zhihu.com/p/101'
SAMPLE = '<h1 class="QuestionHeader-title">演示问题</h1><div class="AnswerItem" name="111"><div class="RichContent-inner"><div class="RichText ztext">不要归档此答案</div></div></div><div class="AnswerItem" name="222"><meta itemprop="upvoteCount" content="42"><div class="RichContent-inner"><div class="RichText ztext"><p>验证用正文。</p><p><img src="page_files/a.png" data-original="https://pic.zhimg.com/a.png"></p><img src="https://pic.zhimg.com/b.png"></div></div></div>'

def save_page(p, url, html):
    p.write_text(f'<!-- saved from url=({len(url):04d}){url} -->\n<meta charset="UTF-8">{html}', encoding='utf-8')

class PublicPreviewTests(unittest.TestCase):
    def test_supported_sources_and_stable_paths(self):
        self.assertEqual(DEFAULT_ROOT, APP / '下载结果')
        self.assertEqual(classify('https://www.bilibili.com/video/BV1xx411c7mD')[0], 'bilibili')
        self.assertEqual(classify('https://youtu.be/ABCDEFGHIJK')[0], 'youtube')
        self.assertEqual(classify('https://www.instagram.com/p/Sample1/')[0], 'instagram')
        self.assertEqual(classify(ANSWER+'?utm_source=example'), ('zhihu',ANSWER))
        self.assertEqual(classify(ARTICLE), ('zhihu',ARTICLE))

    def test_other_sources_cannot_create_a_queue_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = Engine(root/'runtime', start=False)
            try:
                for url in ('https://www.zhihu.com/question/1',
                            'https://www.douyin.com/video/123',
                            'https://example.org/sample.mp4',
                            'https://t.me/sample/42'):
                    with self.subTest(url=url), self.assertRaises(DownloadError):
                        engine.add(url, root/'out')
                self.assertFalse(engine.rows())
            finally:
                engine.close()

    def test_zhi_import_images_dedup_and_partial(self):
        with tempfile.TemporaryDirectory() as tmp, patch('zhihu_archive.fetch', side_effect=AssertionError('snapshot may not use network')):
            root = Path(tmp)
            page = root/'page.html'
            save_page(page, ANSWER, SAMPLE)
            assets = root/'page_files'
            assets.mkdir()
            Image.new('RGB',(32,32),'blue').save(assets/'a.png')
            engine = Engine(root/'runtime', start=False)
            try:
                local, fresh = engine.add('', root/'out', zhihu_html=page)
                remote,_ = engine.add(ANSWER,root/'out', {'zhihu_html':str(page)})
                self.assertTrue(fresh)
                self.assertNotEqual(local, remote)
                options = json.loads(engine.get(local)['options'])
                self.assertEqual(Path(options['zhihu_html']),page)
                self.assertNotIn('zhihu_html',json.loads(engine.get(remote)['options']))
                result = _run(dict(options, site='zhihu', url=ANSWER,root=str(root/'out'),work=str(root/'job')))
                self.assertFalse(result['complete'])
                self.assertEqual(len(result['files']),4)
                folder=Path(result['folder'])
                self.assertEqual(folder.parent.name,'知乎回答与专栏')
                text=(folder/'正文.txt').read_text(encoding='utf-8-sig')
                self.assertIn('验证用正文。',text)
                self.assertNotIn('不要归档此答案',text)
                info=json.loads((folder/'归档记录.json').read_text(encoding='utf-8'))
                self.assertEqual((info['votes'],info['images_expected'],info['images_saved']),(42,2,1))
                self.assertEqual(info['missing_images'][0]['index'],2)
            finally:
                engine.close()

    def test_zhi_column_and_saved_source_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            page=root/'post.html'
            save_page(page, ARTICLE, '<article class="Post-Main"><h1 class="Post-Title">示例专栏</h1><div class="Post-RichTextContainer"><p>文章正文</p></div></article>')
            self.assertEqual(saved_source(page),ARTICLE)
            result=archive({'zhihu_html':str(page),'url':ARTICLE,'root':str(root/'out'),'mode':'all'},lambda message:None)
            self.assertTrue(result['complete'])
            self.assertIn('文章正文',(Path(result['folder'])/'正文.txt').read_text(encoding='utf-8-sig'))
            with self.assertRaises(DownloadError):
                archive({'zhihu_html':str(page),'url':ANSWER,'root':str(root/'out')},lambda message:None)
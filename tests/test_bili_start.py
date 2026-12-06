import sys,unittest
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import media,media_worker as mw

class BiliStartup(unittest.TestCase):
    endpoint='https://api.bilibili.com/x/player/pagelist'
    def build(self,pages,count=2):
        y=Mock();ie=y.get_info_extractor.return_value
        state={'videoData':{'bvid':'BVabc','videos':count,'pages':pages}}
        ie._search_json.return_value=state
        original=ie._download_json;original.return_value={'remote':True}
        media._reuse_bili_pages(y)
        self.assertIs(ie._search_json('pattern','html','initial state','abc'),state)
        return ie,original
    def test_matching_complete_list_only(self):
        pages=[{'page':1,'cid':99,'part':'upper'},{'page':2,'cid':10,'part':'lower'}]
        ie,remote=self.build(pages)
        self.assertTrue(ie._download_json(self.endpoint,'BVother',query={'bvid':'BVother'})['remote'])
        self.assertTrue(ie._download_json(self.endpoint,'BVabc',query={'bvid':'BVwrong'})['remote'])
        self.assertTrue(ie._download_json('https://api.bilibili.com/x/player/wbi/playurl','BVabc',query={'bvid':'BVabc'})['remote'])
        self.assertEqual(ie._download_json(self.endpoint,'BVabc',query={'bvid':'BVabc'})['data'],pages)
        self.assertTrue(ie._download_json(self.endpoint,'BVabc',query={'bvid':'BVabc'})['remote'])
        self.assertEqual(remote.call_count,4)
    def test_partial_bad_order_or_duplicate_uses_official_api(self):
        p={'page':1,'cid':1,'part':'aa'}
        for pages in ([p],[dict(p,page=2),p],[p,dict(p,page=2)],[p,dict(p,page=2,cid=None)]):
            ie,remote=self.build(pages)
            self.assertTrue(ie._download_json(self.endpoint,'BVabc',query={'bvid':'BVabc'})['remote']);remote.assert_called_once()
    def test_pacing_rate_quality_are_preserved(self):
        for site,wait in [('bilibili',0),('youtube',1)]:
            with patch.object(mw,'TASK',{'site':site,'app':str(media.APP),'rate_kib':123}):
                opts=media.options(media.APP)
            self.assertEqual(opts['sleep_interval'],wait);self.assertEqual(opts['sleep_interval_requests'],1)
            self.assertEqual(opts['ratelimit'],123*1024)
            self.assertTrue(opts['continuedl']);self.assertEqual(opts['format_sort'][:2],['res','fps'])
            if site=='bilibili':self.assertEqual(opts['proxy'],'')

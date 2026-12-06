import io,os,sys,tempfile,threading,unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import common,media,media_worker as mw,yt_dlp
from PIL import Image

class RoutingTests(unittest.TestCase):
    def test_domain_policy_and_boundaries(self):
        for host in ('m.1314xt.com','wap.faloo.com','forum.example.cn','example.中国','cdn.bilivideo.com','www.zhihu.com'):
            self.assertTrue(common.domestic_route('forum','https://'+host+'/path'))
        for host in ('fakecn','zhihu.com.example.net','faloo.com.evil.invalid','www.baramangaonline.com','forum.example.org'):
            self.assertFalse(common.domestic_route('forum','https://'+host+'/thread.html'))
        for site,url in [('youtube','https://youtu.be/AbCd'),('x','https://x.com/u/status/11'),('instagram','https://www.instagram.com/p/a/')]:
            self.assertFalse(common.domestic_route(site,url))
    def test_real_local_transport_with_deliberately_unusable_env_proxy(self):
        class Origin(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200);self.end_headers();self.wfile.write(b'origin')
            def log_message(self,*args):pass
        class Proxy(Origin):
            def do_GET(self):
                self.send_response(200);self.end_headers();self.wfile.write(b'proxy')
        with ExitStack() as stack:
            def serve(handler):
                server=ThreadingHTTPServer(('127.0.0.1',0),handler)
                t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
                stack.callback(t.join);stack.callback(server.server_close);stack.callback(server.shutdown)
                return 'http://127.0.0.1:'+str(server.server_port)
            origin=serve(Origin);proxy=serve(Proxy)
            stack.enter_context(patch.dict(os.environ,{'HTTP_PROXY':'http://127.0.0.1:1','HTTPS_PROXY':'http://127.0.0.1:1','ALL_PROXY':'http://127.0.0.1:1','NO_PROXY':''}))
            with patch('common.system_proxy',side_effect=AssertionError('domestic read proxy')),common.session('zhihu','https://www.zhihu.com/answer/1') as s:
                self.assertEqual(s.get(origin,timeout=2).content,b'origin');self.assertFalse(s.trust_env)
            for site,expected in [('bilibili',b'origin'),('youtube',b'proxy')]:
                with patch('media.system_proxy',return_value=proxy),patch.object(mw,'TASK',{'site':site,'app':str(common.APP)}):
                    with yt_dlp.YoutubeDL(media.options(Path(tempfile.gettempdir()))) as ydl,ydl.urlopen(origin) as resp:self.assertEqual(resp.read(),expected)
    def test_429_on_cover_does_not_fetch_subtitles(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(mw,'TASK',{'site':'bilibili','root':tmp,'url':'https://www.bilibili.com/video/BVtest/','thumbnail':True,'subtitles':True}),patch.object(mw,'RESULT',{'files':[],'failures':[],'warnings':[]}),patch('media.fetch',side_effect=common.DownloadError('HTTP 429','rate_limited')) as fetch,patch.object(mw,'emit'):
            media.metadata({'id':'sample','title':'test','thumbnail':'https://i.example/img','subtitles':{'zh':[{'ext':'vtt','url':'https://i.example/sub'}]}})
            self.assertEqual(fetch.call_count,1);self.assertTrue(mw.RESULT['failures'])

"""Regression: reject the retired smaller-encode override, including stale clients."""
import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import media_worker as mw
from queue_engine import Engine

class OriginalQuality(unittest.TestCase):
    def test_old_worker_option_never_substitutes_the_smaller_encode(self):
        video={'format_id':'high','url':'https://example.com/v','width':1920,'height':1080,'fps':60,'quality':80,'tbr':4000,'vcodec':'avc1','acodec':'none','filesize_approx':80000000}
        smaller=dict(video,format_id='smaller',url='https://example.com/other',vcodec='hev1',tbr=2000,filesize_approx=40000000)
        audio={'format_id':'audio','url':'https://example.com/a','vcodec':'none','acodec':'aac','abr':256}
        with patch.object(mw,'TASK',{'site':'bilibili','bili_compact':True,'quality':'fps'}),patch.object(mw,'save_format') as save:
            mw.save_info({'formats':[smaller,video,audio]})
            save.assert_called_once();self.assertIs(save.call_args.args[1],video);self.assertIs(save.call_args.args[2],audio)
    def test_old_client_checkbox_has_no_effect_on_new_queue_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine=Engine(Path(tmp)/'runtime',start=False)
            try:
                def add(opt):return engine.add('https://www.bilibili.com/video/BV1Mt421t7yA',Path(tmp)/'out',opt)
                key,new=add({'quality':'fps'});self.assertTrue(new)
                self.assertEqual(add({'quality':'fps','bili_compact':True}),(key,False))
                self.assertNotIn('bili_compact',json.loads(engine.get(key)['options']))
            finally:engine.close()

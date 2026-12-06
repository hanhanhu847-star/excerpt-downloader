import sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import core,media_worker as mw

def fmt(id,fps,width,height):
    return {'format_id':id,'fps':fps,'width':width,'height':height,'vcodec':'h264','acodec':'none','url':'https://example.com/fake'}

class HighFrameDefault(unittest.TestCase):
    def test_worker_selects_one_fast_track_and_best_audio(self):
        audio={'format_id':'a','vcodec':'none','acodec':'aac','abr':256}
        fs=[fmt('4k',30,3840,2160),fmt('hd',120,1280,720),fmt('fhd',120,1920,1080),fmt('60',60,1920,1080),audio,dict(audio,format_id='low',abr=96)]
        with patch.object(mw,'TASK',{}),patch.object(mw,'save_format') as store:
            mw.save_info({'formats':fs})
            store.assert_called_once();self.assertEqual(store.call_args.args[1]['format_id'],'fhd');self.assertIs(store.call_args.args[2],audio)
    def test_fractional_fps_lower_fps_and_unknown(self):
        known=fmt('large',30,3840,2160);ntsc=fmt('ntsc','60000/1001',1920,1080);unknown=fmt('unknown',None,3840,2160)
        self.assertEqual(core.quality_plan([known,ntsc,unknown]),[ntsc])
        self.assertEqual(core.quality_plan([known,dict(ntsc,fps=25)]),[known])
        self.assertEqual(core.quality_plan([dict(ntsc,fps=None),unknown]),[unknown])

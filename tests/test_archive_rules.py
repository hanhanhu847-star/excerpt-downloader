import json
import tempfile
import unittest
from pathlib import Path
from archive_rules import series_directory
from common import archive_root
from queue_engine import Engine

class ArchiveRuleTests(unittest.TestCase):
    def test_series_and_duplicate_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            root=path/'out'
            e=Engine(runtime=path/'queue',start=False)
            try:
                a='https://www.bilibili.com/video/BV1234567890'
                tracking='https://bilibili.com/video/BV1234567890/?spm_id_from=test&vd_source=other'
                opts=dict(mode='video',playlist=False,quality='best',description=True,thumbnail=True)
                series=['123','season','45','..\\猫爪:归档']
                ident,created=e.add(tracking,str(root),dict(opts,rate_kib=18))
                self.assertTrue(created)
                reused,created=e.add(a,str(root),dict(opts,mode='all',limit=55,bili_series=series))
                self.assertEqual((reused,created),(ident,False))
                safe_path=archive_root(dict(site='bilibili',root=str(root),bili_series=series))
                self.assertTrue(safe_path.is_relative_to(root/'B站视频'/'合集'))
                self.assertTrue(safe_path.name.endswith('[45]'))
                self.assertNotIn(':',safe_path.name)
                self.assertNotEqual(series_directory(['123','series','45','x']),series_directory(['123','season','45','x']))
                self.assertEqual(archive_root(dict(site='bilibili',root=str(root))),root/'B站视频')
                self.assertTrue(e.add(a+'?p=2',str(root),opts)[1])
                self.assertTrue(e.add(a,str(root),dict(opts,mode='images'))[1])
                self.assertTrue(e.add(a,str(root),dict(opts,thumbnail=False))[1])
                self.assertTrue(e.add(a,str(path/'out2'),opts)[1])
                f=root/'test.mp4'
                f.write_bytes(b'kept')
                e.update(ident,state='done',result=json.dumps({'files':[str(f)]}))
                self.assertEqual(e.add(a,str(root),dict(opts,bili_series=series)),(ident,False))
                self.assertEqual(f.read_bytes(),b'kept')
                f.unlink()
                self.assertTrue(e.add(a,str(root),dict(opts,bili_series=series))[1])
            finally:e.close()

if __name__=='__main__':unittest.main()

import io,tempfile,threading,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bili_ranges as br,media,media_worker as mw
class Wire(io.BytesIO):
    def __init__(self,data,status,headers):super().__init__(data);self.status=status;self.headers=headers
class Source:
    def __init__(self):self.data=bytes(range(211))*120;self.tag='"unit"';self.calls=[];self.interrupt=False
    def get(self,lo,hi,tag):
        self.calls.append((lo,hi,tag));buf=self.data[lo:hi+1]
        r=Wire(buf,206,{'ETag':self.tag,'Content-Length':str(len(buf)),'Content-Range':f'bytes {lo}-{hi}/{len(self.data)}'})
        if self.interrupt and lo==0 and hi>1:
            read=r.read
            def fail(n):
                if r.tell()>=256:raise OSError('test disconnect')
                return read(n)
            r.read=fail
        return r
class Ranges(unittest.TestCase):
    def test_adaptive_preserves_started_bytes_and_does_not_fetch_them_again(self):
        import itertools
        with tempfile.TemporaryDirectory() as tmp,patch.object(br,'SPLIT_REMAINDER',512),patch.object(br.time,'monotonic',side_effect=lambda:next(clock)):
            clock=itertools.count(0,1.1);s=Source();dest=Path(tmp)/'x';events=[]
            br.transfer(dest,s.get,lambda m,**k:events.append(m),1024,256,adaptive=True)
            self.assertEqual(dest.read_bytes(),s.data)
            self.assertIn('单连接持续偏慢，启用原码流分段传输',events)
            self.assertEqual(len(s.calls),5);self.assertEqual(s.calls[1],(0,len(s.data)-1,s.tag))
            self.assertGreater(min(lo for lo,hi,tag in s.calls[2:]),0)
    def test_fast_response_stays_on_one_connection_and_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Source();dest=Path(tmp)/'x';br.transfer(dest,s.get,lambda *a,**k:None,1024,256,adaptive=True)
            self.assertEqual(len(s.calls),2);self.assertEqual(dest.read_bytes(),s.data)
    def test_validator_and_content_encoding_are_mandatory(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'x'
            for extra in ({'ETag':'W/"abc"'},{'Content-Encoding':'gzip'},{'Content-Length':'17'}):
                def get(*a):
                    resp=Source().get(*a);resp.headers.update(extra);return resp
                self.assertFalse(br.transfer(dest,get,lambda *a,**k:None,1024,256,adaptive=True));self.assertFalse(dest.exists())
    def test_part_order_and_resumes_under_exact_same_validator(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Source();dest=Path(tmp)/'video.mp4';s.interrupt=True
            with self.assertRaises(OSError):br.transfer(dest,s.get,lambda *a,**k:None,1024,256)
            self.assertFalse(dest.exists());s.calls.clear();s.interrupt=False
            self.assertTrue(br.transfer(dest,s.get,lambda *a,**k:None,1024,256))
            self.assertEqual(dest.read_bytes(),s.data);self.assertTrue(any(lo==256 and tag==s.tag for lo,hi,tag in s.calls))
    def test_ignores_old_ranges_after_representation_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            s=Source();dest=Path(tmp)/'video.mp4';s.interrupt=True
            with self.assertRaises(OSError):br.transfer(dest,s.get,lambda *a,**k:None,1024,256)
            s.interrupt=False;s.tag='"two"';s.data=s.data[::-1]
            br.transfer(dest,s.get,lambda *a,**k:None,1024,256)
            self.assertEqual(dest.read_bytes(),s.data)
    def test_no_fabricated_ranges_or_corrupt_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'video.mp4';s=Source()
            self.assertFalse(br.transfer(dest,lambda *a:Wire(b'',200,{}),lambda *a,**k:None,1024))
            def bad(lo,hi,tag):
                r=s.get(lo,hi,tag)
                if tag:r.headers['Content-Range']='bytes 1-2/3'
                return r
            with self.assertRaises(br.Changed):br.transfer(dest,bad,lambda *a,**k:None,1024)
            self.assertFalse(dest.exists())
            Path(str(dest)+'.part').write_bytes(b'old')
            self.assertFalse(br.transfer(dest,lambda *a:self.fail('must leave native resume alone'),lambda *a,**k:None,1024))
    def test_gating(self):
        f={'url':'https://one.bilivideo.com/x','filesize':100*1024**2,'protocol':'https','vcodec':'avc1','acodec':'none'}
        self.assertTrue(br.eligible({'site':'bilibili'},f))
        for t,v in [({'site':'youtube'},f),({'site':'bilibili','rate_kib':12},f),({'site':'bilibili'},dict(f,has_drm=True)),({'site':'bilibili'},dict(f,url='https://bilivideo.com.evil.test/x')),({'site':'bilibili'},dict(f,acodec='aac'))]:
            self.assertFalse(br.eligible(t,v))
    def test_429_not_retried_or_disguised(self):
        def limit():mw.failure('视频','HTTP Error 429: Too Many Requests')
        with patch('media.video',side_effect=limit),patch.object(mw,'emit',lambda *a,**k:None),self.assertRaises(media.DownloadError) as err:
            media.run({'site':'bilibili'},lambda *a,**k:None)
        self.assertEqual(err.exception.state,'rate_limited')

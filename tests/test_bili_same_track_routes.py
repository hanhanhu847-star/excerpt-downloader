import io,json,sys,tempfile,unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request
import bili_ranges as br
BASE='https://one.bilivideo.com/track.m4s'
BAD='https://unverified.example/track.m4s'
BACK='https://backup.bilivideo.cn/track.m4s'
OTHER='https://other.bilivideo.cn/track.m4s'
def data():
 return {'url':BASE,'protocol':'https','vcodec':'avc1','acodec':'none','filesize':br.MIN_BYTES+1,'_bili_same_track_routes':[BAD,BACK]}
class Response(io.BytesIO):
 def __init__(self,url=BACK):
  super().__init__(b'abc');self.url=url;self.status=206
 def geturl(self):return self.url
class IE:
 def extract_formats(self,play):return play
class YDL:
 params={'proxy':''}
 def __init__(self):self.orig=0;self.ie=IE()
 def dl(self,*a,**k):self.orig+=1;return 'original'
 def get_info_extractor(self,k):return self.ie
class RoutesTest(unittest.TestCase):
 def test_all_variants_share_supported_bvid(self):
  from core import classify
  src='https://www.bilibili.com/video/BV13gKS63EYy'
  for u in (src,src+'/?share_source=copy_web&vd_source=abc',src+'/?share_source=copy_link&share_medium=android'):
   site,url=classify(u)
   self.assertEqual(site,'bilibili');self.assertIn('/video/BV13gKS63EYy',url)
  self.assertEqual(classify('https://b23.tv/Mock123')[0],'bilibili')
 def test_persist_only_same_video_track(self):
  y=YDL();routes=br.capture_routes(y)
  y.ie.extract_formats({'dash':{'video':[{'baseUrl':BASE,'codecs':'avc1','backupUrl':[BAD,BACK,BASE,BACK]},{'base_url':OTHER,'codecs':'hev1','backup_url':[BACK]}]}})
  i={'formats':[data(),{**data(),'vcodec':'hev1','_bili_same_track_routes':()}]}
  br.apply_routes(i,routes)
  self.assertEqual(i['formats'][0]['_bili_same_track_routes'],(BACK,))
  self.assertEqual(i['formats'][1]['_bili_same_track_routes'],())
 def test_never_follow_unknown_redirect(self):
  with self.assertRaises(br.RouteRejected):br.TrustedRedirect().redirect_request(Request(BASE),None,302,'',{},BAD)
  self.assertEqual(br.TrustedRedirect().redirect_request(Request(BASE),None,302,'',{},BACK).full_url,BACK)
  for u in [BAD,'http://one.bilivideo.com/x','https://one.bilivideo.com:broken/x',None]:
   self.assertFalse(br.cdn(u))
 def test_reroute_before_bytes_to_exact_backup(self):
  y=YDL(); calls=[]; events=[]
  def op(url,headers,timeout):
   calls.append(url)
   if url==BASE:raise br.RouteRejected()
   return Response()
  def transfer(name,get,p,**kw):
   with get(0,0,None):pass
   with get(1,2,'"fixed"'):pass
   self.assertEqual(kw['route_key'](),'backup.bilivideo.cn:backup.bilivideo.cn')
   return True
  with patch.object(br,'slot',return_value=nullcontext(True)),patch.object(br,'open_trusted',side_effect=op),patch.object(br,'transfer',side_effect=transfer):
   br.attach(y,{'site':'bilibili'},lambda message,**_:events.append(message))
   self.assertEqual(y.dl('unused',data()),(True,True))
  self.assertEqual(calls,[BASE,BACK,BACK]);self.assertEqual(len(events),1);self.assertEqual(y.orig,0)
 def test_refuses_all_unsafe_and_keeps_restricted_status(self):
  from urllib.error import HTTPError
  for failure,count in [(br.RouteRejected('denied'),2),(HTTPError(BASE,403,'Forbidden',None,None),1)]:
   y=YDL()
   def transfer(name,get,p,**kw): get(0,0,None)
   with patch.object(br,'slot',return_value=nullcontext(True)),patch.object(br,'open_trusted',side_effect=failure) as o,patch.object(br,'transfer',side_effect=transfer):
    br.attach(y,{'site':'bilibili'},lambda *a,**k:None)
    with self.assertRaises(type(failure)):y.dl('unused',data())
   self.assertEqual(o.call_count,count);self.assertEqual(y.orig,0)
 def test_midstream_route_change_never_splices(self):
  y=YDL()
  def transfer(name,get,p,**kw):
   with get(0,0,None):pass
   with get(1,2,'"fixed"'):pass
  with patch.object(br,'slot',return_value=nullcontext(True)),patch.object(br,'open_trusted',side_effect=[Response(BASE),Response(OTHER)]) as o,patch.object(br,'transfer',side_effect=transfer):
   br.attach(y,{'site':'bilibili'},lambda *a,**k:None)
   with self.assertRaises(br.RouteRejected):y.dl('unused',data())
  self.assertEqual(o.call_count,2);self.assertEqual(y.orig,0)
if __name__=='__main__':unittest.main()


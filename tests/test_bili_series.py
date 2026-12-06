import unittest
import bili_series as b

class BiliSeriesTests(unittest.TestCase):
    def test_selected_public_series(self):
        
        def check(ok):
            if not ok: raise AssertionError()
        def page(p):
            return {'items_lists':{'page':{'total':2},'seasons_list':[{'meta':{'mid':123,'name':'同名','season_id':p,'total':3}}],'series_list':[{'meta':{'mid':123,'name':'同名','series_id':p,'total':3}}]}}
        check(b.parse_input('123') == ('123',None))
        check(b.parse_input('https://space.bilibili.com/123/lists/12?type=series')[1].kind=='series')
        for invalid in ['https://space.bilibili.com.evil/123','https://evil@space.bilibili.com/123','0']:
            try: b.parse_input(invalid)
            except ValueError: pass
            else: raise AssertionError(invalid)
        groups=b.catalog('123',lambda c,path,u,p: page(p['page_num']), lambda x:None)
        check(len(groups)==4 and len(set(groups))==4)
        def fake(c,path,u,p):
            if path=='/x/series/series': return {'meta':{'mid':123,'series_id':1,'name':'实际系列'}}
            if p.get('pn')==1 or p.get('page_num')==1:
                rows=[{'aid':1,'title':'A','pubdate':42},{'bvid':'BV1234567890','title':'B'},{'aid':9,'ugc_pay':1}]
            else:
                rows=[{'aid':3,'title':'C'}]
            return {'page':{'total':4},'archives':rows,'meta':{'mid':123,'season_id':1,'name':'实际合集'}}
        for g in groups[:2]:
            meta,items,skipped=b.detail(g,fake,lambda x:None)
            check([v.url.rsplit('/',1)[-1] for v in items]==['av1','BV1234567890','av3'] and skipped==1)
        def foreign(c,path,u,p):
            x=fake(c,path,u,p);x['meta']['mid']=987
            return x
        try: b.detail(groups[0],foreign,lambda x:None)
        except ValueError: pass
        else: raise AssertionError('wrong author accepted')
        def truncated(c,path,u,p):
            x=fake(c,path,u,p);x['archives']=[];return x
        try: b.detail(groups[0],truncated,lambda x:None)
        except ValueError: pass
        else: raise AssertionError('partial accepted')
        try: b.catalog('123',lambda c,path,u,p: page(1),lambda x:None)
        except ValueError: pass
        else: raise AssertionError('repeat accepted')
        

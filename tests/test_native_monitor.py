"""Free metadata routing, bounded capture, and real-identity persistence."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'scripts'))
import douk,insights,intelligence,media_cache,native_monitor,playback,store,tikhub,workbench
from native_monitor_hook import Capture,install
from repair_monitor_covers import repair

AID='7703151458754472787';UID='MS4wLjABAAAA_NATIVE_MONITOR'
HEIC='https://p3-sign.douyinpic.com/cover.heic'
JPEG='https://p3-sign.douyinpic.com/cover.jpg'


def row(aid=AID,uid=UID,play=0):
    return {'aweme_id':aid,'desc':'新作品 #AI短剧','create_time':1794000000,
            'author':{'sec_uid':uid,'nickname':'真实账号'},
            'video':{'cover':{'url_list':[HEIC,JPEG]}},
            'statistics':{'play_count':play,'digg_count':123,'comment_count':4}}


class NativeCaptureTests(unittest.TestCase):
    def test_each_account_has_its_own_page_budget_and_raw_capture_is_durable(self):
        calls=[]
        class Client:
            async def get_user_aweme_posts(self,uid,max_cursor='0'):
                calls.append(uid);return {'aweme_list':[row(uid=uid)],'has_more':1,'max_cursor':42}
            async def get(self,*args,**kwargs):return {}
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'capture.json';other=UID+'_OTHER'
            capture=install(Client,{'accounts':[UID,other],'pages':1,'limit':20},path)
            for uid in [UID,UID,other]:
                response=asyncio.run(Client().get_user_aweme_posts(uid))
                self.assertEqual(response['has_more'],0)
            self.assertEqual(calls,[UID,other]);self.assertEqual(capture.pages,{UID:1,other:1})
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['pages'],capture.pages)
            with self.assertRaises(ValueError):asyncio.run(Client().get_user_aweme_posts('other'))
            self.assertEqual(calls,[UID,other])

    def test_capture_survives_a_later_page_failure_and_enforces_item_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'capture.json';c=Capture({'limit':2,'pages':3},path)
            result=c.posts(UID,{'aweme_list':[row(str(int(AID)+i)) for i in range(5)],'has_more':1})
            self.assertEqual(len(result['aweme_list']),2);self.assertEqual(result['has_more'],0)
            with self.assertRaises(ValueError):c.posts(UID,{'status_code':8})
            self.assertEqual(len(json.loads(path.read_text(encoding='utf-8'))['items']),2)

    def test_detail_capture_keeps_exact_identity_before_upstream_projection(self):
        class Client:
            async def get_user_aweme_posts(self,*args):return {}
            async def get(self,uri,*args,**kwargs):return {'aweme_detail':row()}
        with tempfile.TemporaryDirectory() as folder:
            c=install(Client,{'accounts':[],'video_ids':[AID]},Path(folder)/'capture.json')
            asyncio.run(Client().get('/aweme/v1/web/aweme/detail/',{'aweme_id':'unselected'}))
            self.assertFalse(c.items)
            asyncio.run(Client().get('/aweme/v1/web/aweme/detail/',params={'aweme_id':AID}))
            self.assertEqual(c.items[AID]['author']['sec_uid'],UID)
            c.add(row(uid='wrong'),expected_user=UID)
            c.add({**row(),'author':'not-an-object'},expected_user=UID)
            self.assertEqual(c.items[AID]['author']['sec_uid'],UID);self.assertEqual(len(c.errors),2)


class NativeMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.old=store.DB_PATH,playback.SETTINGS
        if store._CONN:store._CONN.close()
        store._CONN=None;store.DB_PATH=Path(self.temp.name)/'test.db';playback.SETTINGS=Path(self.temp.name)/'playback.json'
        store.init_db();douk.init_tables();intelligence.add_account(UID,'自己的备注','own')

    def tearDown(self):
        if store._CONN:store._CONN.close()
        store._CONN=None;store.DB_PATH,playback.SETTINGS=self.old;self.temp.cleanup()

    def test_metadata_defaults_to_native_without_any_paid_key_or_transport(self):
        with patch.object(native_monitor.integrations,'python',return_value=Path(sys.executable)),patch.object(douk,'settings',return_value={'cookie':'test-cookie'}),patch.object(tikhub,'plan',side_effect=AssertionError('No paid planning')),patch.object(tikhub.requests,'request',side_effect=AssertionError('No paid calls')):
            for data in [{'action':'account','account':UID},{'action':'video','input':AID}]:
                p=workbench.prepare(data)
                self.assertTrue(p['allowed']);self.assertFalse(p['paid']);self.assertEqual(p['calls'],0)
                self.assertEqual(p['request']['endpoint'],'mcpro');self.assertFalse(p['request']['comments'])
                with patch.object(douk,'submit',return_value={'id':'native-job'}) as submit:
                    workbench.submit({**data,'confirmed':True,'fingerprint':p['fingerprint']})
                self.assertNotIn('allow_charges',submit.call_args.args[0])

    def test_missing_native_login_blocks_clearly_without_paid_fallback(self):
        with patch.object(native_monitor.integrations,'python',return_value=Path(sys.executable)),patch.object(douk,'settings',return_value={}),patch.object(tikhub,'plan',side_effect=AssertionError('No paid fallback')):
            p=workbench.plan({'action':'account'})
            self.assertFalse(p['allowed']);self.assertIn('登录',p['reason']);self.assertFalse(p['paid'])
            with patch.object(douk,'submit') as submit:
                with self.assertRaises(ValueError):workbench.submit({'action':'account','confirmed':True,'fingerprint':p['fingerprint']})
                submit.assert_not_called()

    def test_paid_backup_is_explicit_and_still_requires_confirmation(self):
        playback.save_settings({'api_key':'native-test-paid-backup'})
        data={'action':'account','provider':'tikhub','account':UID}
        p=workbench.plan(data);self.assertTrue(p['paid']);self.assertEqual(p['calls'],1)
        with patch.object(douk,'submit') as submit:
            with self.assertRaises(ValueError):workbench.submit({**data,'fingerprint':p['fingerprint']})
            submit.assert_not_called()

    def test_native_import_adds_new_works_preserves_roles_and_historical_playback(self):
        options={'accounts':[UID],'video_ids':[]}
        with patch('media_cache.cache_images',return_value={(HEIC,JPEG):'/media/saved.jpg'}),patch.object(tikhub.requests,'request',side_effect=AssertionError('No paid calls')):
            native_monitor.finish({'items':[row(play=2000)],'pages':{UID:1}},options,'one')
            result=native_monitor.finish({'items':[row(),row(str(int(AID)+1)),row(str(int(AID)+2),'wrong')],'pages':{UID:1}},options,'two')
        self.assertEqual(result['imported']['imported'],2);self.assertEqual(len(result['errors']),1)
        self.assertEqual(result['new_works'],1)
        self.assertEqual(store.q('SELECT COUNT(*) n FROM tracked_accounts')[0]['n'],1)
        account=store.q('SELECT * FROM tracked_accounts')[0]
        self.assertEqual(account['role'],'own');self.assertEqual(account['note'],'自己的备注')
        self.assertIsNotNone(account['last_scan_at']);self.assertEqual(account['scan_pages'],1)
        works=store.q('SELECT * FROM tracked_account_videos');self.assertEqual(len(works),2)
        self.assertTrue(all(w['cover_path']=='/media/saved.jpg' and w['create_time']==1794000000 for w in works))
        video=next(v for v in insights.dashboard(90,include_archived=True)['videos'] if v['aweme_id']==AID)
        self.assertEqual(video['play_count'],2000);self.assertEqual(video['digg_count'],123)

    def test_normalization_retains_fallback_images_and_ignores_malformed_variants(self):
        value=row();value['video']['origin_cover']={'url_list':[JPEG,'https://p3-sign.douyinpic.com/large.jpg']}
        value['author']['avatar_thumb']={'url_list':None}
        value['author']['avatar_medium']={'url_list':['https://p3-sign.douyinpic.com/avatar.jpg']}
        n=douk.normalize(value)
        self.assertEqual(n['cover_urls'],[HEIC,JPEG,'https://p3-sign.douyinpic.com/large.jpg'])
        self.assertEqual(n['avatar_urls'],['https://p3-sign.douyinpic.com/avatar.jpg'])

    def test_repair_from_saved_receipt_changes_only_cover_without_provider_calls(self):
        intelligence.save_account_posts(UID,'测试',[{'aweme_id':AID,'title':'原有作品','play_count':2000}])
        import corpus
        corpus.init()
        before=store.q('SELECT * FROM tracked_account_videos')[0]
        with patch.object(douk,'JOBS',Path(self.temp.name)/'jobs'),patch.object(media_cache,'cache_images',return_value={(HEIC,JPEG):'/media/fixed.jpg'}) as images,patch.object(tikhub.requests,'request',side_effect=AssertionError('No paid calls')):
            directory=douk.metadata('0'*16).parent;directory.mkdir(parents=True)
            douk.atomic(directory/'result.json',{'receipts':[{'response':{'data':{'aweme_list':[row()]}}}]})
            self.assertEqual(repair()['receipts_found'],1);images.assert_not_called()
            result=repair(apply=True);self.assertEqual(result['repaired'],[AID])
        after=store.q('SELECT * FROM tracked_account_videos')[0]
        self.assertEqual({k:v for k,v in before.items() if k!='cover_path'},{k:v for k,v in after.items() if k!='cover_path'})
        self.assertEqual(after['cover_path'],'/media/fixed.jpg')


if __name__=='__main__':unittest.main()

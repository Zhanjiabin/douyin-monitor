"""Daily Pro discovery survives restarts and never enables paid metric refresh."""
from datetime import datetime,timedelta
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import account_sync as sync
import corpus,douk,intelligence,monitoring,native_monitor,playback,store,tikhub


class AccountSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.old=store.DB_PATH,douk.JOBS,douk.STARTED,playback.SETTINGS
        if store._CONN:store._CONN.close()
        store._CONN=None;store.DB_PATH=Path(self.temp.name)/'test.db';douk.JOBS=Path(self.temp.name)/'jobs'
        playback.SETTINGS=Path(self.temp.name)/'playback.json';douk.QUEUE.clear();douk.STARTED=False
        store.init_db();douk.init_tables();corpus.init()
        self.uid='MS4wLjABAAAA_DAILY_OWN';self.peer='MS4wLjABAAAA_DAILY_PEER'
        intelligence.add_account(self.uid,'自己','own');intelligence.add_account(self.peer,'同行','peer')
        self.now=datetime(2026,11,15,8,0,tzinfo=sync.TZ)
        self.mocks=[patch.object(sync,'clock',return_value=self.now),patch.object(native_monitor.integrations,'python',return_value=Path(sys.executable)),
                    patch.object(douk,'settings',return_value={'cookie':'test-daily-cookie'}),patch.object(tikhub.requests,'request',side_effect=AssertionError('No paid transport'))]
        for mock in self.mocks:mock.start()

    def tearDown(self):
        for mock in reversed(self.mocks):mock.stop()
        douk.QUEUE.clear()
        if store._CONN:store._CONN.close()
        store._CONN=None;store.DB_PATH,douk.JOBS,douk.STARTED,playback.SETTINGS=self.old;self.temp.cleanup()

    def enable(self,**kw):return sync.save({'enabled':True,'at_time':'09:00','pages':3,**kw})

    def test_disabled_default_is_independent_of_paid_playback_schedule(self):
        self.assertFalse(sync.config()['enabled']);self.assertIsNone(sync.tick(self.now.replace(hour=10)))
        self.enable();self.assertFalse(monitoring.config()['enabled']);self.assertFalse(playback.settings()['key_set'])

    def test_server_scheduler_checks_new_works_even_when_playback_is_disabled(self):
        import discovery,discovery_hub,ip_radar
        scheduler=monitoring.MonitorScheduler()
        with patch.object(monitoring,'tick'),patch.object(sync,'tick',side_effect=scheduler.stop) as check,patch.object(discovery,'tick'),patch.object(discovery_hub,'tick'),patch.object(ip_radar,'tick'):
            scheduler.run();check.assert_called_once_with()

    def test_invalid_config_is_rejected_before_saving(self):
        for value in [{'enabled':'yes'},{'at_time':'25:00'},{'at_time':'9:00'},{'pages':0},{'pages':6},{'pages':True},{'provider':'tikhub'}]:
            with self.subTest(value=value),self.assertRaises(ValueError):sync.save(value)
        self.assertEqual(sync.config()['revision'],0)

    def test_daily_slot_only_once_across_restart_and_setting_edits(self):
        self.enable();self.assertEqual(sync.next_run(),'2026-11-15T09:00:00+08:00')
        with patch.object(douk,'STARTED',True):
            self.assertIsNone(sync.tick(self.now.replace(hour=8,minute=59)))
            rid=sync.tick(self.now.replace(hour=9,minute=1));self.assertIsNotNone(rid)
            request=douk.read(douk.metadata(douk.QUEUE[0]).parent/'request.json')
            self.assertEqual(request['endpoint'],'mcpro');self.assertNotIn('allow_charges',request)
            self.assertNotIn('operation_id',request);self.assertEqual(request['monitor_metadata']['accounts'],[self.uid,self.peer])
            jid=douk.QUEUE[0];meta=douk.read(douk.metadata(jid));douk.atomic(douk.metadata(jid),{**meta,'status':'completed','count':20})
            douk.atomic(douk.metadata(jid).parent/'result.json',{'new_works':4})
            store._CONN.close();store._CONN=None;sync.recover()
            self.assertIsNone(sync.tick(self.now.replace(hour=10)))
            sync.save({'at_time':'11:00'})
            self.assertIsNone(sync.tick(self.now.replace(hour=12)))
        result=sync.status()['history'][0]
        self.assertEqual((result['works'],result['new_works'],result['status']),(20,4,'completed'))
        self.assertEqual(len(douk.QUEUE),1);self.assertEqual(tikhub.usage(),0)

    def test_enabled_watchlist_is_resolved_each_day_including_new_accounts(self):
        self.enable();intelligence.add_account(self.uid+'_NEW','新账号','peer')
        store.x('UPDATE tracked_accounts SET enabled=0 WHERE sec_uid=?',(self.peer,))
        with patch.object(douk,'STARTED',True):sync.tick(self.now.replace(hour=10))
        request=douk.read(douk.metadata(douk.QUEUE[0]).parent/'request.json')
        self.assertEqual(set(request['monitor_metadata']['accounts']),{self.uid,self.uid+'_NEW'})

    def test_late_enable_waits_until_tomorrow_and_explicit_run_is_still_available(self):
        with patch.object(sync,'clock',return_value=self.now.replace(hour=12)):
            self.enable();self.assertEqual(sync.next_run(),'2026-11-16T09:00:00+08:00');self.assertIsNone(sync.tick())
            with patch.object(douk,'STARTED',True):r=sync.run_now()['run']
        self.assertTrue(r['slot'].startswith('manual:'));self.assertEqual(r['status'],'queued')

    def test_restart_catches_only_today_without_backfilling_every_missed_day(self):
        self.enable()
        with patch.object(douk,'STARTED',True):
            self.assertIsNotNone(sync.tick(self.now.replace(hour=12)+timedelta(days=4)))
            self.assertIsNone(sync.tick(self.now.replace(hour=12)+timedelta(days=4)))
        rows=store.q('SELECT slot FROM account_sync_runs');self.assertEqual(rows,[{'slot':'daily:2026-11-19'}])

    def test_missing_cookie_records_failure_without_paid_fallback_or_daily_retry(self):
        self.enable()
        with patch.object(douk,'settings',return_value={}),patch.object(douk,'submit') as submit,patch.object(tikhub,'plan',side_effect=AssertionError('No paid fallback')):
            sync.tick(self.now.replace(hour=10));self.assertIsNone(sync.tick(self.now.replace(hour=11)));submit.assert_not_called()
        self.assertEqual(sync.status()['history'][0]['status'],'blocked')

    def test_overlapping_manual_and_daily_work_cannot_queue_duplicate_jobs(self):
        self.enable()
        with patch.object(douk,'STARTED',True):
            sync.run_now()
            with self.assertRaises(ValueError):sync.run_now()
            self.assertIsNone(sync.tick(self.now.replace(hour=10)))
        self.assertEqual(len(douk.QUEUE),1)

    def test_disabling_or_changing_scope_blocks_previously_queued_job(self):
        self.enable()
        with patch.object(douk,'STARTED',True):sync.tick(self.now.replace(hour=10))
        request=douk.read(douk.metadata(douk.QUEUE[0]).parent/'request.json')
        self.assertTrue(sync.job_allowed(request))
        sync.save({'enabled':False});self.assertFalse(sync.job_allowed(request))
        with patch.object(native_monitor.integrations,'execute') as execute:douk.consume();execute.assert_not_called()
        self.assertEqual(sync.status()['history'][0]['status'],'failed')

    def test_unchanged_save_does_not_cancel_job_and_queue_records_result(self):
        self.enable()
        with patch.object(douk,'STARTED',True):sync.tick(self.now.replace(hour=10))
        revision=sync.config()['revision'];self.enable();self.assertEqual(sync.config()['revision'],revision)
        with patch.object(native_monitor.integrations,'execute',return_value={'ok':True,'data':[{'aweme_id':'7703151458754472787'}],'new_works':1,'message':'Pro 已同步 1 条作品；未调用 TikHub'}):douk.consume()
        result=sync.status()['history'][0]
        self.assertEqual((result['works'],result['new_works'],result['status']),(1,1,'completed'))

    def test_claim_crash_survives_restart_without_duplicate_submission(self):
        self.enable()
        with patch.object(douk,'submit',side_effect=SystemExit('crash')),self.assertRaises(SystemExit):sync.tick(self.now.replace(hour=10))
        sync.recover()
        with patch.object(douk,'submit') as submit:
            self.assertIsNone(sync.tick(self.now.replace(hour=11)));submit.assert_not_called()
        self.assertEqual(sync.status()['history'][0]['status'],'interrupted')


if __name__=='__main__':unittest.main()

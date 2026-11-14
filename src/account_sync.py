"""Durable daily discovery of watched creators' new works through Pro only."""
from datetime import datetime,time,timedelta,timezone
import json
import re
import threading
import uuid

import douk
import intelligence
import native_monitor
import store

TZ=timezone(timedelta(hours=8))
LOCK=threading.RLock()
FIELDS={'enabled','at_time','pages'}
ACTIVE={'started','queued','running'}


def clock():return datetime.now(TZ)


def init():
    intelligence.init_account_tables()
    store.x('''CREATE TABLE IF NOT EXISTS account_sync_policy (
        id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,
        updated_at TEXT NOT NULL,config_json TEXT NOT NULL)''')
    store.x('''CREATE TABLE IF NOT EXISTS account_sync_runs (
        id TEXT PRIMARY KEY,slot TEXT NOT NULL UNIQUE,scheduled_for TEXT NOT NULL,
        created_at TEXT NOT NULL,status TEXT NOT NULL,job_id TEXT,
        accounts INTEGER NOT NULL DEFAULT 0,works INTEGER NOT NULL DEFAULT 0,
        new_works INTEGER NOT NULL DEFAULT 0,message TEXT,config_json TEXT NOT NULL)''')


def config():
    init();rows=store.q('SELECT * FROM account_sync_policy WHERE id=1')
    defaults={'enabled':False,'at_time':'09:00','pages':3,'revision':0,'updated_at':''}
    if not rows:return defaults
    row=rows[0]
    return {**defaults,**json.loads(row['config_json']),'revision':row['revision'],'updated_at':row['updated_at']}


def validate(data):
    if not isinstance(data,dict) or set(data)-FIELDS:raise ValueError('新作品同步设置格式错误')
    cfg={k:v for k,v in config().items() if k in FIELDS};cfg.update(data)
    if not isinstance(cfg['enabled'],bool):raise ValueError('同步开关必须为布尔值')
    if not isinstance(cfg['at_time'],str) or not re.fullmatch(r'\d{2}:\d{2}',cfg['at_time']):raise ValueError('同步时间格式为 HH:MM')
    try:time.fromisoformat(cfg['at_time'])
    except ValueError:raise ValueError('同步时间无效') from None
    if isinstance(cfg['pages'],bool) or not re.fullmatch(r'[1-5]',str(cfg['pages'])):raise ValueError('每个账号可同步 1 至 5 页')
    cfg['pages']=int(cfg['pages'])
    return cfg


def save(data):
    with LOCK:
        cfg=validate(data);previous=config()
        # Saving an unchanged form must not invalidate queued daily work.
        if cfg!={k:previous[k] for k in FIELDS}:
            store.x('''INSERT INTO account_sync_policy VALUES(1,?,?,?) ON CONFLICT(id) DO UPDATE SET
                revision=excluded.revision,updated_at=excluded.updated_at,config_json=excluded.config_json''',
                (previous['revision']+1,clock().isoformat(timespec='seconds'),json.dumps(cfg)))
    return status()


def due(cfg,now):
    if not cfg['enabled']:return None
    scheduled=datetime.combine(now.date(),time.fromisoformat(cfg['at_time']),TZ)
    updated=datetime.fromisoformat(cfg['updated_at']) if cfg['updated_at'] else now
    return scheduled if updated<scheduled<=now else None


def next_run(cfg=None,now=None):
    cfg=cfg or config();now=now or clock()
    if not cfg['enabled']:return None
    candidate=datetime.combine(now.date(),time.fromisoformat(cfg['at_time']),TZ)
    updated=datetime.fromisoformat(cfg['updated_at']) if cfg['updated_at'] else now
    if candidate<=max(now,updated) or store.q('SELECT id FROM account_sync_runs WHERE slot=?',('daily:'+candidate.date().isoformat(),)):
        candidate+=timedelta(days=1)
    return candidate.isoformat(timespec='seconds')


def reconcile():
    for run in store.q("SELECT id,job_id FROM account_sync_runs WHERE status IN ('queued','running') AND job_id IS NOT NULL"):
        try:
            job=douk.job(run['job_id']);result=douk.read(douk.metadata(run['job_id']).parent/'result.json',{})
            message=job.get('message') or ('正在同步账号作品' if job['status']=='running' else '已加入采集队列')
            store.x('UPDATE account_sync_runs SET status=?,works=?,new_works=?,message=? WHERE id=?',
                    (job['status'],job.get('count',0),result.get('new_works',0),message,run['id']))
        except ValueError:
            store.x("UPDATE account_sync_runs SET status='interrupted',message='关联采集任务不存在，可手动重新同步' WHERE id=?",(run['id'],))


def recover():
    with LOCK:
        init()
        store.x("UPDATE account_sync_runs SET status='interrupted',message='服务重启时提交未完成，本轮未自动重发' WHERE status='started'")
        reconcile()


def status():
    with LOCK:
        cfg=config();reconcile()
        accounts=[{k:a.get(k) for k in ('sec_uid','nickname','note')} for a in intelligence.list_tracked_accounts() if a['enabled']]
        readiness={'allowed':False,'reason':'暂无启用监控的账号'}
        if accounts:
            plan=native_monitor.prepare({'action':'account','pages':cfg['pages']})
            readiness={k:plan[k] for k in ('allowed','reason')}
        return {'config':cfg,'next_run':next_run(cfg),'timezone':'Asia/Shanghai','provider':'MediaCrawlerPro','paid':False,
                'accounts':accounts,'readiness':readiness,
                'history':store.q('SELECT id,slot,scheduled_for,created_at,status,job_id,accounts,works,new_works,message FROM account_sync_runs ORDER BY created_at DESC,rowid DESC LIMIT 15')}


def _start(now,manual=False):
    with LOCK:
        cfg=config();reconcile()
        if manual:
            if not cfg['enabled']:raise ValueError('请先启用并保存每日新作品同步')
            scheduled=now;slot='manual:'+uuid.uuid4().hex
        else:
            scheduled=due(cfg,now)
            if scheduled is None:return None
            slot='daily:'+scheduled.date().isoformat()
        if store.q("SELECT id FROM account_sync_runs WHERE status IN ('started','queued','running')"):
            # A manual sync covering this time takes precedence; the scheduler
            # can retry after it completes without losing today's daily slot.
            if manual:raise ValueError('新作品同步正在执行，请等待当前任务完成')
            return None
        rid=uuid.uuid4().hex[:16]
        with store._LOCK:
            conn=store.get_conn()
            cur=conn.execute('''INSERT OR IGNORE INTO account_sync_runs
                (id,slot,scheduled_for,created_at,status,config_json) VALUES(?,?,?,?,?,?)''',
                (rid,slot,scheduled.isoformat(timespec='seconds'),now.isoformat(timespec='seconds'),'started',json.dumps(cfg)))
            conn.commit()
            if cur.rowcount!=1:return None
        try:
            prepared=native_monitor.prepare({'action':'account','pages':cfg['pages']})
            store.x('UPDATE account_sync_runs SET accounts=? WHERE id=?',(prepared['units'],rid))
            if not prepared['allowed']:
                store.x("UPDATE account_sync_runs SET status='blocked',message=? WHERE id=?",(prepared['reason'],rid))
                return rid
            request={**prepared['request'],'account_sync_run_id':rid,
                     'title':'新作品同步 · '+('立即执行' if manual else '每日自动')+' · Pro'}
            job=douk.submit(request)
            store.x("UPDATE account_sync_runs SET status='queued',job_id=?,message='已加入 Pro 采集队列' WHERE id=?",(job['id'],rid))
        except Exception as error:
            store.x("UPDATE account_sync_runs SET status='failed',message=? WHERE id=?",(douk.clean(str(error))[:300],rid))
        return rid


def tick(now=None):return _start(now or clock())


def run_now():
    rid=_start(clock(),manual=True)
    result=status()
    result['run']=next(r for r in result['history'] if r['id']==rid)
    return result


def job_allowed(request):
    rid=request.get('account_sync_run_id')
    if not rid:return True
    with LOCK:
        cfg=config();rows=store.q('SELECT config_json FROM account_sync_runs WHERE id=?',(rid,))
        if not rows or not cfg['enabled'] or json.loads(rows[0]['config_json'])['revision']!=cfg['revision']:return False
        enabled={a['sec_uid'] for a in intelligence.list_tracked_accounts() if a['enabled']}
        options=request.get('monitor_metadata') or {}
        accounts=options.get('accounts') or []
        return request.get('endpoint')=='mcpro' and request.get('action')=='crawl' and options.get('action')=='account' and bool(accounts) and set(accounts)<=enabled

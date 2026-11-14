"""Free creator metadata synchronization, isolated from paid playback transport."""
import hashlib
import json
import re

import douk
import integrations
import intelligence
import playback
import store


def prepare(data):
    action=data.get('action','account')
    if action not in {'account','video'}:raise ValueError('Pro 元数据仅支持账号作品或作品详情')
    try:pages=int(data.get('pages',1))
    except (ValueError,TypeError):raise ValueError('页数必须为整数') from None
    if not 1<=pages<=5:raise ValueError('每次最多采集 5 页')
    account=str(data.get('account') or '')
    if action=='account':
        accounts=[r for r in intelligence.list_tracked_accounts() if r['enabled'] and (not account or r['sec_uid']==account)]
        if not accounts:raise ValueError('请先添加并启用监控账号')
        ids=[r['sec_uid'] for r in accounts];mode='creator';videos=[];units=len(ids)
        text='\n'.join('https://www.douyin.com/user/'+uid for uid in ids)
    else:
        raw=data.get('video_ids')
        if raw is None:raw=[v for v in re.split(r'[\s,，]+',str(data.get('input') or '').strip()) if v]
        videos=playback.ids(raw)
        if len(videos)>50:raise ValueError('每次最多采集 50 条作品详情')
        ids=[];mode='detail';pages=1;units=len(videos)
        text='\n'.join('https://www.douyin.com/video/'+aid for aid in videos)
    options={'action':action,'accounts':ids,'video_ids':videos,'pages':pages,'limit':20*pages if action=='account' else units}
    request={'endpoint':'mcpro','action':'crawl','platform':'dy','mode':mode,'input':text,
             'count':options['limit'],'comments':False,'max_comments':0,'monitor_metadata':options,
             'title':'同步账号作品 · Pro' if action=='account' else '采集作品详情 · Pro'}
    reason=''
    if not integrations.python('MediaCrawlerPro-Python').is_file():reason='MediaCrawlerPro 运行环境未安装，请在设置中检查采集服务'
    elif not douk.settings(False).get('cookie'):reason='普通抖音登录尚未同步，请在设置中更新登录；不会自动改用付费接口'
    fingerprint=hashlib.sha256(json.dumps(request,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {'action':action,'title':request['title'],'paid':False,'calls':0,'native_pages':pages*units if action=='account' else units,
            'units':units,'provider':'MediaCrawlerPro','fingerprint':fingerprint,'allowed':not reason,'reason':reason,'request':request}


def finish(capture, options, job_id):
    expected_users=set(options.get('accounts') or []);expected_videos=set(options.get('video_ids') or [])
    rows=[];errors=list(capture.get('errors') or [])
    for raw in capture.get('items') or []:
        item=douk.normalize(raw)
        if not item or not item['sec_uid'] or expected_users and item['sec_uid'] not in expected_users or expected_videos and item['aweme_id'] not in expected_videos:
            errors.append({'error':'返回的账号或作品超出本次范围，未导入'});continue
        rows.append(raw)
    aids=[douk.normalize(row)['aweme_id'] for row in rows]
    known={r['aweme_id'] for r in store.q('SELECT aweme_id FROM tracked_account_videos WHERE aweme_id IN ('+','.join('?' for _ in aids)+')',aids)} if aids else set()
    result=douk.import_rows(rows,source='mcpro_python',event_key='native-monitor:'+job_id)
    # Original display identities come from the captured native responses, never
    # the anonymized content-library projection or a nickname match.
    data=[{**douk.normalize(row),'source':'mcpro_python'} for row in rows]
    if expected_users:
        for uid in {item['sec_uid'] for item in data}:
            store.x('UPDATE tracked_accounts SET last_scan_at=?,last_error=NULL,scan_pages=? WHERE sec_uid=?',
                    (store.now_str(),capture.get('pages',{}).get(uid,0),uid))
    return {'data':data,'imported':result,'errors':errors,'new_works':len(set(aids)-known),'paid':False,'provider':'MediaCrawlerPro',
            'native_pages':sum(capture.get('pages',{}).values())}

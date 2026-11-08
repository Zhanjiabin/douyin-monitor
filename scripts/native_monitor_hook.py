"""Retain raw public identities before Pro's anonymized content projection.

No extra requests are made by this hook. Creator pagination is bounded before
upstream processing; capture is durable even if a later page fails.
"""
import json
from pathlib import Path


class Capture:
    def __init__(self, options, path):
        self.options=options; self.path=Path(path); self.items={}; self.pages={}; self.errors=[]

    def save(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        temp=self.path.with_suffix('.tmp')
        temp.write_text(json.dumps({'items':list(self.items.values()),'pages':self.pages,'errors':self.errors},ensure_ascii=False),encoding='utf-8')
        temp.replace(self.path)

    def add(self, row, expected_user=None, expected_video=None):
        if not isinstance(row,dict):return
        aid=str(row.get('aweme_id') or '')
        author=row.get('author')
        uid=author.get('sec_uid') if isinstance(author,dict) else None
        if not aid or not uid or expected_user and uid!=expected_user or expected_video and aid!=expected_video:
            self.errors.append({'error':'返回作品或作者身份不一致，已跳过'})
            return
        self.items[aid]=row

    def posts(self, uid, response):
        if not isinstance(response,dict) or not isinstance(response.get('aweme_list'),list):
            raise ValueError('Pro 未返回主页作品，可能需要更新普通抖音登录；未切换付费接口')
        self.pages[uid]=self.pages.get(uid,0)+1
        rows=response['aweme_list'][:max(0,int(self.options['limit'])-sum(r['author']['sec_uid']==uid for r in self.items.values()))]
        for row in rows:self.add(row,expected_user=uid)
        self.save()
        stop=self.pages[uid]>=int(self.options['pages']) or len(rows)<len(response['aweme_list'])
        return {**response,'aweme_list':rows,'has_more':0 if stop else response.get('has_more',0)}


def install(client_class, options, path):
    capture=Capture(options,path)
    original_posts=client_class.get_user_aweme_posts
    async def posts(self,sec_user_id,max_cursor='0'):
        if sec_user_id not in options.get('accounts',[]):raise ValueError('主页请求超出所选监控账号')
        if capture.pages.get(sec_user_id,0)>=int(options['pages']):return {'aweme_list':[],'has_more':0}
        return capture.posts(sec_user_id,await original_posts(self,sec_user_id,max_cursor))
    client_class.get_user_aweme_posts=posts
    original_get=client_class.get
    async def get(self,uri,*args,**kwargs):
        response=await original_get(self,uri,*args,**kwargs)
        if '/aweme/detail/' in uri:
            params=args[0] if args else kwargs.get('params',{})
            aid=str((params or {}).get('aweme_id') or '')
            if aid in options.get('video_ids',[]):
                capture.add(response.get('aweme_detail') if isinstance(response,dict) else None,expected_video=aid);capture.save()
        return response
    client_class.get=get
    return capture

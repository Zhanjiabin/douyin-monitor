"""Repair missing watched covers from saved receipts, without provider API calls."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import douk,media_cache,store


def repair(limit=50,apply=False):
    missing=store.q("SELECT aweme_id FROM tracked_account_videos WHERE COALESCE(cover_path,'')='' ORDER BY create_time DESC LIMIT ?",(min(200,max(1,int(limit))),))
    wanted={r['aweme_id'] for r in missing};candidates={}
    def inspect(value):
        if isinstance(value,list):
            for item in value:inspect(item)
        elif isinstance(value,dict):
            aid=str(value.get('aweme_id') or '')
            if aid in wanted:
                item=douk.normalize(value)
                if item and item['cover_urls']:candidates.setdefault(aid,tuple(item['cover_urls']))
            for item in value.values():
                if isinstance(item,(dict,list)):inspect(item)
    for row in store.q("SELECT content_id,raw_json FROM content_library WHERE platform='dy'"):
        if row['content_id'] in wanted:
            try:inspect(json.loads(row['raw_json'] or '{}'))
            except (TypeError,ValueError):pass
    for path in sorted(douk.JOBS.glob('*/result.json'),key=lambda p:p.stat().st_mtime,reverse=True):
        if wanted<=candidates.keys():break
        inspect(douk.read(path,{}))
    repaired=[]
    if apply:
        saved=media_cache.cache_images(list(candidates.values()))
        for aid,urls in candidates.items():
            if path:=saved.get(urls):
                store.x("UPDATE tracked_account_videos SET cover_path=? WHERE aweme_id=? AND COALESCE(cover_path,'')=''",(path,aid))
                repaired.append(aid)
    return {'missing_checked':len(missing),'receipts_found':len(candidates),'repaired':repaired,'remaining':len(missing)-len(repaired),'paid_calls':0,'applied':apply}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit',type=int,default=50);parser.add_argument('--apply',action='store_true')
    args=parser.parse_args();print(json.dumps(repair(args.limit,args.apply),ensure_ascii=False))

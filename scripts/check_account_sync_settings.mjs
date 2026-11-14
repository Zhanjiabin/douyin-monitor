// Dependency-free DOM unit harness; does not open or control a browser.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const html=fs.readFileSync(new URL('../src/webui/workbench.html',import.meta.url),'utf8');
const ids=['accountSyncForm','accountSyncEnabled','accountSyncTime','accountSyncPages','accountSyncSave','accountSyncNow','accountSyncNext','accountSyncScope','accountSyncReadiness','accountSyncError','accountSyncHistory'];
for(const id of ids)assert.equal((html.match(new RegExp(`id="${id}"`,'g'))||[]).length,1,id);
class Element{
  value='';checked=false;disabled=false;textContent='';innerHTML='';listeners={};
  addEventListener(type,fn){this.listeners[type]=fn;}
  querySelectorAll(){return [elements.accountSyncEnabled,elements.accountSyncTime,elements.accountSyncPages];}
}
const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
const callbacks={},requests=[],checks=[];
let data={config:{enabled:false,at_time:'09:00',pages:3},next_run:null,accounts:[{sec_uid:'test',nickname:'测试账号'}],readiness:{allowed:true,reason:''},history:[]};
let rejectSave=false,saveGate=null;
const copy=()=>structuredClone(data);
async function fetch(path,options){
  assert.match(path,/^\/api\/account-sync\/(status|settings|run)$/);
  requests.push({path,body:options?.body?JSON.parse(options.body):null});
  if(path.endsWith('/settings')){
    if(saveGate)await saveGate;
    if(rejectSave)return {ok:false,json:async()=>({error:'保存失败，请重试'})};
    data.config=JSON.parse(options.body);data.next_run='2026-11-16T09:00:00+08:00';
  }
  if(path.endsWith('/run'))data.history=[{id:'run',slot:'manual:test',scheduled_for:'2026-11-15T02:00:00+08:00',status:'queued',job_id:'a'.repeat(16),new_works:0,works:0}];
  return {ok:true,json:async()=>copy()};
}
const context=vm.createContext({location:{pathname:'/settings'},document:{hidden:false,querySelector:s=>{assert.ok(elements[s.slice(1)],s);return elements[s.slice(1)];}},fetch,
  addEventListener:(name,fn)=>callbacks[name]=fn,setInterval:fn=>callbacks.poll=fn});
vm.runInContext(fs.readFileSync(new URL('../src/webui/account-sync-settings.js',import.meta.url),'utf8'),context);
const settle=()=>new Promise(resolve=>setImmediate(resolve));await settle();
assert.equal(elements.accountSyncEnabled.checked,false);assert.equal(elements.accountSyncNow.disabled,true);
assert.match(elements.accountSyncNext.textContent,/未启用/);assert.equal(elements.accountSyncScope.textContent,'测试账号');checks.push('默认关闭、账号范围与按钮状态');
elements.accountSyncEnabled.checked=true;elements.accountSyncForm.listeners.input();
assert.match(elements.accountSyncError.textContent,/保存/);
let unblock;saveGate=new Promise(resolve=>unblock=resolve);
const save=elements.accountSyncForm.onsubmit({preventDefault(){}});
assert.equal(elements.accountSyncSave.disabled,true);assert.equal(elements.accountSyncTime.disabled,true);
await elements.accountSyncForm.onsubmit({preventDefault(){}});assert.equal(requests.filter(r=>r.path.endsWith('/settings')).length,1);
unblock();await save;saveGate=null;
assert.equal(elements.accountSyncNow.disabled,false);assert.match(elements.accountSyncNext.textContent,/北京时间/);checks.push('保存参数与重复提交保护');
await elements.accountSyncNow.onclick();assert.equal(elements.accountSyncNow.disabled,true);assert.equal(elements.accountSyncNow.textContent,'同步中…');checks.push('立即执行进入队列，阻止重复执行');
data.history[0]={...data.history[0],status:'completed',works:54,new_works:4};callbacks.poll();await settle();
assert.match(elements.accountSyncHistory.innerHTML,/新增 4 条 · 同步 54 条/);assert.equal(elements.accountSyncNow.disabled,false);
elements.accountSyncTime.value='10:30';elements.accountSyncForm.listeners.input();callbacks.poll();await settle();
assert.equal(elements.accountSyncTime.value,'10:30');assert.equal(elements.accountSyncNow.disabled,true);checks.push('轮询结果与未保存草稿互不覆盖');
rejectSave=true;await elements.accountSyncForm.onsubmit({preventDefault(){}});assert.match(elements.accountSyncError.textContent,/保存失败/);assert.equal(elements.accountSyncSave.disabled,false);
rejectSave=false;await elements.accountSyncForm.onsubmit({preventDefault(){}});assert.equal(elements.accountSyncError.textContent,'');checks.push('失败提示清晰，保留草稿并可重试');
data.readiness={allowed:false,reason:'普通抖音登录已失效'};callbacks.poll();await settle();assert.equal(elements.accountSyncNow.disabled,true);assert.match(elements.accountSyncReadiness.textContent,/登录/);
console.log(JSON.stringify({checks,requests:requests.length,browser_control:false,paid_calls:0}));

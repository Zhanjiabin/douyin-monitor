(() => {
  'use strict';
  if(location.pathname!=='/settings')return;
  const $=s=>document.querySelector(s);
  const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const labels={started:'准备中',queued:'排队中',running:'同步中',completed:'完成',partial:'部分完成',blocked:'未就绪',failed:'失败',cancelled:'已取消',interrupted:'已中断'};
  let current=null,dirty=false,busy=false,loading=false,version=0;
  async function api(path,body){const r=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const data=await r.json();if(!r.ok||data.error)throw Error(data.error||'读取失败');return data;}
  function values(){return {enabled:$('#accountSyncEnabled').checked,at_time:$('#accountSyncTime').value,pages:Number($('#accountSyncPages').value)};}
  function buttons(){
    $('#accountSyncSave').disabled=busy;
    const active=current?.history.some(r=>['started','queued','running'].includes(r.status));
    $('#accountSyncNow').disabled=busy||dirty||!current?.config.enabled||!!active||!current?.readiness.allowed;
    $('#accountSyncNow').textContent=active?'同步中…':'立即同步';
  }
  function render(data){
    current=data;
    if(!dirty){$('#accountSyncEnabled').checked=data.config.enabled;$('#accountSyncTime').value=data.config.at_time;$('#accountSyncPages').value=String(data.config.pages);}
    $('#accountSyncNext').textContent=data.config.enabled?(data.next_run?'下次 '+data.next_run.slice(0,16).replace('T',' ')+' · 北京时间':'等待执行'):'未启用 · 北京时间';
    $('#accountSyncScope').textContent=data.accounts.map(a=>a.nickname||a.note||'未命名账号').join('、')||'暂无启用监控的账号';
    $('#accountSyncReadiness').textContent=data.readiness.allowed?'':data.readiness.reason;
    $('#accountSyncHistory').innerHTML=data.history.map(r=>`<tr><td>${esc(r.scheduled_for.slice(0,16).replace('T',' '))}</td><td>${r.slot.startsWith('daily:')?'每日自动':'立即同步'}</td><td>${r.job_id?`<a class="text-link" href="/collect?job=${esc(r.job_id)}">${esc(labels[r.status]||r.status)}</a>`:esc(labels[r.status]||r.status)}</td><td>${['completed','partial'].includes(r.status)?`新增 ${r.new_works} 条 · 同步 ${r.works} 条`:esc(r.message||'')}${['completed','partial'].includes(r.status)&&r.status==='partial'?' · 部分账号未完成':''}</td></tr>`).join('')||'<tr><td colspan="4" class="wb-empty">尚无新作品同步记录</td></tr>';
    buttons();
  }
  async function load(){if(loading||busy)return;loading=true;const v=version;try{const data=await api('/api/account-sync/status');if(v===version)render(data);}catch(e){if(v===version)$('#accountSyncError').textContent=e.message;}finally{loading=false;}}
  function changed(){dirty=true;version++;$('#accountSyncError').textContent='设置已修改，请保存后执行';buttons();}
  $('#accountSyncForm').addEventListener('input',changed);$('#accountSyncForm').addEventListener('change',changed);
  $('#accountSyncForm').onsubmit=async e=>{
    e.preventDefault();if(busy)return;busy=true;version++;buttons();$('#accountSyncError').textContent='';
    const fields=[...$('#accountSyncForm').querySelectorAll('input,select')];fields.forEach(el=>el.disabled=true);
    try{const data=await api('/api/account-sync/settings',values());dirty=false;render(data);}
    catch(error){$('#accountSyncError').textContent=error.message;}
    finally{busy=false;fields.forEach(el=>el.disabled=false);buttons();}
  };
  $('#accountSyncNow').onclick=async()=>{
    if(busy||dirty)return;busy=true;version++;buttons();$('#accountSyncError').textContent='';
    try{const data=await api('/api/account-sync/run',{});render(data);if(data.run?.status==='failed'||data.run?.status==='blocked')$('#accountSyncError').textContent=data.run.message;}
    catch(error){$('#accountSyncError').textContent=error.message;}
    finally{busy=false;buttons();}
  };
  addEventListener('settings-reload-requested',load);addEventListener('gc-data-updated',load);
  setInterval(()=>{if(!document.hidden&&!busy)load();},15000);load();
})();

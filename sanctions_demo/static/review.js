'use strict';
const $=s=>document.querySelector(s);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const names={tcl:'TCL',best_buy:'Best Buy',mindray:'Mindray',solarworld:'SolarWorld',committee:'301委员会',ustr:'USTR'};
const initials={tcl:'TCL',best_buy:'BB',mindray:'MR',solarworld:'SW',committee:'301',ustr:'US'};
const roles={tcl:'电视生产企业',best_buy:'电视零售企业',mindray:'医疗设备企业',solarworld:'太阳能制造企业',committee:'审查与建议',ustr:'最终模拟处置'};
const products={'8528.72.64':'平板彩色电视','9018.12.00':'医用超声设备','8458.11.00':'数控卧式车床'};
const shortProducts={'8528.72.64':'电视','9018.12.00':'超声设备','8458.11.00':'车床'};
const taskNames={opinion:'企业陈述',questions:'委员会提问',response:'企业答复',recommendation:'委员会建议',decision:'USTR模拟处置'};
const stateNames={proposed:'仍在拟议清单',retained_proposal:'模拟保留提案',removed_from_proposal:'模拟移出提案',pending_supplement:'等待补充材料'};
const outcomes={retain:'模拟保留',delete:'模拟删除',needs_more_info:'待补充材料'};
const phases=[{label:'企业陈述',start:1},{label:'质询与答复',start:5},{label:'审查建议',start:10},{label:'USTR处置',start:11}];
const icons={
 '8528.72.64':'<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
 '9018.12.00':'<rect x="3" y="2" width="16" height="13" rx="2"/><path d="M6 19h14M9 15v4m7-4v4M7 10l2-3 3 4 3-5m4 4h2v7"/>',
 '8458.11.00':'<path d="M2 18h20v3H2zM4 18V7h5v11m0-8h9v8m0-10h3v10M5 3h3v4"/>'
};
let data,run,position=1,busy=true,current,choice=0,drawerEvent=1,mode='replay',savedRuns=[],pollTimer,pauseRequested=false,loadSerial=0;
const frames=new Map();
async function api(path,options={}){const r=await fetch(path,{...options,headers:{'Content-Type':'application/json','X-Demo-Action':'local'}});let v;try{v=await r.json();}catch{throw Error('无法连接本地服务，请确认演示服务已经启动。');}if(!r.ok)throw Error(typeof v.detail==='string'?v.detail:'操作未完成，请重试。');return v;}
function fail(e){$('#error').textContent=e.message;$('#error').hidden=false;}
function avatar(id){return `<span class="avatar ${['committee','ustr'].includes(id)?'authority':''}" aria-hidden="true">${initials[id]}</span>`;}
function phaseIndex(p){return p>=11?3:p>=10?2:p>=5?1:0;}
function drawer(title,html,caption='详细资料'){ $('#drawer-title').textContent=title;$('#drawer-caption').textContent=caption;$('#drawer-body').innerHTML=html;if(!$('#drawer').open)$('#drawer').showModal();$('#drawer').focus({preventScroll:true});$('#drawer').scrollTop=0; }
function material(m){const src=m.source||data.materials.find(x=>x.id===m.id)?.source;return `<div class="material"><span class="material-kind">${m.category==='teaching_setting'?'企业教学设定 · 未独立证实':'官方事实'}</span><h3>${esc(m.label)}</h3><p>${esc(m.text)}</p>${src?`<div class="source">${esc(src.label)} · ${esc(src.location)}<br><a href="${esc(src.url)}" target="_blank" rel="noopener">查看公开原文 ↗</a>　<a href="/api/sources/${encodeURIComponent(src.id)}" target="_blank" rel="noopener">本地原始资料 ↗</a></div>`:''}</div>`;}
async function actorCard(id){const packet=await api('/api/actors/'+id),a=packet.actor;drawer(a.label,`<div class="permission">${a.policy_update_authority?'负责最终模拟处置，经程序审查后可以更新本场产品状态。':'提供意见、答复或建议，不能直接改变产品清单。'}</div><dl><dt>本场职责</dt><dd>${esc(a.function)}</dd><dt>主要关注</dt><dd>${a.concerns.map(esc).join('、')}</dd><dt>允许的行动</dt><dd>${a.allowed_actions.map(esc).join('、')}</dd><dt>涉及产品</dt><dd>${a.product_scope.length?a.product_scope.map(x=>esc(products[x])+' · '+esc(x)).join('<br>'):esc(a.out_of_scope_request)}</dd></dl><details><summary>查看初始可见资料（${packet.materials.length}条）</summary>${packet.materials.map(material).join('')}</details><p class="file-warning role-disclaimer">企业立场属于教学设定；不代表真实企业或政府当前意见。</p>`,'参与角色 / 资料与权限');}
async function outputFor(v){if(v.item?.status==='accepted'){const f=await api(`/api/files/${mode}/${run}/${v.item.folder}/output.json`);v.output=JSON.parse(f.text);}return v;}
async function frame(p){if(frames.has(p))return frames.get(p);const v=await outputFor(await api(`/api/${mode}/${run}?position=${p}`));frames.set(p,v);return v;}
function titleFor(f){if(f.item.status==='failed')return '本次失败 · 未接收';const o=f.output,t=f.item.task;if(t==='opinion'){const labels=(o.product_requests||[]).map(r=>`${{delete:'请求删除',retain:'请求保留',add:'请求新增'}[r.request]||r.request}${shortProducts[r.hts]||r.hts}税目`);(o.out_of_scope_requests||[]).forEach(r=>labels.push('请求新增'+r.product_label));return labels.join('；')||'提出企业意见';}return {questions:'向四家企业提出审查问题',response:'回应委员会的补充材料要求',recommendation:'逐产品提出清单审查建议',decision:'逐产品作出模拟处置'}[t];}
function tabs(labels,index){return `<div class="targets" aria-label="切换查看对象">${labels.map((l,i)=>`<button data-choice="${i}" aria-pressed="${i===index}">${esc(l)}</button>`).join('')}</div>`;}
function detailFor(f){const o=f.output,t=f.item.task;let html='';
 if(f.item.status==='failed')return `<h3>本次失败，未改变清单</h3><p>${esc(f.item.error||'本次没有形成有效行动。')}</p><p class="nature-note">原始返回保留。重试须手动点击，不会自动跳过这一步。</p>`;
 if(t==='opinion'){const claims=(o.selected_enterprise_claims||[]).filter(c=>!c.quote.includes('请求删除')&&!c.quote.includes('请求新增')).slice(0,2);html=`<h3>${esc(titleFor(f))}</h3><span class="quote-caption">角色陈述摘录</span>${(claims.length?claims:(o.selected_enterprise_claims||[]).slice(0,2)).map(c=>`<p>${esc(c.quote)}</p>`).join('')}<p class="nature-note">企业教学设定中的主张，未独立证实。${o.uncertainties?.length?`本步保留${o.uncertainties.length}项资料缺口，可在完整行动中查看。`:''}</p>`;}
 else if(t==='questions'){const actors=[...new Set(o.questions.map(q=>q.target_actor))],index=Math.min(choice,actors.length-1),id=actors[index];html=`${tabs(actors.map(a=>names[a]),index)}<h3>向${esc(names[id])}追问</h3>${o.questions.filter(q=>q.target_actor===id).map((q,i)=>`<div class="question"><strong>问题${i+1}</strong><p>${esc(q.text)}</p></div>`).join('')}<p class="nature-note">委员会要求补证，本步不改变产品清单。</p>`;}
 else if(t==='response'){const rows=o.answers,index=Math.min(choice,rows.length-1),r=rows[index],q=f.state.questions.find(q=>q.id===r.question_id);html=`${tabs(rows.map((r,i)=>'问题'+(i+1)),index)}<h3>回应委员会的问题</h3>${q?`<div class="question"><strong>委员会提问</strong><p>${esc(q.text)}</p></div>`:''}<div class="question"><strong>${esc(names[f.item.actor_id])}答复</strong><p>${esc(r.explanation)}</p></div><p class="nature-note">此回应没有新增核实材料；答复来自本步模型原文。</p>`;}
 else{const rows=t==='recommendation'?o.product_recommendations:o.product_decisions,index=Math.min(choice,rows.length-1),r=rows[index];html=`${tabs(rows.map(r=>shortProducts[r.hts]),index)}<h3>${esc(shortProducts[r.hts])}：${esc(outcomes[r.recommendation||r.outcome])}</h3><p>${esc(r.rationale)}</p><p class="nature-note">${t==='recommendation'?'委员会只提出建议，尚未改变清单。':'这是本场模拟处置，不表示真实关税已生效。'}</p>`;}
 return html;
}
function renderMessage(f,isCurrent){const i=f.item;return `<article class="message ${isCurrent?'current':'past'}" ${isCurrent?'id="current-message" aria-current="step"':''}>${avatar(i.actor_id)}<div><div class="message-meta"><button class="actor-link" data-actor="${i.actor_id}">${esc(f.case.actors.find(a=>a.id===i.actor_id).label)}</button><span>${esc(roles[i.actor_id])}</span><span class="step-chip">第${i.step}步${i.attempt>1?' · 第'+i.attempt+'次尝试':''}</span></div><div class="message-content">${isCurrent?`<div class="action-kind">${taskNames[i.task]}${i.status==='failed'?' · 失败记录':i.task==='opinion'?' · 企业教学设定':' · 模型原文'}<span class="current-label">当前步骤</span></div>${detailFor(f)}`:`<h3>${esc(titleFor(f))}</h3><button class="past-open" data-seek="${f.position}">回看这一步 ↗</button>`}</div>${isCurrent?`<div class="message-footer"><span>${i.status==='failed'?'失败尝试：':'原始生成：'}${esc(i.model)} · ${i.elapsed_seconds==null?'耗时未记录':i.elapsed_seconds.toFixed(2)+'秒'}</span><button data-record="${f.position}">完整行动与来源 ↗</button></div>`:''}</div></article>`;}
function renderRoles(){const actor=current.busy?current.current?.actor_id:current.item?.actor_id;$('#role-list').innerHTML=data.case.actors.map((a,i)=>`${i===0?'<p class="group-label">企业 · 提出诉求</p>':i===4?'<p class="group-label">政府 · 审查与处置</p>':''}<button class="role-button ${a.id===actor?'active':''}" data-actor="${a.id}" aria-label="查看${names[a.id]}角色资料">${avatar(a.id)}<span><strong>${names[a.id]}</strong><small>${roles[a.id]}</small></span>${a.id===actor?'<span class="role-marker" aria-hidden="true"></span>':''}</button>`).join('');}
function renderProducts(){const s=current.state;$('#state-position').textContent=position?'截至第'+current.item.step+'步的模拟状态':'开始前的拟议清单';$('#product-list').innerHTML=Object.entries(s.products).map(([hts,p])=>`<section class="product"><div class="product-head"><span class="product-icon" aria-hidden="true"><svg viewBox="0 0 24 24">${icons[hts]}</svg></span><div><h3>${products[hts]}</h3><span class="hts">${hts}</span></div></div><span class="state-pill ${p.status==='pending_supplement'?'pending':p.status==='retained_proposal'?'retained':''}">${stateNames[p.status]||esc(p.status)}</span><p class="status-detail"><span>委员会：${outcomes[p.committee_recommendation]||'尚未建议'}</span><span>USTR：${outcomes[p.ustr_decision]||'尚未处置'}</span></p></section>`).join('');$('#solar-note').innerHTML=s.out_of_scope_requests.length?'<strong>另案申请 · 太阳能产品</strong>超出本场三个税目，编码未核对，待另行审查。':'<strong>本场演示范围</strong>只审查上述三个税目。车床未选择企业代表，不表示历史上没有行业意见。';}
function liveState(){return current?.live_state||current?.state;}
function action(){
 if(!current||busy)return {kind:'wait',label:'正在读取…',disabled:true,hint:'正在连接本地服务'};
 if(current.busy)return {kind:'wait',label:'正在生成…',disabled:true,hint:'本次完成后停下，等待你继续'};
 if(mode==='ready')return {kind:'start',label:'开始新推演',hint:'本场未保存；点击开始，建立一场新推演'};
 if(mode==='live'&&!current.saved){
  if(position<current.frame_count)return {kind:'latest',label:'返回当前进度',hint:'你正在回看；返回当前进度后再生成'};
  const state=liveState();
  if(current.service_error)return {kind:'save',label:'保存并结束',hint:'本场出现错误，请保存当前记录'};
  if(state.runtime_status==='failed')return current.retry_allowed?{kind:'retry',label:'重试当前行动',hint:'本步失败，点击后再次调用模型；每步最多尝试两次'}:{kind:'save',label:'保存失败记录',hint:'已达到尝试次数限制，不跳过本步'};
  if(state.next_index>=data.steps.length)return {kind:'save',label:'保存本场记录',hint:'本轮已结束，保存后可以回放'};
  const n=data.steps[state.next_index];return {kind:'advance',label:`生成${names[n.actor_id]}的${taskNames[n.task]}`,hint:'下一次点击调用模型一次，完成后不会自动推进'};
 }
 if(position<current.frame_count){const n=current.events[position];return {kind:'forward',label:'下一步 →',hint:`接下来：${names[n.actor_id]} · ${taskNames[n.task]}${n.status==='failed'?'（失败尝试）':''}`};}
 return {kind:'wait',label:'回放已结束',disabled:true,hint:current.state.next_index>=11?'本轮结束；查看最终状态与处置理由':'这是一场局部记录，尚未完成全部行动'};
}
function controls(){
 const total=current?.frame_count||0,live=mode==='live'&&!current?.saved,generating=!!current?.busy,blocked=busy||generating,a=action();
 $('#previous').disabled=blocked||position===0;$('#next').disabled=!!a.disabled;$('#next').textContent=a.label;
 // The bar measures the whole workflow; saved attempts only bound navigation.
 $('#seek').disabled=blocked;$('#seek').max=data.steps.length;$('#seek').value=current?.state.next_index||0;
 $('#records-button').disabled=blocked||!current;
 $('#seek-label').textContent=current?.item?`第${current.item.step}步 / 共11步${current.item.status==='failed'?' · 失败未接收':''}`:'开始前 / 共11步';
 $('#playback-count').textContent=mode==='ready'?'尚未开始':live?`已完成${liveState()?.next_index||0}项 / 共11项`:`${total}项记录`;
 $('#playback-mode').textContent=mode==='ready'?'推演起点':live?'现场推演':'逐步回放';
 $('#next-description').textContent=a.hint;
 $('#pause').hidden=!live||liveState()?.next_index>=11;$('#save').hidden=!live;
 $('#pause').textContent=generating?(pauseRequested?'已设置暂停':'本次完成后暂停'):'暂停在此处';$('#pause').disabled=busy||pauseRequested;
 $('#save').disabled=blocked;
 $('#reset').disabled=blocked;$('#reset-mobile').disabled=blocked;
 $('#start-live').disabled=blocked||!data;$('#start-live').textContent=live?'继续当前推演':'开始新推演';
 $('#open-runs').disabled=blocked||!data;
 $('#mode-label').textContent=mode==='ready'?'推演起点':mode==='live'?(current?.saved?'本场已保存':'现场生成'):'回放模式';$('#mode-label').classList.toggle('live',live);
 $('#session-status').textContent=generating?`正在生成：${names[current.current.actor_id]} · ${taskNames[current.current.task]}`:live?(current.service_error?'本场已停止':liveState().runtime_status==='failed'?'本次失败，等待操作':liveState().next_index>=11?'本轮已结束，等待保存':pauseRequested?'已暂停，可继续或保存':current.item?.status==='accepted'?`${names[current.item.actor_id]}已完成，等待下一步`:'推演已建立，等待生成第一项'):mode==='ready'?'已回到起点，本场未保存':mode==='live'?'本场记录已保存，可以回放':'正在回放已有记录';
 $('#session-help').textContent=generating?(pauseRequested?'本次请求完成后暂停；不会生成下一项':'请等待本次行动完成，可设置完成后暂停'):live?'每次生成一项；离开或关闭服务前请保存':mode==='ready'?'可以开始新推演，或打开已有记录':'读取保存记录，不调用模型';
 $('.playback').classList.toggle('live-controls',live);
 document.querySelectorAll('[data-seek]').forEach(b=>b.disabled=blocked||(b.dataset.available==='false'));
}
function pendingMessage(){const a=current.current;return `<article class="message current" id="generating-message">${avatar(a.actor_id)}<div><div class="message-meta"><strong>${esc(names[a.actor_id])}</strong><span>第${a.step}步</span></div><div class="message-content generating"><div class="action-kind">现场模型调用 · 第${a.attempt}次尝试</div><h3><span class="waiting-dot" aria-hidden="true"></span>正在生成${taskNames[a.task]}</h3><p>本次完成后，角色发言会显示在这里。</p><p class="nature-note">${pauseRequested?'已设置本次完成后暂停。':'不会自动进入下一位角色。'}等待期间，产品状态保持上一步结果。</p></div></div></article>`;}
function render(){
 if(!current)return;
 const displayedStep=current.busy?current.current.step:current.item?.step||0,idx=phaseIndex(displayedStep);
 $('#phase-nav').innerHTML=phases.map((p,i)=>{const available=current.events.findIndex(e=>e.step===p.start);return `<button class="phase-button ${i===idx?'current':i<idx?'done':''}" data-seek="${available+1}" data-available="${available>=0}" ${busy||current.busy||available<0?'disabled':''} ${i===idx?'aria-current="step"':''}><span class="phase-number">${i+1}</span>${p.label}</button>`;}).join('');
 renderRoles();renderProducts();
 const intro=`<div class="context"><strong>初始提案 · 官方事实截至2018年4月6日</strong>本场选取三个中国原产商品税目，拟议额外加征25%关税。企业诉求参考后续证词，作为教学设定。<button id="intro-source">查看案例背景与资料 ↗</button></div>`;
 $('#feed').innerHTML=intro+Array.from({length:position},(_,n)=>renderMessage(frames.get(n+1),n+1===position&&!current.busy)).join('')+(current.busy?pendingMessage():position===0?`<p class="loading">企业尚未发言。${mode==='live'&&!current.saved?'点击下方“生成TCL的企业陈述”，开始第一项行动。':run?'点击“下一步”，查看已有记录。':'点击上方“开始新推演”，建立第一场推演。'}</p>`:'');
 $('#feed').setAttribute('aria-busy',String(busy||current.busy));controls();
}
function scrollCurrent(){const target=$('#generating-message')||$('#current-message');if(target)target.scrollIntoView({block:'start',behavior:'instant'});}
async function load(p=null){
 const serial=++loadSerial,v=await outputFor(await api(`/api/${mode}/${run}${p===null?'':'?position='+p}`));
 if(serial!==loadSerial)return;
 frames.set(v.position,v);for(let i=0;i<v.position;i++)await frame(i);
 if(serial!==loadSerial)return;
 if(position!==v.position)choice=0;position=v.position;current=v;
}
async function seek(p){
 if(busy||current?.busy||!current||p<0||p>current.frame_count)return;
 if(!run){controls();return;}
 busy=true;choice=0;$('#error').hidden=true;controls();
 try{await load(p);}catch(e){fail(e);}finally{busy=false;render();scrollCurrent();schedule();}
}
async function seekStep(step){
 const events=current?.events||[];
 const lastCompleted=events.reduce((last,e)=>e.status==='accepted'?Math.max(last,e.step):last,0);
 const target=Math.max(0,Math.min(step,lastCompleted));
 const index=events.findIndex(e=>e.step===target&&e.status==='accepted');
 await seek(index+1);
 controls();
}
function schedule(){clearTimeout(pollTimer);if(mode==='live'&&current?.busy)pollTimer=setTimeout(poll,900);}
async function poll(){
 if(busy){schedule();return;}
 try{const wasBusy=current.busy;await load();render();if(wasBusy&&!current.busy){pauseRequested=false;render();scrollCurrent();}}
 catch(e){fail(e);}finally{schedule();}
}
async function openRun(nextMode,id,p=0){
 if(busy||current?.busy)return;
 if(mode==='live'&&current&&!current.saved&&(nextMode!=='live'||id!==run))throw Error('请先保存并结束当前现场推演，再切换记录。');
 busy=true;controls();clearTimeout(pollTimer);frames.clear();mode=nextMode;run=id;position=0;choice=0;pauseRequested=false;$('#error').hidden=true;
 try{await load(p);$('#drawer').close();}finally{busy=false;render();scrollCurrent();schedule();}
}
async function showRuns(){
 if(busy||current?.busy)return;
 if(mode==='live'&&!current.saved)throw Error('请先点击“保存并结束”，再打开已有记录。');
 savedRuns=(await api('/api/saved-runs')).runs;
 drawer('已有记录回放',`<p class="file-warning">选择已保存的推演。回放不调用大模型；局部记录也可以查看。</p>${savedRuns.map(r=>`<div class="run-row"><div><strong>${r.accepted_actions===11?'完整案例':'局部记录'} · ${r.accepted_actions??0}项行动</strong><small>${esc(recordDate(r.run_id))}</small>${r.verified?'':'<small>校验未通过，不能回放</small>'}</div><button data-run="${esc(r.run_id)}" class="previous" ${r.verified?'':'disabled'}>打开回放</button></div>`).join('')||'<p>暂时没有保存记录。请先开始一场推演，结束后保存。</p>'}`,'保存记录 / 选择场次');
}
function recordDate(id){const m=id.match(/workflow_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})/);return m?`${m[1]}年${m[2]}月${m[3]}日 ${m[4]}:${m[5]}:${m[6]}`:'日期未记录';}
async function startLive(){
 if(busy||current?.busy)return;
 if(mode==='live'&&!current.saved){await seek(current.frame_count);return;}
 busy=true;controls();$('#error').hidden=true;
 try{
  const active=(await api('/api/live')).runs.filter(r=>!r.saved).pop();
  const id=active?.run_id||(await api('/api/live',{method:'POST'})).run_id;
  clearTimeout(pollTimer);frames.clear();mode='live';run=id;choice=0;pauseRequested=false;await load();
 }catch(e){fail(e);}finally{busy=false;render();scrollCurrent();schedule();}
}
async function reset(){
 if(busy||current?.busy||!current)return;
 if(mode!=='live'||current.saved){await seek(0);$('#feed').scrollTop=0;return;}
 busy=true;controls();$('#error').hidden=true;clearTimeout(pollTimer);
 try{
  await api(`/api/live/${run}/discard`,{method:'POST'});
  ++loadSerial;mode='ready';run=null;position=0;choice=0;pauseRequested=false;frames.clear();
  current={mode,case:data.case,state:data.initial_state,events:[],frame_count:0,position:0,item:null,saved:true};
  frames.set(0,current);$('#drawer').close();$('#feed').scrollTop=0;
 }catch(e){fail(e);}finally{busy=false;render();$('#feed').scrollTop=0;schedule();}
}
async function operate(kind){
 if(busy||mode!=='live'||current.saved||(current.busy&&kind!=='pause'))return;
 busy=true;controls();$('#error').hidden=true;
 try{
  await api(`/api/live/${run}/${kind==='retry'?'advance':kind}`,{method:'POST',body:['advance','retry'].includes(kind)?JSON.stringify({retry:kind==='retry'}):undefined});
  if(kind==='pause')pauseRequested=true;else if(['advance','retry'].includes(kind))pauseRequested=false;
  await load();if(kind==='save')savedRuns=(await api('/api/saved-runs')).runs;
 }catch(e){fail(e);try{await load();}catch{ /* Preserve current display; never repeat a model request automatically. */ }}finally{busy=false;render();scrollCurrent();schedule();}
}
async function next(){const a=action();if(a.disabled)return;if(['advance','retry','save'].includes(a.kind))await operate(a.kind);else if(a.kind==='start')await startLive();else if(a.kind==='latest')await seek(current.frame_count);else if(a.kind==='forward')await seek(position+1);}
async function records(p){drawerEvent=p;const f=frames.get(p)||await frame(p),i=f.item;if(!i){drawer('初始提案依据',f.case.facts.map(material).join(''),'案例 / 官方事实');return;}const files=[['完整行动','可读行动.md'],['实际模型输入','完整输入.md'],['模型原始返回','模型原始返回.md'],['调用记录','record.json'],['前序来源','input_provenance.json']];drawer(`第${i.step}步 · ${names[i.actor_id]}`,`<p>${taskNames[i.task]} · ${esc(i.model)} · 原始生成${i.elapsed_seconds?.toFixed(2)??'未记录'}秒</p><p class="file-warning">以下为这次真实调用保留的记录。页面展示摘录；完整输入和原始返回保持原样。</p><div class="file-buttons">${files.filter(([,file])=>i.files.includes(file)).map(([label,file])=>`<button data-file="${file}">${label}</button>`).join('')}</div><h3>本步引用资料</h3>${data.materials.filter(m=>i.evidence_ids.includes(m.id)).map(material).join('')||'<p>本步没有引用基础资料，其他行动引用可在前序来源中查看。</p>'}`,'本步 / 原始记录');}
async function file(name){const f=frames.get(drawerEvent),v=await api(`/api/files/${mode}/${run}/${f.item.folder}/${encodeURIComponent(name)}`);drawer(name,`<pre>${esc(v.text)}</pre>`,`第${f.item.step}步 / ${names[f.item.actor_id]}`);}
function sources(){drawer('案例资料与来源',`<p class="file-warning">官方事实截至2018年4月6日。企业诉求参考后续证词并标为教学设定；最终历史结果未用于本场角色输入。</p>${data.materials.map(material).join('')}`,'301关税 / 证据与教学设定');}
document.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b||b.disabled)return;try{if(b.dataset.actor)await actorCard(b.dataset.actor);else if(b.dataset.seek!==undefined)await seek(Number(b.dataset.seek));else if(b.dataset.choice!==undefined){choice=Number(b.dataset.choice);const content=$('#current-message .message-content');content.innerHTML=`<div class="action-kind">${taskNames[current.item.task]} · 模型原文<span class="current-label">当前步骤</span></div>${detailFor(current)}`;}else if(b.dataset.record)await records(Number(b.dataset.record));else if(b.dataset.file)await file(b.dataset.file);else if(b.dataset.run)await openRun('replay',b.dataset.run);else if(b.id==='previous')await seek(position-1);else if(b.id==='next')await next();else if(b.id==='start-live')await startLive();else if(['reset','reset-mobile'].includes(b.id))await reset();else if(b.id==='open-runs')await showRuns();else if(b.id==='pause')await operate('pause');else if(b.id==='save')await operate('save');else if(b.id==='records-button')await records(position);else if(['case-sources','intro-source'].includes(b.id))sources();else if(b.id==='drawer-close')$('#drawer').close();}catch(e){fail(e);}});
$('#seek').addEventListener('change',e=>seekStep(Number(e.target.value)));
async function boot(){
 const r=await Promise.all([api('/api/case'),api('/api/saved-runs'),api('/api/live')]);data=r[0];savedRuns=r[1].runs;
 const active=r[2].runs.filter(r=>!r.saved).pop(),found=savedRuns.find(r=>r.verified&&r.accepted_actions===11)||savedRuns.find(r=>r.verified);
 if(active){mode='live';run=active.run_id;await load();}
 else if(found){mode='replay';run=found.run_id;await load(0);}
 else{mode='replay';position=0;current={mode,case:data.case,state:data.initial_state,events:[],frame_count:0,position:0,item:null,saved:true};frames.set(0,current);}
 busy=false;render();schedule();
}
boot().catch(e=>{busy=false;fail(e);$('#feed').innerHTML='<p class="loading">无法读取演示服务。请启动本地服务后刷新。</p>';$('#feed').setAttribute('aria-busy','false');});

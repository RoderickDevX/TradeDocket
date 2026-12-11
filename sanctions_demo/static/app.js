'use strict';
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const shortNames={tcl:'TCL',best_buy:'Best Buy',mindray:'Mindray',solarworld:'SolarWorld',committee:'301委员会',ustr:'USTR'};
const roleNames={tcl:'企业 · 电视生产',best_buy:'企业 · 电视零售',mindray:'企业 · 医疗设备',solarworld:'企业 · 太阳能制造',committee:'政府审查 · 提问与建议',ustr:'政府处置 · 模拟决定'};
const shortProducts={'8528.72.64':'电视','9018.12.00':'超声设备','8458.11.00':'数控车床'};
const tasks={opinion:'提交意见',questions:'提出问题',response:'回应问题',recommendation:'形成建议',decision:'模拟处置'};
const outcomes={retain:'模拟保留',delete:'模拟删除',needs_more_info:'待补充材料'};
const states={proposed:'仍在拟议清单',retained_proposal:'模拟保留提案',removed_from_proposal:'模拟移出提案',pending_supplement:'等待补充材料'};
let data,current=null,records=[],page='home',library='actors',pending=false,reading=false,timer,noticeTimer,requestSerial=0,selection=0,pauseRequested=false;
$('#start-live').disabled=true;

async function api(path,options={}){
 const r=await fetch(path,{...options,headers:{'Content-Type':'application/json','X-Demo-Action':'local',...(options.headers||{})}});
 let value;try{value=await r.json();}catch{throw Error('页面无法连接本地服务。请启动演示服务后刷新。');}
 if(!r.ok)throw Error(typeof value.detail==='string'?value.detail:'操作没有完成，请重试或检查保存记录。');return value;
}
function notify(text,error=false){clearTimeout(noticeTimer);$('#notice-text').textContent=text;$('#notice').classList.toggle('error',error);$('#notice').hidden=false;if(!error)noticeTimer=setTimeout(()=>$('#notice').hidden=true,6500);}
function showPage(name){page=name;['home','stage','library'].forEach(n=>$('#'+n+'-page').hidden=n!==name);document.querySelectorAll('[data-page]').forEach(b=>name===b.dataset.page?b.setAttribute('aria-current','page'):b.removeAttribute('aria-current'));if(name==='library')showLibrary(library);window.scrollTo(0,0);}
function showLibrary(name){library=name;document.querySelectorAll('[data-library][role=tab]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.library===name)));['actors','facts','runs'].forEach(n=>$('#'+n+'-panel').hidden=n!==name);if(name==='runs')refreshRecords().catch(e=>notify(e.message,true));}
function modal(title,html){$('#detail-title').textContent=title;$('#detail-body').innerHTML=html;if(!$('#detail').open)$('#detail').showModal();$('#detail-body').scrollTop=0;}
function materials(){return current?.case?current.case.facts.concat(current.case.settings).map(m=>({...m,source:data.materials.find(x=>x.id===m.id)?.source})):data.materials;}
function materialHtml(m){const source=m.source;return `<div class="material ${m.category==='teaching_setting'?'setting':''}"><span class="nature">${m.category==='teaching_setting'?'企业教学设定 · 未独立证实':'官方事实'}</span><h3>${esc(m.id)} · ${esc(m.label)}</h3><p>${esc(m.text)}</p>${source?`<div class="material-source">${esc(source.label)} · ${esc(source.location)}<br><a href="${esc(source.url)}" target="_blank" rel="noopener">公开原文</a> · <a href="/api/sources/${encodeURIComponent(source.id)}" target="_blank" rel="noopener">本地原始资料</a></div>`:''}</div>`;}
function markdown(text){
 const lines=text.split('\n');let result='',list=null,inCode=false,code=[];
 function close(){if(list){result+=`</${list}>`;list=null;}}
 const inline=s=>esc(s).replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>').replace(/`([^`]+)`/g,'<code>$1</code>');
 for(const line of lines){if(line.startsWith('```')){close();if(inCode){result+='<pre>'+esc(code.join('\n'))+'</pre>';code=[];}inCode=!inCode;continue;}if(inCode){code.push(line);continue;}if(!line.trim()){close();continue;}let m=line.match(/^(#{1,4})\s+(.*)$/);if(m){close();const n=Math.min(m[1].length,3);result+=`<h${n}>${inline(m[2])}</h${n}>`;continue;}m=line.match(/^[-*]\s+(.*)$/);if(m){if(list!=='ul'){close();list='ul';result+='<ul>';}result+='<li>'+inline(m[1])+'</li>';continue;}m=line.match(/^\d+\.\s+(.*)$/);if(m){if(list!=='ol'){close();list='ol';result+='<ol>';}result+='<li>'+inline(m[1])+'</li>';continue;}close();result+=line.startsWith('>')?'<blockquote>'+inline(line.replace(/^>\s?/,''))+'</blockquote>':'<p>'+inline(line)+'</p>';}
 close();if(inCode)result+='<pre>'+esc(code.join('\n'))+'</pre>';return result;
}
async function actorCard(id){const packet=await api('/api/actors/'+id),a=packet.actor;modal(a.label+' · 角色资料',`<p class="small muted">身份、权限与初始可见资料；实际运行输入可在相应行动中查看。</p><dl><dt>在本场做什么</dt><dd>${esc(a.function)}</dd><dt>主要关注</dt><dd>${a.concerns.map(esc).join('、')}</dd><dt>允许行动</dt><dd>${a.allowed_actions.map(esc).join('、')}</dd><dt>能否改变清单</dt><dd>${a.policy_update_authority?'经程序审查后可更新本场模拟状态':'不能直接改变清单'}</dd><dt>产品范围</dt><dd>${a.product_scope.length?a.product_scope.map(c=>esc(shortProducts[c])+' · '+esc(c)).join('、'):esc(a.out_of_scope_request)}</dd></dl><details class="detail-section"><summary>展开初始可见资料（${packet.materials.length}条）</summary>${packet.materials.map(m=>materialHtml(data.materials.find(x=>x.id===m.id)||m)).join('')}</details><details class="detail-section"><summary>展开教学范围与制度边界</summary><ul>${data.case.demo_rules.slice(0,-1).map(r=>`<li>${esc(r)}</li>`).join('')}</ul></details>`);}
function setupLibrary(){
 $('#home-products').innerHTML=data.case.products.map(p=>`<span>${esc(p.label)}</span>`).join('');
 $('#actors-panel').innerHTML=data.case.actors.map(a=>`<div class="library-row"><div><h2>${esc(a.label)}</h2><p>${esc(roleNames[a.id])} · ${a.policy_update_authority?'可以更新模拟清单':'不能直接改变清单'}</p></div><button data-actor="${a.id}" class="text-button">查看资料 ↗</button></div>`).join('');
 $('#facts-panel').innerHTML=`<p class="small muted">共同官方事实截至2018年4月6日；下方企业资料参考后续听证证词，按教学设定处理。后续历史结果不提供给运行中的角色。</p>${data.materials.map(materialHtml).join('')}`;
}
function recordDate(id){const m=id.match(/workflow_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})/);return m?`${m[1]}年${m[2]}月${m[3]}日 ${m[4]}:${m[5]}`:id;}
async function refreshRecords(){
 records=(await api('/api/saved-runs')).runs;
 const complete=records.find(r=>r.verified&&r.accepted_actions===11);
 $('#replay-complete').disabled=!complete||pending;$('#empty-replay').disabled=!complete;
 $('#home-help').textContent=complete?'建议先回放完整的11步案例；回放不调用模型。':'尚无完整案例，可以开始现场推演，或查看已有局部记录。';
 const row=r=>`<div class="library-row"><div><p class="record-kind">${r.verified?(r.accepted_actions===11?'完整推演':'局部运行记录'):'校验未通过'}</p><h2>${r.verified?'301关税 · '+r.accepted_actions+'项行动':'记录不可读取'}</h2><p>${esc(recordDate(r.run_id))} · ${r.verified?'回放不调用模型':esc(r.error)}</p></div><button data-replay="${esc(r.run_id)}" class="text-button" ${r.verified?'':'disabled'}>打开回放 →</button></div>`;
 const full=records.filter(r=>r.verified&&r.accepted_actions===11),others=records.filter(r=>!r.verified||r.accepted_actions!==11);
 $('#runs-panel').innerHTML=records.length?full.map(row).join('')+(others.length?`<details class="detail-section"><summary>局部记录与其他场次（${others.length}）</summary>${others.map(row).join('')}</details>`:''):'<p class="muted">还没有保存记录。现场推演结束或暂停后可以保存。</p>';
}
function targetTabs(values,active){return `<div class="target-tabs" aria-label="切换查看对象">${values.map((v,i)=>`<button data-select="${i}" aria-pressed="${i===active}">${esc(v)}</button>`).join('')}</div>`;}
function paragraphs(values){return values.map(v=>`<p class="excerpt">${esc(v)}</p>`).join('');}
function focusAction(){
 const d=current,item=d.item,o=d.output,c=d.case,s=d.state;
 if(d.busy&&d.position===d.frame_count)return '<div class="focus-content"><p class="content-label">模型正在生成当前角色的行动</p><h2>请等待本次行动完成</h2><p>完成后在这里显示发言与依据。页面不会自动推进下一项。</p></div>';
 if(!item)return `<div class="focus-content"><p class="content-label">官方事实 · 初始提案</p><h2>三个税目，拟议额外加征25%</h2><p>${esc(c.facts.find(f=>f.id==='F01').text)}</p><p class="quote-note">企业尚未发言。接下来先看TCL提出什么诉求。</p></div>`;
 if(item.status==='failed')return `<div class="focus-content"><p class="content-label">本次失败 · 未接收</p><h2>停在${esc(shortNames[item.actor_id])}这一步</h2><p>${esc(item.error||'本次没有生成有效行动。')}</p><p class="gap-note">原始返回仍保留；这项尝试没有改变清单。</p></div>`;
 if(!o)return '<div class="focus-content"><h2>无法读取行动字段</h2><p>请打开完整内容查看已保存的原始行动。</p></div>';
 let body='';
 if(item.task==='opinion'){
  const requests=(o.product_requests||[]).map(r=>`${{delete:'请求删除',retain:'请求保留',add:'请求新增'}[r.request]||r.request}${shortProducts[r.hts]||r.hts}税目`);
  (o.out_of_scope_requests||[]).forEach(r=>requests.push('请求新增'+r.product_label+'（待另行审查）'));
  const claims=(o.selected_enterprise_claims||[]).filter(x=>!x.quote.includes('请求删除')&&!x.quote.includes('请求新增')).slice(0,2);
  body=`<p class="content-label">本次诉求 · 模拟</p><h2>${requests.map(esc).join('；')||'提出企业意见'}</h2><h3>角色陈述摘录</h3>${paragraphs(claims.length?claims.map(x=>x.quote):(o.selected_enterprise_claims||[]).slice(0,2).map(x=>x.quote))}<p class="quote-note">上述内容属于企业教学设定中的主张，未独立证实。</p>${o.uncertainties?.length?`<p class="gap-note">资料缺口：${esc(o.uncertainties[0])}<br><button class="text-button" data-gaps>查看全部${o.uncertainties.length}项缺口 ↗</button></p>`:''}`;
 }else if(item.task==='questions'){
  const actors=[...new Set(o.questions.map(q=>q.target_actor))],actor=actors[selection]||actors[0],questions=o.questions.filter(q=>q.target_actor===actor);
  body=`<p class="content-label">委员会提问 · 模型原文</p>${targetTabs(actors.map(a=>shortNames[a]),actors.indexOf(actor))}<h2>向${esc(shortNames[actor])}追问</h2>${questions.map((q,i)=>`<div class="product-answer"><h3>问题${i+1}</h3><p>${esc(q.text)}</p></div>`).join('')}<p class="quote-note">共向四家企业提出${o.questions.length}个问题。请切换企业查看。</p>`;
 }else if(item.task==='response'){
  const answers=o.answers||[],i=Math.min(selection,answers.length-1),a=answers[i],q=s.questions.find(q=>q.id===a.question_id);
  body=`<p class="content-label">企业回应 · 模型原文</p>${targetTabs(answers.map((a,i)=>'回应问题'+(i+1)),i)}${q?`<h3>委员会的问题</h3><p class="small">${esc(q.text)}</p>`:''}<div class="product-answer"><h3>${esc(shortNames[item.actor_id])}的回应</h3><p>${esc(a.explanation)}</p></div><p class="gap-note">此回应没有新增核实材料。<button class="text-button" data-gaps>查看资料缺口 ↗</button></p>`;
 }else{
  const rows=item.task==='recommendation'?o.product_recommendations:o.product_decisions,i=Math.min(selection,rows.length-1),r=rows[i];
  body=`<p class="content-label">${item.task==='recommendation'?'委员会建议':'USTR模拟处置'} · 模型原文</p>${targetTabs(rows.map(r=>shortProducts[r.hts]),i)}<h2>${esc(shortProducts[r.hts])}：${esc(outcomes[r.recommendation||r.outcome])}</h2><p>${esc(r.rationale)}</p><p class="gap-note">${item.task==='recommendation'?'委员会只提出建议，尚未改变清单。':'这是本场模拟处置，不表示真实征税。'}<br><button class="text-button" data-gaps>查看仍缺少的材料 ↗</button></p>`;
 }
 return `<div class="focus-content">${body}</div>`;
}
function primaryAction(){
 const d=current,live=d.live_state||d.state;
 if(d.busy)return {kind:'wait',label:'正在生成…',hint:'本次完成后停下，等待你继续',disabled:true};
 if(d.mode==='live'&&!d.saved&&d.position<d.frame_count)return {kind:'latest',label:'返回当前进度 →',hint:'你正在回看前面的行动'};
 if(d.mode==='live'&&!d.saved){
  if(d.service_error)return {kind:'wait',label:'本场已停止',hint:d.service_error,disabled:true};
  if(live.runtime_status==='failed')return d.retry_allowed?{kind:'retry',label:'重试当前行动 →',hint:'重新调用当前角色；最多两次尝试'}:{kind:'save',label:'保存失败记录 →',hint:'已达到重试限制，不跳过本步'};
  if(live.next_index>=11)return {kind:'save',label:'保存本场记录 →',hint:live.runtime_status==='awaiting_evidence'?'本轮结束，仍有产品等待补证':'本轮已完成'};
  const next=data.steps[live.next_index],action={opinion:'企业意见',questions:'审查问题',response:'回应',recommendation:'审查建议',decision:'模拟处置'}[next.task];return {kind:'advance',label:`生成${shortNames[next.actor_id]}的${action} →`,hint:'下一步会调用模型一次'};
 }
 if(d.position<d.frame_count){const e=d.events[d.position];return {kind:'forward',label:`下一步：${shortNames[e.actor_id]}${tasks[e.task]} →`,hint:'读取保存记录，不调用模型'};}
 return {kind:'home',label:'返回开始页 →',hint:live.runtime_status==='awaiting_evidence'?'本轮结束，仍有产品等待补证':d.state.next_index<11?'这是一场局部记录，尚未完成全部行动':'这场回放已结束'};
}
function renderStage(){
 $('#stage-empty').hidden=!!current;$('#stage-content').hidden=!current;if(!current)return;
 const d=current,item=d.item,s=d.state,live=d.live_state||s,actor=d.busy?d.current.actor_id:item?.actor_id;
 $('#mode').textContent=d.mode==='replay'?'已有记录回放':'现场生成';$('#mode').classList.toggle('live',d.mode==='live');
 $('#step-count').textContent=d.busy?`第${d.current.step}步 / 11`:`${item?'第'+item.step+'步':'起点'} / 11${item?.status==='failed'?' · 未接收':''}`;
 const task=d.busy?d.current.task:item?.task,phase={opinion:0,questions:1,response:1,recommendation:2,decision:3}[task]??0;
 $('#phase-track').innerHTML=['企业意见','听证问答','委员会建议','USTR处置'].map((p,i)=>`<li class="${i===phase?'current':i<phase?'done':''}" ${i===phase?'aria-current="step"':''}>${i+1} · ${p}</li>`).join('');
 $('#speaker-role').textContent=actor?roleNames[actor]:'开始之前 · 拟议清单';$('#speaker-name').textContent=actor?(d.case.actors.find(a=>a.id===actor)?.label||actor):'先了解这份提案';$('#speaker-card').hidden=!actor;$('#speaker-card').dataset.actor=actor||'';
 $('#action-title').textContent=task?({opinion:'向委员会提出诉求与理由',questions:'读取四家企业意见，提出针对性问题',response:'回应委员会要求补充的事项',recommendation:'审阅企业回应，逐产品形成建议',decision:'收到委员会建议，逐产品作出模拟处置'}[task]):'企业意见、委员会建议与USTR处置将逐步展开';
 $('#action-content').innerHTML=focusAction();
 const error=d.service_error||(item?.status==='failed'?item.error:null);$('#generation-status').hidden=!d.busy&&!error;$('#generation-status').textContent=d.busy?`正在等待${shortNames[actor]}${tasks[task]}${pauseRequested?' · 已设置本次完成后暂停':''}`:error||'';$('#generation-status').classList.toggle('error',!!error);
 $('#product-states').innerHTML=Object.entries(s.products).map(([code,p])=>`<div class="state-row"><h3>${esc(shortProducts[code])}</h3><p class="state-pill">${esc(states[p.status])}</p><p>${p.ustr_decision?'USTR处置':p.committee_recommendation?'委员会已提出建议':'USTR尚未处置'}</p></div>`).join('');
 $('#state-note').textContent=s.out_of_scope_requests.length?'太阳能新增申请单独待审，未加入三个税目。':'拟议额外25%关税；未宣布真实征收。';
 $('#previous').disabled=d.position===0||reading||pending||d.busy;$('#pause').hidden=d.mode!=='live'||d.saved||live.next_index>=11;$('#pause').textContent=d.busy?'本次完成后暂停':'暂停在此处';$('#pause').disabled=pending||pauseRequested;$('#save').hidden=d.mode!=='live'||d.saved||live.next_index>=11;$('#save').disabled=d.busy||pending;
 const next=primaryAction();$('#next').textContent=next.label;$('#next-hint').textContent=reading?'正在读取本步…':next.hint;$('#next').disabled=!!next.disabled||pending||reading;
 $('#open-evidence').disabled=d.busy||reading;$('#run-note').textContent=d.mode==='replay'?'每一步呈现当时的资料与状态，回放不会重新生成发言。':'每次生成一项行动，完成后等待操作。关闭服务前请保存本场。';
 $('#open-directory').disabled=d.busy||reading;
}
async function loadRun(mode,id,position=null){
 const serial=++requestSerial,previous=current;reading=true;if(current)renderStage();
 try{const value=await api(`/api/${mode==='replay'?'replay':'live'}/${encodeURIComponent(id)}${position===null?'':'?position='+position}`);
  if(value.item?.status==='accepted'){const r=await api(`/api/files/${mode}/${id}/${value.item.folder}/output.json`);value.output=JSON.parse(r.text);}
  if(serial!==requestSerial)return;
  if(previous?.run_id!==id||previous?.position!==value.position)selection=0;
  current=value;reading=false;renderStage();schedule();
 }catch(e){if(serial===requestSerial){reading=false;if(current)renderStage();}throw e;}
}
function schedule(){clearTimeout(timer);if(current?.mode==='live'&&current.busy)timer=setTimeout(async()=>{try{await loadRun('live',current.run_id);}catch(e){notify(e.message,true);}},800);}
async function replay(id){if(current?.mode==='live'&&!current.saved){showPage('stage');notify('请先保存并结束当前现场推演，再打开回放。');return;}await loadRun('replay',id,0);showPage('stage');}
async function completeReplay(){if(reading||pending)return;const r=records.find(r=>r.verified&&r.accepted_actions===11);if(r)await replay(r.run_id);else{library='runs';showPage('library');}}
async function startLive(){
 if(pending)return;if(current?.mode==='live'&&!current.saved){showPage('stage');return;}
 pending=true;$('#start-live').disabled=true;try{const r=await api('/api/live',{method:'POST'});pauseRequested=false;await loadRun('live',r.run_id);showPage('stage');}finally{pending=false;$('#start-live').disabled=false;renderStage();}
}
async function operate(action){if(pending||!current)return;pending=true;renderStage();try{await api(`/api/live/${current.run_id}/${action==='retry'?'advance':action}`,{method:'POST',body:['advance','retry'].includes(action)?JSON.stringify({retry:action==='retry'}):undefined});if(action==='pause')pauseRequested=true;if(['advance','retry'].includes(action))pauseRequested=false;await loadRun('live',current.run_id);if(action==='save'){notify('本场已保存。在“资料与记录”中可以回放。');await refreshRecords();}if(action==='pause')notify(current.busy?'本次请求完成后停下，不继续下一项。':'已停在当前步骤。');}finally{pending=false;renderStage();}}
function directory(){const d=current;modal('这场演示的全部步骤',`<p class="small muted">本场已接收${d.events.filter(e=>e.status==='accepted').length}项行动；失败尝试单独保留，不算已完成。</p><button class="directory-button" data-position="0" aria-pressed="${d.position===0}">起点 · 初始提案</button>${d.events.map((e,i)=>`<button class="directory-button" data-position="${i+1}" aria-pressed="${d.position===i+1}">${e.step} · ${esc(shortNames[e.actor_id])}${esc(tasks[e.task])}${e.attempt>1?'（第'+e.attempt+'次尝试）':''}${e.status==='failed'?' · 失败未接收':''}</button>`).join('')}`);}
function showState(){const s=current.state;modal('产品状态 · 委员会建议与USTR处置',`<p class="small muted">只展示当前查看位置的状态。建议不直接改变清单；模拟处置不代表真实关税生效。</p><table class="decision-table"><thead><tr><th>产品</th><th>委员会建议</th><th>USTR处置</th><th>提案额外税率</th></tr></thead><tbody>${Object.entries(s.products).map(([code,p])=>`<tr><td>${esc(shortProducts[code])}<br><small>${esc(code)}</small></td><td>${outcomes[p.committee_recommendation]||'尚无'}</td><td>${outcomes[p.ustr_decision]||'尚未处置'}</td><td>${p.additional_rate_pct}%</td></tr>`).join('')}</tbody></table><p>${s.out_of_scope_requests.length?'SolarWorld太阳能申请超出三个税目，编码未核对，待另行审查。':'太阳能新增申请尚未在本场提交。'}</p><p class="small muted">本轮未选择车床企业代表，不代表历史上没有行业意见或成本。</p>`);}
function evidence(){const d=current,item=d.item;if(!item){modal('初始提案依据',d.case.facts.map(m=>materialHtml({...m,source:data.materials.find(x=>x.id===m.id)?.source})).join(''));return;}const known=materials().filter(m=>item.evidence_ids.includes(m.id));modal('本步依据与完整记录',`<p class="small muted">${esc(shortNames[item.actor_id])}${esc(tasks[item.task])} · 第${item.step}步 · ${esc(item.model)} · ${item.elapsed_seconds??'未记录'}秒</p><div class="detail-links"><button id="full-action">完整行动</button>${item.files.filter(f=>['完整输入.md','模型原始返回.md','record.json','input_provenance.json'].includes(f)).map(f=>`<button data-file="${esc(f)}">${esc({'完整输入.md':'实际输入','模型原始返回.md':'原始返回','record.json':'调用记录','input_provenance.json':'前序来源'}[f])}</button>`).join('')}</div><h3>本步引用的资料</h3>${known.length?known.map(materialHtml).join(''):'<p>本项没有基础资料引用，或未形成有效输出。</p>'}<p class="small muted">本场其他行动引用：${item.evidence_ids.filter(id=>!known.some(m=>m.id===id)).map(esc).join('、')||'无'}。模型行动并非新增核实事实。</p>`);}
function gaps(){const o=current.output,i=current.item;let list=[];if(i.task==='opinion')list=o.uncertainties||[];else if(i.task==='response')list=o.answers[Math.min(selection,o.answers.length-1)].missing_evidence||[];else if(['recommendation','decision'].includes(i.task)){const r=i.task==='recommendation'?o.product_recommendations:o.product_decisions;list=r[Math.min(selection,r.length-1)].remaining_gaps||[];}modal('仍缺少哪些材料？',`<p class="small muted">以下摘自本步模型原始输出，没有新增或补写证据。</p><ul>${list.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`);}
async function file(name){const d=current;const r=await api(`/api/files/${d.mode}/${d.run_id}/${d.item.folder}/${encodeURIComponent(name)}`);modal({'完整输入.md':'实际提供给模型的输入','模型原始返回.md':'模型原始返回','record.json':'本次调用记录','input_provenance.json':'前序行动来源'}[name]||name,`<pre>${esc(r.text)}</pre>`);}
async function next(){if(!current||pending||reading)return;const action=primaryAction().kind;if(['advance','retry','save'].includes(action))await operate(action);else if(action==='forward')await loadRun(current.mode,current.run_id,current.position+1);else if(action==='latest')await loadRun('live',current.run_id);else if(action==='home')showPage('home');}
document.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b||b.disabled)return;try{
 if(b.dataset.page)showPage(b.dataset.page);else if(b.dataset.library){library=b.dataset.library;showPage('library');}else if(b.dataset.actor)await actorCard(b.dataset.actor);else if(b.dataset.replay)await replay(b.dataset.replay);else if(b.dataset.position!==undefined){$('#detail').close();await loadRun(current.mode,current.run_id,Number(b.dataset.position));}else if(b.dataset.select!==undefined){selection=Number(b.dataset.select);$('#action-content').innerHTML=focusAction();}else if(b.dataset.file)await file(b.dataset.file);else if(b.hasAttribute('data-gaps'))gaps();else switch(b.id){case 'replay-complete':case 'empty-replay':await completeReplay();break;case 'start-live':await startLive();break;case 'next':await next();break;case 'previous':await loadRun(current.mode,current.run_id,current.position-1);break;case 'pause':await operate('pause');break;case 'save':await operate('save');break;case 'open-directory':directory();break;case 'open-state':showState();break;case 'open-evidence':evidence();break;case 'full-action':modal('本步完整行动','<div class="full-action">'+markdown(current.item.readable)+'</div>');break;case 'close-detail':$('#detail').close();break;case 'dismiss-notice':$('#notice').hidden=true;break;}
 }catch(error){notify(error.message,true);}});
$('.brand').addEventListener('click',e=>{e.preventDefault();showPage('home');});
async function boot(){data=await api('/api/case');setupLibrary();await refreshRecords();const r=await api('/api/live');const active=r.runs.filter(x=>!x.saved).pop();if(active){await loadRun('live',active.run_id);showPage('stage');}else renderStage();$('#start-live').disabled=false;}
boot().catch(e=>{notify(e.message,true);$('#start-live').disabled=true;});

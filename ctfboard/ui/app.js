'use strict';
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pad = v => String(v).padStart(2,'0');
const workerName = n => 'OMP-' + pad(n);
const elapsed = s => pad(Math.floor(s/60)) + ':' + pad(s%60);
const stamp = ts => new Date(ts*1000).toLocaleTimeString('zh-CN',{hour12:false});
const paths = {
  chevron:'M6 9l6 6 6-6',
  terminal:'M5 6l6 6-6 6M13 18h6', grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  board:'M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1M3 9h18M9 9v11',
  archive:'M3 4h18v5H3zM5 9v11h14V9m-9 4h4',logs:'M4 5h16M4 12h16M4 19h16M7 3v4M17 10v4M10 17v4',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  help:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0M9 9a3 3 0 1 1 5 2.3L12 13v1m0 3v.1',
  refresh:'M20 10a8 8 0 0 0-14-3L3 10m0-6v6h6M4 14a8 8 0 0 0 14 3l3-3m0 6v-6h-6',
  pause:'M6 5h3v14H6z M15 5h3v14h-3z',play:'M6 4l13 8-13 8z',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0m-2 5 6 6',
  chat:'M21 13a5 5 0 0 1-5 5h-6l-6 3 1-5a5 5 0 0 1-2-4V9a5 5 0 0 1 5-5h8a5 5 0 0 1 5 5zM8 9h8M8 13h5',
  expand:'M9 4H4v5m11-5h5v5M4 15v5h5m6 0h5v-5',send:'M21 3 3 10l8 3 3 8zM11 13 21 3',
  slash:'M14 3 10 21M5 6H3v12h2m14-12h2v12h-2',close:'M6 6l12 12M6 18 18 6',
  left:'M15 6l-6 6 6 6',right:'M9 6l6 6-6 6',download:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4'
};
function icon(name) {
  return '<svg aria-hidden="true" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="'+paths[name]+'"/></svg>';
}
document.querySelectorAll('[data-icon]').forEach(el => el.innerHTML=icon(el.dataset.icon));
function bot(n) {
  const heads = [
    'M7 1h2v3h3v1h2v2h1v4h-2v2h-2v2H9v-2H7v2H5v-2H3v-2H1V7h1V5h2V4h3z',
    'M2 2h2v2h2v1h4V4h2V2h2v4h1v6h-2v2h-2v-2H5v2H3v-2H1V6h1z',
    'M5 2h6v2h2v2h2v6h-2v2H3v-2H1V6h2V4h2z',
    'M2 3h2v2h8V3h2v3h1v6h-2v2h-2v-2H5v2H3v-2H1V6h1z',
    'M4 3h8v2h2v2h2v4h-2v2h-2v2h-2v-2H6v2H4v-2H2v-2H0V7h2V5h2z'
  ];
  const eyes = ['M4 7h2v3H4z M10 7h2v3h-2z','M4 7h3v2H4z M9 7h3v2H9z','M4 7h8v4H4z','M3 7h3v1h1v2H4V9H3z M13 7h-3v1H9v2h3V9h1z','M4 7h2v3H4z M10 7h2v3h-2z M7 10h2v1H7z'];
  return '<span class="avatar tone'+n+'"><svg aria-hidden="true" viewBox="0 0 16 16" shape-rendering="crispEdges"><path fill="currentColor" d="'+heads[n-1]+'"/><path fill="#14192a" d="'+eyes[n-1]+'"/>'+(n===3?'<path fill="currentColor" d="M5 8h2v2H5z M9 8h2v2H9z"/>':'')+'</svg></span>';
}

const token = new URLSearchParams(location.hash.slice(1)).get('key') || sessionStorage.getItem('key') || '';
if (location.hash) {
  sessionStorage.setItem('key',token);
  history.replaceState(null, '', '/');
}
let shuttingDown=false;
let state, view='board', filter='全部', page=1, online=false, pollTimer, toastTimer, sending=false, version=0;
const pageSize=8;
async function api(path, data=null, raw=false) {
  const options={headers:{'X-Board-Key':token}, cache:'no-store', signal:AbortSignal.timeout(path.startsWith("wp/")?30000:12000)};
  if(data) {
    options.method='POST';
    options.headers['Content-Type']='application/json';
    options.body=JSON.stringify(data);
  }
  const response=await fetch('/api/'+path,options);
  if (!response.ok) throw Error((await response.json()).error || '请求失败');
  return raw ? response : response.json();
}
function notify(text) {
  clearTimeout(toastTimer);
  const el=$('toast');
  el.hidden=false; el.textContent=text;
  toastTimer=setTimeout(()=>el.hidden=true,3500);
}
function messageError(err) {
  const text=err instanceof TypeError || err.name==='TimeoutError' ? '无法连接主控，请检查本机服务。' : err.message;
  if ($('modal').open && $('dialog-error')) $('dialog-error').textContent=text;
  else notify(text);
}
function put(el,html) {
  // Avoid replacing focused controls on each poll.
  if (el._html!==html) {el.innerHTML=html;el._html=html;}
}
function getTask(id){return state.tasks.find(q=>q.id===id);}
function status(q) {
  const help=state?.assistance?.find(r=>r.qid===q.id);
  if(help)return '<span class="tag held">'+(help.master?'主控回答中':'待协助')+'</span>';
  if(q.held) return '<span class="tag held">已挂起</span>';
  const review=q.work?.review;
  if(review==='等待复核')return '<span class="tag review">'+(state.checking===q.id?'复核中':'待复核')+'</span>';
  if(q.status==='已解出'){
    const sub=q.work?.submission;
    const label=!sub||sub===review?review||'历史归档':['待提交','提交中'].includes(sub)?sub:'待核对';
    return '<span class="tag '+(label==='待核对'?'held':'done')+'" title="'+esc(sub||label)+'">'+esc(label)+'</span>';
  }
  if(q.work?.stalled)return '<span class="tag held">调整策略</span>';
  if(review==='复核失败'||review==='平台驳回')return '<span class="tag held">重新核验</span>';
  const cls=q.status==='求解中'?'open':q.status==='已解出'?'done':'';
  return '<span class="tag '+cls+'">'+esc(q.status)+'</span>';
}
function level(d) {
  if (!d) return '—';
  return '<span class="level '+({低:'low',中:'medium',高:'high'}[d])+'"><span class="bars"><i></i><i></i><i></i></span>'+esc(d)+'</span>';
}
function owner(q) {
  if(!q.held&&q.work?.review==="等待复核")return "独立复核";
  return q.owner ? '<span class="owner tone'+q.owner+'">'+workerName(q.owner)+'</span>' :
    q.status==='已解出'||q.held?'—':!q.eligible?'仅展示':q.status==='求解中'?'待接手':'—';
}
const masterRole=()=>state?.master||'codex';
const masterName=()=>masterRole()==='opencode'?'OpenCode':'Codex';
function fleet(){
  if(!$('agents').children.length){
    $('agents').innerHTML=state.workers.map(w=>'<button class="agent tone'+w.slot+'" data-slot="'+w.slot+'">'+
      '<span class="line"><span class="worker-name">'+bot(w.slot)+'<b>'+workerName(w.slot)+'</b></span><span class="worker-state"></span></span>'+
      '<div class="job ellipsis"></div><div class="agent-model ellipsis"></div><div class="agent-report ellipsis"></div><div class="line time"><span></span><span></span></div><div class="track"><div></div></div></button>').join('');
    $('target').innerHTML='<option value="">'+masterName()+' 主控</option><option value="all">全部 OMP</option>'+
      state.workers.map(w=>'<option value="'+w.slot+'">'+workerName(w.slot)+'</option>').join('');
  }
  $('capacity').textContent=state.workers.filter(w=>w.id).length+' / '+state.workers.length;
  state.workers.forEach(w=>{
    const q=getTask(w.id), el=$('agents').querySelector('[data-slot="'+w.slot+'"]');
    const label=state.paused?'暂停':w.cooldown?'冷却':w.failures?'重试':q?'工作中':'空闲';
    const elState=el.querySelector('.worker-state');
    elState.className='worker-state '+(state.paused||w.failures?'wait':q?'':'idle');
    put(elState,'<span class="dot"></span>'+label);
    el.querySelector('.job').textContent=q?q.name:state.paused?'调度已暂停':'等待分配';
    const budget=w.budget||state.slice;
    const model=el.querySelector('.agent-model'), report=el.querySelector('.agent-report');
    model.textContent=modelLabel(w.model,true)+' · '+(w.cooldown?w.cooldown+'s':q?(w.attachment||'题面'):'待命');
    model.title=w.model+' · '+(w.attachment||'题面')+' · '+(w.tool||'auto');
    report.textContent=q?(q.findings.at(-1)||w.progress+' · '+(w.turn_seconds||0)+'s'):'暂无回报';
    report.title=report.textContent;
    el.querySelector('.time span').textContent=q?elapsed(w.seconds):'--:--';
    el.querySelector('.time span+span').textContent=w.seconds>=budget?'继续求解':elapsed(budget);
    el.querySelector('.track div').style.width=Math.min(100,100*w.seconds/budget)+'%';
    el.title=workerName(w.slot)+' · '+(q?w.progress:label)+' · 查看详情';
  });
}
function table(){
  const all=state.tasks;
  const archive=view==='archive';
  $('tabs').hidden=archive;
  const statuses=['全部','未做','求解中','已解出'];
  if (all.some(q=>q.work?.review==='等待复核'))statuses.push('待复核');
  if (all.some(q=>q.held)) statuses.push('已挂起');
  if(!statuses.includes(filter)) filter='全部';
  const matches=(q,f)=>f==='全部'||(f==='已挂起'?q.held:f==='待复核'?q.work?.review==='等待复核':q.status===f);
  put($('tabs'),statuses.map(f=>'<button class="'+(filter===f?'on':'')+'" data-filter="'+f+'" aria-pressed="'+(filter===f)+'">'+f+' <b>'+all.filter(q=>matches(q,f)).length+'</b></button>').join(''));
  const term=$('query').value.trim().toLowerCase();
  const rows=all.filter(q=>matches(q,archive?'已解出':filter)&&
    [q.id,q.name,q.category,...q.findings].join(' ').toLowerCase().includes(term));
  const pages=Math.max(1,Math.ceil(rows.length/pageSize));page=Math.min(pages,page);
  const start=(page-1)*pageSize;
  put($('rows'),rows.slice(start,start+pageSize).map(q=>{
    const note=q.findings.at(-1)||(q.platform?q.platform.score+' · 全场解题数 '+q.platform.solves:'—');
    return '<tr data-id="'+esc(q.id)+'" tabindex="0" aria-label="查看 '+esc(q.name)+'">'+
      '<td><strong>'+(q.work?.pinned?'↑ ':'')+esc(q.name)+'</strong><small>#'+esc(q.id)+' · '+esc(q.category)+(q.wp?' · WP '+esc(q.wp.status):'')+'</small></td>'+
      '<td>'+status(q)+'</td><td>'+level(q.difficulty)+'</td><td>'+owner(q)+'</td>'+
      '<td title="'+esc(note)+'">'+esc(note)+'</td><td>'+icon('right')+'</td></tr>';
  }).join('') || '<tr><td colspan="6" class="empty">'+
    (term?'没有匹配的题目':archive?'解出题目后，WP 和会话会显示在这里。':all.length?'当前状态下没有题目':'等待新题。可用「立即查新」检查题源。')+'</td></tr>');
  $('stats').textContent='共 '+rows.length+' 题'+(rows.length?' · 显示 '+(start+1)+'–'+Math.min(start+pageSize,rows.length):'');
  $('page').textContent=page+' / '+pages;
  $('prev').disabled=page<=1;$('nextPage').disabled=page>=pages;
}
function eventRow(e) {
  return '<div class="logitem"><small>'+stamp(e.stamp)+'<b>'+esc(e.kind)+'</b>'+
    (e.qid?'　#'+esc(e.qid):'')+(e.slot?'　'+workerName(e.slot):'')+'</small><p>'+esc(e.text)+'</p></div>';
}
function logs(){
  const term=$('logQuery').value.trim().toLowerCase();
  put($('events'),state.events.filter(e=>[e.kind,e.text,e.qid,e.slot?workerName(e.slot):''].join(' ').toLowerCase().includes(term)).map(eventRow).join('') || '<div class="empty">暂无匹配事件</div>');
}
function chat(){
  const area=$('dialogue');
  const nearEnd=area.scrollHeight-area.clientHeight-area.scrollTop<60;
  const html=state.chat.map(e=>{
    const c=e.command;
    if(c){
      const receiver=c.kind==='ask'?masterName():c.target==='all'?'全部 OMP':workerName(c.target);
      const result=!c.done?'排队中':c.kind==='ask'?'已回复':e.unread?'已投递，待 '+e.unread+' 个确认':'已读';
      return '<div class="msg me"><div><div class="msghead">我 → '+receiver+' · '+result+'<small>'+stamp(e.stamp)+'</small></div><p>'+esc(c.text)+'</p></div></div>';
    }
    const image=e.slot?bot(e.slot):'<span class="mark">'+icon('terminal')+'</span>';
    return '<div class="msg">'+image+'<div><div class="msghead"><b class="'+(e.slot?'tone'+e.slot:'')+'">'+
      (e.slot?workerName(e.slot)+' · #'+esc(e.qid):e.kind==='主控错误'?'主控错误':'主控')+
      '</b><small>'+stamp(e.stamp)+'</small></div><p>'+esc(e.text)+'</p></div></div>';
  }).join('');
  put(area,html);
  if(nearEnd)area.scrollTop=area.scrollHeight;
  $('masterState').textContent=state.planning?'思考中…':state.demo?'模拟回复':masterName();
}
let sound, reminders=false;
const alerted=new Set();
$('alerts').onclick=async()=>{
  reminders=!reminders;
  $('alerts').textContent=reminders?'关闭求助提醒':'开启求助提醒';
  $('alerts').setAttribute('aria-pressed',String(reminders));
  if(!reminders)return;
  try{
    sound??=new AudioContext();
    await sound.resume();
    if('Notification' in window && Notification.permission==='default')await Notification.requestPermission();
  }catch{notify('浏览器限制了部分提醒，页面弹窗仍可用');}
};
function overview(){
  const counts=['等待复核','复核通过','平台通过'].map(k=>[k,state.tasks.filter(q=>q.work?.review===k).length]);
  put($('outcomes'),counts.map(([k,n])=>'<span>'+k+' <b>'+n+'</b></span>').join(''));
  const left=Math.ceil((state.deadline-state.now)/60);
  $('deadline').textContent=state.deadline?(left>0?'距截止 '+left+' 分钟':'截止时间已到'):'设置截止时间';
  for(const r of waitingHelp()){
    if(!reminders||alerted.has(r.id))continue;
    alerted.add(r.id);
    if(sound?.state==='running'){
      const osc=sound.createOscillator(), g=sound.createGain();
      g.gain.setValueAtTime(.06,sound.currentTime);
      g.gain.exponentialRampToValueAtTime(.001,sound.currentTime+.2);
      osc.connect(g).connect(sound.destination);osc.start();osc.stop(sound.currentTime+.2);
    }
    if(document.hidden&&'Notification' in window&&Notification.permission==='granted'){
      try{new Notification('黑板待协助',{body:workerName(r.slot)+' · #'+r.qid,tag:'ctf-'+r.id});}catch{}
    }
  }
}
$('deadline').onclick=()=>{
  if(!state)return;
  showModal('比赛截止时间','<p class="wrap">按本机时间填写。临近截止时优先处理接近完成的题目，到点后保持服务运行。</p>'+
    '<div class="line"><input type="datetime-local" id="end" aria-label="截止时间">'+
    actionButton('save','保存')+actionButton('clear','清除')+'</div>');
  if(state.deadline){
    const date=new Date(state.deadline*1000);
    $('end').value=new Date(+date-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
  }
  $('modal-body').onclick=async e=>{
    const act=e.target.closest('[data-act]')?.dataset.act;
    if(!act)return;
    const epoch=act==='clear'?0:Date.parse($('end').value)/1000;
    if(!Number.isFinite(epoch)||epoch<0)return messageError(Error('请填写有效日期'));
    if(await send('deadline','',String(epoch)))$('modal').close();
  };
};
function modelLabel(model, compact=false){
  if(!model)return 'CLI 默认';
  if(model==='deepseek/deepseek-flash')return compact?'DeepSeek Flash':'DeepSeek 直连 · Flash（支持图片）';
  if(model==='deepseek/deepseek-v4-pro')return compact?'DeepSeek V4 Pro':'DeepSeek 直连 · V4 Pro（仅文本）';
  return compact?model.split('/').at(-1):model;
}
function modelOptions(choices, selected, inherit){
  return ['@default',...choices].map(m=>{
    const label=m==='@default'?inherit:modelLabel(m);
    return '<option value="'+esc(m)+'"'+(m===selected?' selected':'')+'>'+esc(label)+'</option>';
  }).join('');
}
function renderModels(){
  $('masterModel').querySelector('b').textContent=masterName();
  for(const role of [masterRole(),'omp']){
    const btn=$(role==='omp'?'ompModel':'masterModel'), config=state.modelSettings?.[role];
    btn.hidden=!config?.choices.length;
    if(btn.hidden)continue;
    const name=role===masterRole()?masterName()+' 主控':'OMP 子智能体';
    btn.querySelector('span').textContent=modelLabel(config.current,true);
    btn.title='切换'+name+'模型 · '+(config.current||'CLI 默认');
    btn.setAttribute('aria-label',btn.title);
  }
}
function chooseModel(role){
  const config=state.modelSettings[role], omp=role==='omp';
  const scope=omp?'所有跟随默认设置的 OMP 将在下一轮使用此模型。单题指定的模型保持不变。':
    '下一次主控调度、回答求助和独立复核将使用此模型。';
  const label=omp?'OMP 子智能体':masterName()+' 主控';
  const selected=config.selected;
  showModal('切换'+label+'模型',
    '<p class="wrap">'+scope+'当前调用会继续完成。设置保存在本黑板。</p>'+
    '<h3><label for="boardModel">当前使用 '+esc(modelLabel(config.current))+'</label></h3>'+
    '<select id="boardModel">'+modelOptions(config.choices,selected,'恢复默认 · '+modelLabel(config.default))+'</select>'+
    '<p id="modelHint" role="status"></p><div class="line">'+
    '<button type="button" class="btn primary" id="applyModel">确认切换</button>'+
    '<button type="button" class="btn" id="cancelModel">取消</button></div>');
  $('modal-body').onclick=null;
  const input=$('boardModel'), apply=$('applyModel');
  input.onchange=()=>{
    const next=input.value==='@default'?config.default:input.value;
    apply.disabled=input.value===selected;
    $('modelHint').textContent=next.startsWith('deepseek/')?
      '直连 api.deepseek.com，按该账户计费。'+(next.endsWith('v4-pro')?'保留文字和 OCR 摘要，不发送原图。':'已开启原图输入时可传入图片。'):
      (omp?'可在题目详情中单独指定模型。':'使用本机 '+masterName()+' CLI 的登录配置。');
  };
  input.onchange();
  input.focus();
  $('cancelModel').onclick=()=>$('modal').close();
  apply.onclick=async()=>{
    apply.disabled=true;
    input.disabled=true;
    const ok=await send('board_model',role,input.value);
    if($('boardModel')!==input)return;
    if(ok)$('modal').close();
    else {input.disabled=false;input.onchange();}
  };
}
$('masterModel').onclick=()=>chooseModel(masterRole());
$('ompModel').onclick=()=>chooseModel('omp');
function render(){
  renderModels();
  $('signal').className='signal ok';
  $('signal').textContent=state.paused?'求解已暂停':'主控在线';
  $('source').textContent=state.source;
  const match=state.competition;
  $('competition').hidden=!match;
  if(match){
    const stale=state.now-match.updated>85;
    put($('competition'),'<b>'+esc(match.name)+'</b><span>队伍通过 <strong>'+match.team+' / '+match.total+'</strong></span>'+
      '<span>接口自动同步</span><span class="'+(stale?'bad':'')+'">'+
      (stale?'同步已延迟，请检查网络或令牌 · ':'')+'最近读取 '+stamp(match.updated)+'</span>');
  }
  $('next').textContent=state.polling?'检查中':elapsed(state.nextPoll);
  $('toggle').innerHTML=state.paused?icon('play')+'恢复求解':icon('pause')+'暂停求解';
  $('connection').textContent=(state.demo?'演练模式 · 无真实模型调用':'本机模式 · '+state.source+(state.autoSubmit?' · 自动交题已开启':' · 自动交题关闭'))+'　/　时间片 '+elapsed(state.slice);
  $('updated').textContent='最近同步 '+stamp(state.now);
  overview();liveDetail();fleet();table();if(view==='logs')logs();chat();controls();updateHelp();window.wpTick?.();
}
function controls(){
  $('send').disabled=!online||sending||!$('message').value.trim();
  $('toggle').disabled=!online||sending;
  for(const id of ['masterModel','ompModel'])$(id).disabled=!online||sending;
  $('sync').disabled=!online||sending||state?.polling;
}
async function refresh(){
  if(shuttingDown)return;
  const n=++version; clearTimeout(pollTimer);
  try{
    const value=await api('state');
    if(n!==version)return;
    state=value;online=true;
    $('error').hidden=true;
    render();
  }catch(err){
    if(n!==version)return;
    online=false;controls();
    $('signal').textContent='已断开';$('signal').className='signal bad';
    $('error').hidden=false;
    $('error').textContent=err instanceof TypeError?'与主控连接中断，正在重试。显示的是最后一次同步的数据。':err.message;
  }finally{
    if(n===version)pollTimer=setTimeout(refresh,online&&!document.hidden?1500:4000);
  }
}


// Polling may repeat a request many times. Never replace a draft while it is open.
const assistDialog=$('assistance');
const deferred=new Set(), drafts=new Map();
let currentHelp=null, answering=false;
function waitingHelp(){
  return (state?.assistance||[]).filter(r=>!r.master);
}
function showHelp(r){
  currentHelp=r;
  const q=getTask(r.qid);
  $('assist-title').textContent='子智能体求助 · '+workerName(r.slot);
  $('assist-from').innerHTML=bot(r.slot)+'<span>#'+esc(r.qid)+'　'+esc(q?.name)+'</span>';
  $('assist-question').textContent=r.question;
  $('assist-reason').hidden=!r.error;
  $('assist-reason').textContent=r.error?'主控回复　'+r.error:'';
  $('assist-error').textContent='';
  $('assist-text').value=drafts.get(r.id)||'';
  $('assist-form').hidden=!$('assist-text').value;
  assistDialog.querySelector('[data-choice=user]').setAttribute('aria-expanded',String(!$('assist-form').hidden));
  assistDialog.showModal();
  assistDialog.scrollTop=0;
}
function updateHelp(){
  const pending=waitingHelp(), total=state.assistance?.length||0;
  const ids=new Set(pending.map(r=>r.id));
  for(const id of deferred)if(!ids.has(id)){deferred.delete(id);drafts.delete(id);}
  $('help-queue').hidden=!total;
  $('help-queue').disabled=!pending.length;
  $('help-queue').textContent=pending.length?'待协助 '+pending.length:'主控回答中 '+total;
  if(answering)return;
  if(currentHelp&&!ids.has(currentHelp.id)){
    assistDialog.close();
    currentHelp=null;
  }
  if(assistDialog.open||$('modal').open||$('studio').open||$('wpPrompt').open||document.hidden||!online)return;
  const next=pending.find(r=>!deferred.has(r.id));
  if(next)showHelp(next);
}
function later(){
  if(answering||!currentHelp)return;
  deferred.add(currentHelp.id);
  drafts.set(currentHelp.id,$('assist-text').value);
  currentHelp=null;
  assistDialog.close();
  updateHelp();
}
$('assist-later').onclick=later;
assistDialog.oncancel=e=>{e.preventDefault();later();};
$('help-queue').onclick=()=>{
  const pending=waitingHelp();
  if(pending.length)showHelp(pending[0]);
};
async function answerHelp(choice){
  if(answering||!currentHelp)return;
  const r=currentHelp, text=choice==='user'?$('assist-text').value.trim():'';
  const error=$('assist-error');
  if(choice==='user'&&!text){error.textContent='请先填写回答。';$('assist-text').focus();return;}
  answering=true;
  error.textContent='';
  const fields=assistDialog.querySelectorAll('button,textarea');
  fields.forEach(el=>el.disabled=true);
  try{
    await api('command',{kind:'assist',request:r.id,target:r.qid,choice,text});
    deferred.add(r.id);
    currentHelp=null;
    assistDialog.close();
    notify(choice==='master'?'已请主控回答 #'+r.qid:'#'+r.qid+' 已回到调度队列');
  }catch(err){error.textContent=err.message;}
  finally{
    fields.forEach(el=>el.disabled=false);
    answering=false;
    await refresh();
  }
}
assistDialog.querySelectorAll('[data-choice]').forEach(btn=>btn.onclick=()=>{
  if(btn.dataset.choice!=='user')return answerHelp(btn.dataset.choice);
  const form=$('assist-form');
  form.hidden=!form.hidden;
  btn.setAttribute('aria-expanded',String(!form.hidden));
  if(!form.hidden)$('assist-text').focus();
});
$('assist-form').onsubmit=e=>{e.preventDefault();answerHelp('user');};

function showModal(title,body){
  $('modal-title').textContent=title;
  $('modal-body').innerHTML=body+'<span id="dialog-error" role="alert" class="bad"></span>';
  if(!$('modal').open)$('modal').showModal();
  $('modal').scrollTop=0;
}
function actionButton(action,label){
  return '<button class="btn" data-act="'+action+'">'+label+'</button>';
}
function wide(on){
  document.body.classList.toggle('wide',on);
  $('expand').innerHTML=icon(on?'close':'expand');
  $('expand').title=on?'收起对话':'展开对话';
  $('expand').setAttribute('aria-label',$('expand').title);
  $('dialogue').scrollTop=$('dialogue').scrollHeight;
}
function talkTo(slot){
  $('modal').close();$('target').value=String(slot);
  if(matchMedia('(max-width:1020px)').matches) wide(true);
  $('message').focus();
}
function worker(slot){
  const w=state.workers.find(w=>w.slot===slot), q=getTask(w.id);
  showModal(workerName(slot)+' · 智能体详情',
    '<div class="line">'+bot(slot)+'<b>'+esc(w.progress)+'</b><span class="muted">待确认消息 '+w.unread+' 条 · 连续失败 '+w.failures+' 次</span></div>'+
    (q?'<h3>#'+esc(q.id)+'　'+esc(q.name)+'</h3><p class="wrap">本次已用 '+elapsed(w.seconds)+'，时间片 '+elapsed(w.budget||state.slice)+'</p>'+
    '<p class="wrap" id="workerLive"></p>':'<p class="wrap">当前未分配题目。留言将在下一轮交付。</p>')+
    '<br><div class="line">'+actionButton('tell','发消息给 '+workerName(slot))+(q?actionButton('open','查看题目'):'')+'</div>');
  $('modal-body').onclick=e=>{
    const a=e.target.closest('[data-act]')?.dataset.act;
    if(a==='tell')talkTo(slot);
    if(a==='open')detail(q.id);
  };
  if(q){$('workerLive').dataset.slot=slot;liveDetail();}
}
function workCard(q,candidate){
  const w=q.work||{}, lines=[];
  for(const [key,label] of Object.entries({facts:'已知',tried:'已尝试',failed:'未奏效',hypothesis:'待验证',next_step:'下一步',shared:'共享经验'})){
    const value=w[key];
    if(value?.length)lines.push('<dt>'+label+'</dt><dd>'+esc(Array.isArray(value)?value.join('\n'):value)+'</dd>');
  }
  return '<div class="line">'+status(q)+'<span>'+esc(q.category)+'</span>'+level(q.difficulty)+
    owner({...q,eligible:getTask(q.id)?.eligible})+'<span class="muted">领取 '+q.visits+' 次 · 回报 '+(w.rounds||0)+' 轮</span></div>'+
    (w.stalled||w.streak>1?'<p class="wrap">'+(w.stalled?'检测到停滞，已请求调整':'相似回报 '+w.streak+' / '+state.stallRounds)+'</p>':'')+
    (candidate?'<h3>候选答案 · '+esc(w.review)+'</h3><code class="candidate">'+esc(candidate)+'</code>':'')+
    (w.submission?'<p class="wrap">自动交题 · '+esc(w.submission)+'</p>':'')+
    (w.review_reason?'<p class="wrap">'+esc(w.review_reason)+'</p>':'')+
    (lines.length?'<h3>交接记录</h3><dl class="memo">'+lines.join('')+'</dl>':'');
}
function signature(q){
  return JSON.stringify([q?.owner,q?.visits,q?.held,q?.status,q?.work,state.checking,state.modelSettings?.omp.current,
    state.events.find(e=>e.qid===q?.id)?.seq,state.assistance?.find(r=>r.qid===q?.id)?.id]);
}
let modalRequest=0;
async function liveDetail(){
  const live=$('workerLive');
  if(live){
    const w=state.workers.find(w=>w.slot===+live.dataset.slot), q=getTask(w.id);
    live.textContent=w.model+' · '+(w.attachment||'题面')+' · '+(w.tool||'auto')+'\n'+
      w.progress+' · 本轮 '+(w.turn_seconds||0)+' 秒\n'+(q?.findings.at(-1)||'暂未回报');
  }
  const box=$('taskLive');
  if(!$('modal').open||!box||box.dataset.loading)return;
  const id=box.dataset.id, next=getTask(id), key=signature(next);
  if(!next||box.dataset.version===key)return;
  if(box.dataset.controls!==controlKey(next)){
    const draft=$('note-form')?.querySelector('textarea')?.value;
    if(!draft)return detail(id);
  }
  box.dataset.loading='1';
  try{
    const d=await api('task/'+encodeURIComponent(id));
    if($('taskLive')!==box)return;
    put(box,workCard(d.task,d.candidate));
    put($('timeline'),d.history.map(eventRow).join(''));
    box.dataset.version=key;
  }catch(err){if($('taskLive')===box)messageError(err);}
  finally{delete box.dataset.loading;}
}
function controlKey(q){
  return [q.owner,q.held,q.status,q.work?.pinned,q.work?.model,state.modelSettings?.omp.current,waitingHelp().some(r=>r.qid===q.id)].join('|');
}
async function detail(id) {
  const request=++modalRequest;
  showModal('题目详情','正在加载…');
  $('modal-body').onclick=null;
  try{
    const {task:q,description,files,history,candidate}=await api('task/'+encodeURIComponent(id));
    if(!$('modal').open||request!==modalRequest)return;
    const solved=q.status==='已解出';
    const actions=solved ? actionButton('wp','原始 WP')+actionButton('download','下载原始记录')+
      actionButton('session','下载会话')+actionButton('reopen','重开题目')+
      (q.work.review==='平台通过'?'':actionButton('accepted','标记平台通过'))+actionButton('rejected','平台驳回并重做'):
      actionButton('pin',q.work.pinned?'取消置顶':'置顶')+
      (q.owner?actionButton('handoff','交接任务'):'')+
      (waitingHelp().some(r=>r.qid===id)?actionButton('assist','处理求助'):'')+
      actionButton(q.held?'release':'hold',q.held?'解除挂起':'挂起题目')+
      (q.owner?actionButton('tell','向 '+workerName(q.owner)+' 留言'):'');
    showModal('#'+q.id+'　'+q.name,
      '<section id="taskLive">'+workCard(q,candidate)+'</section>'+
      '<h3>题面</h3><p class="wrap">'+esc(description)+'</p>'+
      (files.length?'<h3>附件</h3><p class="wrap">'+files.map((f,i)=>(i+1)+'. '+esc(f.name)+' · '+f.size+' B · '+esc(f.type||'原件')+(f.source?'（来源 #'+f.source+'）':'')+
        (f.summary?'<br><span class="muted">'+esc(f.summary)+'</span>':'')).join('<br>')+'</p>':'')+
      (!solved&&state.models.length?'<h3>下一轮模型</h3><div class="line"><select id="taskModel" aria-label="选择模型">'+
        modelOptions(state.models,q.work.model||'@default','跟随 OMP · '+modelLabel(state.modelSettings.omp.current,true))+
        '</select>'+actionButton('model','切换模型')+'</div>':'')+
      '<h3>操作</h3><div class="line">'+(state.wpEnabled?actionButton('studio','图文 WP · 截图管理'):'')+actions+'</div><pre hidden id="wp"></pre>'+
      (!solved?'<form id="note-form"><textarea aria-label="题目备注" maxlength="4000" placeholder="将提示或发现写入黑板，交给下一轮 OMP…" required></textarea><button class="btn primary">添加备注</button></form>':'')+
      '<h3>实时记录 · 最新在前</h3><section id="timeline">'+history.map(eventRow).join('')+'</section>');
    const box=$('taskLive');
    box.dataset.id=id; box.dataset.version=signature(getTask(id)); box.dataset.controls=controlKey(q);
    if(!solved)$('note-form').onsubmit=async e=>{
      e.preventDefault();
      if(await send('note',id,e.target.querySelector('textarea').value)) $('modal').close();
    };
    $('modal-body').onclick=async e=>{
      const act=e.target.closest('[data-act]')?.dataset.act;
      if (!act)return;
      if (act==='studio'){window.openStudio(id);return;}
      if (act==='assist'){
        const r=waitingHelp().find(r=>r.qid===id);
        $('modal').close();
        if(r)showHelp(r);
        return;
      }
      if (act==='tell')return talkTo(q.owner);
      if (['hold','release','reopen','pin','handoff','model','accepted','rejected'].includes(act)){
        if(act==='rejected'&&!confirm('确认平台已驳回？将保留旧归档并重新分配。'))return;
        if(act==='accepted'&&!confirm('确认平台已通过此答案？仅记录反馈，不会提交。'))return;
        if(act==='handoff'&&!confirm('结束当前回合并交接？已有回报会保留，优先交给其他空闲智能体。'))return;
        if(act==='reopen'&&!confirm('重新分配这道题？原有归档会保留。'))return;
        const value=act==='model'?$('taskModel').value:act==='pin'?(q.work.pinned?'off':'on'):'';
        if(await send(act,id,value))$('modal').close();
        return;
      }
      try{
        const name=act==='session'?'session.jsonl':'WP.md';
        const file=await api('task/'+encodeURIComponent(id)+'/'+name,null,true);
        if(act==='wp'){
          const text=await file.text();
          if(request!==modalRequest||!$('wp'))return;
          $('wp').textContent=text;$('wp').hidden=false;
          $('wp').scrollIntoView({block:'nearest'});
        }else{
          const url=URL.createObjectURL(await file.blob());
          const link=document.createElement('a');link.href=url;link.download=id+'-'+name;link.click();
          setTimeout(()=>URL.revokeObjectURL(url),60000);
        }
      }catch(err){messageError(err);}
    };
  }catch(err){if(request===modalRequest)messageError(err);}
}
async function send(kind,target='',text=''){
  if(!online||sending){messageError(Error('主控未连接或正在发送'));return false;}
  sending=true;controls();
  try{
    const result=await api('command',{kind,target,text:text.trim()});
    notify('指令 #'+result.seq+' 已送入主控队列');
    await refresh();
    if(kind==='ask'||kind==='tell')$('dialogue').scrollTop=$('dialogue').scrollHeight;
    setTimeout(refresh,350);
    return true;
  }catch(err){messageError(err);return false;}
  finally{sending=false;controls();}
}
const shortcuts=[['sync','立即查新'],['pause','暂停求解'],['resume','恢复求解'],['tell','向 OMP 留言'],['note','添加题目备注'],['hold','挂起题目'],['release','解除挂起'],['reopen','重开已解题']];
$('shortcuts').innerHTML=shortcuts.map(([cmd,desc])=>'<button type="button" data-cmd="'+cmd+'"><code>/'+cmd+'</code>'+desc+'</button>').join('');
$('commands').onclick=()=>$('shortcuts').hidden=!$('shortcuts').hidden;
$('shortcuts').onclick=e=>{
  const cmd=e.target.closest('[data-cmd]')?.dataset.cmd;
  if(!cmd)return;
  $('message').value='/'+cmd+(['sync','pause','resume'].includes(cmd)?'':' ');
  $('shortcuts').hidden=true;
  $('message').focus();controls();
  if(cmd==='tell') notify('/tell 槽位号或 all 留言内容');
  if(cmd==='note') notify('/note 题号 备注内容');
  if(['hold','release','reopen'].includes(cmd))notify('/'+cmd+' 题号');
};
$('message').oninput=()=>{
  $('shortcuts').hidden=$('message').value!=='/';controls();
};
$('message').onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){
    e.preventDefault();if(!$('send').disabled)$('compose').requestSubmit();
  }
};
$('compose').onsubmit=async e=>{
  e.preventDefault();
  const original=$('message').value;
  let text=original.trim(), target=$('target').value, kind=target?'tell':'ask';
  if(!text)return;
  if(text.startsWith('/')){
    const parts=text.slice(1).split(/\s+/);
    kind=parts.shift();
    if(!shortcuts.some(([cmd])=>cmd===kind))return notify('未知指令，请查看快捷指令');
    const hasTarget=['hold','release','reopen','tell','note'].includes(kind);
    target=hasTarget?parts.shift()||'':'';
    text=parts.join(' ');
    if(hasTarget&&!target)return notify(kind==='tell'?'请填写槽位号或 all':'请填写题号');
    if(kind==='reopen'&&!confirm('重开此题并保留旧归档？'))return;
  }
  $('shortcuts').hidden=true;
  if(await send(kind,target,text)&&$('message').value===original)$('message').value='';
  controls();
};
$('help').onclick=()=>{
  $('modal-body').onclick=null;
  showModal('控制台使用说明',
    '<p class="wrap">此页只连接本机主控。每 1.5 秒刷新运行状态。请勿分享带访问密钥的启动链接。</p>'+
    '<h3>查看和控制</h3><p class="wrap">点击智能体查看当前任务与待确认消息。点击题目查看题面、发现和交接记录。进度条表示时间片消耗，并非完成百分比。挂起会中断当前轮次，先前回报会保留。</p>'+
    '<h3>对话与指令</h3><p class="wrap">发给主控的普通消息用于询问进度和提供调度建议。选中 OMP 后，消息在其下一轮读取。要直接改变调度，请使用按钮或下列指令。</p>'+
    '<pre>/sync\n/pause\n/resume\n/tell 2 请核对行号\n/tell all 请汇报进展\n/note 101 第一行是标题\n/hold 101\n/release 101\n/reopen 109</pre>'+
    '<p class="wrap">手机上可左右滑动查看各智能体。已解出表示本地已归档。启用自动交题后，只有本场远程题目复核通过才会提交。结果不明确时请先核对平台记录。</p>'+
    '<h3>本机服务</h3><p class="wrap">停止后将结束主控与所有 OMP 本轮调用，已写入的记录会保留。</p>'+
    '<button class="btn bad" id="shutdown">停止服务</button>');
  $('shutdown').disabled=!online;
  $('shutdown').onclick=async()=>{
    if(!online||!confirm('确认停止主控和所有 OMP？控制台将断开连接，需从终端重新启动。'))return;
    $('shutdown').disabled=true;
    try{
      await api('command',{kind:'stop',target:'confirmed'});
      shuttingDown=true;online=false;version++;clearTimeout(pollTimer);
      $('modal').close();wide(false);controls();
      $('signal').className='signal';$('signal').textContent='正在停止';
      $('error').hidden=false;
      $('error').textContent='停止指令已送达。主控正在释放任务，可以关闭此页面。重启后请使用终端打印的新链接。';
    }catch(err){messageError(err);$('shutdown').disabled=false;}
  };
};
document.querySelectorAll('[data-view]').forEach(el=>el.onclick=()=>{
  view=el.dataset.view;
  document.querySelectorAll('[data-view]').forEach(b=>b.classList.toggle('selected',b===el));
  $('tasks').hidden=view==='logs';$('logs').hidden=view!=='logs';
  $('heading').textContent=view==='archive'?'解题归档':'共享黑板';
  $('boardicon').innerHTML=icon(view==='archive'?'archive':'board');
  filter='全部';page=1;$('query').value='';$('logQuery').value='';
  if(state){table();logs();}
});
$('sync').onclick=()=>send('sync');
$('toggle').onclick=()=>send(state.paused?'resume':'pause');
$('agents').onclick=e=>{const w=e.target.closest('[data-slot]');if(w)worker(+w.dataset.slot);};
$('tabs').onclick=e=>{const b=e.target.closest('[data-filter]');if(b){filter=b.dataset.filter;page=1;table();}};
$('query').oninput=()=>{page=1;if(state)table();};
$('logQuery').oninput=()=>{if(state)logs();};
$('rows').onclick=e=>{const row=e.target.closest('[data-id]');if(row)detail(row.dataset.id);};
$('rows').onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();e.target.click();}};
$('prev').onclick=()=>{if(state){page=Math.max(1,page-1);table();}};
$('nextPage').onclick=()=>{if(state){page++;table();}};
$('close').onclick=()=>$('modal').close();
$('modal').onclose=()=>{modalRequest++;if(state)updateHelp();};
$('expand').onclick=()=>wide(!document.body.classList.contains('wide'));
$('mobile-chat').onclick=()=>wide(true);
document.addEventListener('keydown',e=>{
  if(e.key==='Escape'&&!$('modal').open&&!assistDialog.open){
    if(!$('shortcuts').hidden)$('shortcuts').hidden=true;
    else wide(false);
  }
});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
controls();refresh();

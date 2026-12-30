'use strict';
(()=>{
const studio=$('studio'),prompt=$('wpPrompt'),zoom=$('wpZoom'),editor=$('wpText');
let doc=null,id='',pending=false,dirty=false,replace=null,photo=null,geometry={},start=null,nonce=0;
let promptTask=null;
const deferred=new Set(), urls=new Map();
const route=()=> 'wp/'+encodeURIComponent(id);
const info=msg=>{$('wpInfo').textContent=msg||'';};
const revoke=()=>{for(const u of urls.values())URL.revokeObjectURL(u);urls.clear();};
const parser=window.markdownit?.({html:false,linkify:false,breaks:true,typographer:false});
if(parser){
  parser.renderer.rules.image=(tokens,i)=>{
    const src=tokens[i].attrGet('src'), pic=doc?.pics.find(p=>p.path===src||encodeURI(p.path)===src);
    const url=pic&&urls.get(pic.sha);
    return url?'<img src="'+esc(url)+'" data-img="'+pic.id+'" alt="'+esc(pic.stage)+'">':'<small class="bad">截图不可用</small>';
  };
  parser.renderer.rules.link_open=()=>'<span>';
  parser.renderer.rules.link_close=()=>'</span>';
}
function preview(){
  if(!doc)return;
  if(parser)$('wpPreview').innerHTML=parser.render(editor.value);
  else $('wpPreview').textContent=editor.value;
  dirty=editor.value!==doc.text;
  $('wpDirty').textContent=dirty?'未保存':'已同步';
}
editor.oninput=preview;
function guard(){
  return !dirty||confirm('有未保存的修改，确定放弃这些内容吗？');
}
function enable(){
  for(const k of ['wpSave','wpRegen','wpMd','wpZip','wpUpload'])$(k).disabled=!doc||pending;
  $('wpZip').disabled||=Boolean(doc?.pending);
  editor.readOnly=!doc||pending;
}
async function paint(d,n){
  if(n!==nonce||!studio.open)return;
  doc=d;
  $('studioTitle').textContent='#'+id+'　'+d.name;
  $('wpState').textContent='图文 WP · '+d.status+(d.pending?' · 还有 '+d.pending+' 张待处理':'')+(d.manual?' · 手动编辑':'');
  $('wpCount').textContent=d.pics.length+' 张';
  const selected=$('wpStage').value;
  $('wpStage').innerHTML=d.stages.map(s=>'<option>'+esc(s)+'</option>').join('');
  $('wpStage').value=d.missing[0]||selected||d.stages[0];
  info([d.errors?'有 '+d.errors+' 张截图失败，可重新生成或手动补充':'',
        d.missing.length&&!d.pending&&d.solved?'缺少 '+d.missing.join('、'):'',...d.issues].filter(Boolean).join(' · '));
  if(editor.value!==d.text)editor.value=d.text;
  for(const [hash,url] of urls)if(!d.pics.some(p=>p.sha===hash)){URL.revokeObjectURL(url);urls.delete(hash);}
  for(let i=0;i<d.pics.length;i+=5){
    await Promise.all(d.pics.slice(i,i+5).map(async p=>{
      if(urls.has(p.sha))return;
      try{
        const file=await api(route()+'/'+p.sha+'.png',null,true);
        const blob=await file.blob();
        if(n===nonce)urls.set(p.sha,URL.createObjectURL(blob));
      }catch(err){if(n===nonce)info('截图读取失败，请重新生成或替换。');}
    }));
  }
  if(n!==nonce)return;
  const btn=(a,t,disabled=false)=>'<button class="plain" data-wp="'+a+'" '+(disabled?'disabled':'')+'>'+t+'</button>';
  $('wpPics').innerHTML=d.pics.map((p,i)=>
    '<figure data-id="'+p.id+'"><button data-wp="zoom" aria-label="放大截图">'+
    (urls.has(p.sha)?'<img src="'+esc(urls.get(p.sha))+'" alt="'+esc(p.stage)+'">':'图片不可用')+'</button>'+
    '<figcaption>'+pad(i+1)+'　'+esc(p.stage)+'</figcaption><small>'+esc(p.source)+'</small><div class="line">'+
    btn('up','上移',!i)+btn('down','下移',i===d.pics.length-1)+btn('insert','插入')+
    btn('replace','替换')+btn('delete','删除')+'</div></figure>').join('')||'<p class="wp-tip">暂时没有截图。</p>';
  preview();
}
async function update(data=null){
  if(pending||!studio.open)return;
  const n=nonce;
  pending=true;enable();
  try{
    const result=await api(route(),data?{...data,rev:doc.rev}:null);
    await paint(result,n);
    return true;
  }catch(err){if(n===nonce)info(err.message);return false;}
  finally{if(n===nonce){pending=false;enable();}}
}
window.openStudio=async qid=>{
  if(prompt.open)prompt.close();
  if($('modal').open)$('modal').close();
  if(studio.open)return;
  revoke();nonce++;id=qid;doc=null;pending=false;dirty=false;replace=null;
  $('studioTitle').textContent='加载图文 WP…';
  for(const k of ['wpPreview','wpPics','wpInfo','wpState','wpCount','wpDirty','wpStage'])$(k).textContent='';
  editor.value=''; studio.showModal();
  await update();
};
function close(){if(!pending&&guard())studio.close();}
studio.oncancel=e=>{e.preventDefault();close();};
studio.onclose=()=>{if(studio.open)return;nonce++;revoke();doc=null;dirty=false;refresh();};
$('wpClose').onclick=close;
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});
$('wpSave').onclick=async()=>{
  if(!doc||pending)return;
  const text=editor.value;
  const next=await api(route()).catch(err=>{info(err.message);return null;});
  if(!next||!studio.open||text!==editor.value)return;
  if(next.rev!==doc.rev){
    if(!confirm('保存期间有新截图或其他编辑，是否用当前正文覆盖最新版？请核对图片编号。'))return;
    doc.rev=next.rev;
  }
  await update({op:'save',text});
};
$('wpRegen').onclick=()=>{
  if(confirm('按真实记录重新生成正文，覆盖手动编辑并重试失败的截图？'))update({op:'regenerate'});
};
async function download(file){
  if(dirty)return info('请先保存正文再下载。');
  try{
    const result=await api(route()+'/'+file,null,true);
    const link=document.createElement('a');link.href=URL.createObjectURL(await result.blob());link.download=file;
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  }catch(err){info(err.message);}
}
$('wpMd').onclick=()=>download('WP.md');
$('wpZip').onclick=()=>download('WP.zip');
function picker(sid=null){
  if(dirty)return info('请先保存正文再管理截图。');
  replace=sid;$('wpFile').value='';$('wpFile').click();
}
$('wpUpload').onclick=()=>picker();
async function upload(file,sid){
  if(!file||pending||!doc)return;
  if(dirty)return info('请先保存正文再管理截图。');
  if(file.size>5*1024*1024||!['image/png','image/jpeg','image/webp'].includes(file.type))
    return info('请选择不超过 5 MiB 的 PNG、JPEG 或 WebP。');
  const n=nonce,stage=$('wpStage').value;
  const reader=new FileReader();
  reader.onload=()=>{if(n===nonce)update({op:sid?'replace':'upload',id:sid,stage,data:reader.result.split(',')[1]});};
  reader.onerror=()=>info('读取图片失败。');
  reader.readAsDataURL(file);
}
$('wpFile').onchange=e=>upload(e.target.files[0],replace);
studio.addEventListener('paste',e=>{
  const file=[...e.clipboardData.files].find(f=>f.type.startsWith('image/'));
  if(file){e.preventDefault();upload(file,null);}
});
$('wpPics').onclick=e=>{
  const act=e.target.closest('[data-wp]')?.dataset.wp;
  if(!act||!doc||pending)return;
  const sid=+e.target.closest('figure').dataset.id,index=doc.pics.findIndex(p=>p.id===sid),p=doc.pics[index];
  if(act==='zoom')return enlarge(p);
  if(act==='insert'){
    editor.setRangeText('\n!['+p.stage+']('+p.path+')\n\n*'+p.caption+'*\n',editor.selectionStart,editor.selectionEnd,'end');
    editor.focus();preview();return;
  }
  if(dirty)return info('请先保存正文再管理截图。');
  if(act==='replace')return picker(sid);
  if(act==='delete'){
    if(confirm('从本题 WP 中删除这张截图及其引用？'))update({op:'delete',id:sid});
    return;
  }
  const ids=doc.pics.map(p=>p.id),to=index+(act==='up'?-1:1);
  if(to<0||to>=ids.length)return;
  [ids[index],ids[to]]=[ids[to],ids[index]];
  update({op:'order',ids});
};
$('wpPreview').onclick=e=>{
  if(e.target.dataset.img)enlarge(doc.pics.find(p=>p.id===+e.target.dataset.img));
};
const canvas=$('wpCanvas'),ctx=canvas.getContext('2d');
function draw(rect=null){
  if(!photo)return;
  ctx.drawImage(photo.img,0,0);
  function box(r,mode){
    if(!r)return;
    const [x,y,x2,y2]=r;
    if(mode==='masks'){ctx.fillStyle='#080b12';ctx.fillRect(x,y,x2-x,y2-y);}
    else{ctx.lineWidth=3;ctx.strokeStyle=mode==='crop'?'#6ce0be':'#ff515f';ctx.strokeRect(x,y,x2-x,y2-y);}
  }
  box(geometry.highlight,'highlight');geometry.masks.forEach(r=>box(r,'masks'));box(geometry.crop,'crop');
  if(rect)box(rect,$('wpDraw').value);
}
async function enlarge(p){
  if(!p||!urls.has(p.sha))return;
  const img=new Image();img.src=urls.get(p.sha);
  await img.decode();
  photo={img,p};start=null;geometry={masks:[]};
  canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;
  $('zoomTitle').textContent=p.stage+' · '+canvas.width+' × '+canvas.height;
  $('wpZoomError').textContent='';
  draw();zoom.showModal();
}
function point(e){
  const b=canvas.getBoundingClientRect();
  return [Math.max(0,Math.min(canvas.width,Math.round((e.clientX-b.x)*canvas.width/b.width))),
          Math.max(0,Math.min(canvas.height,Math.round((e.clientY-b.y)*canvas.height/b.height)))];
}
function rectangle(e){
  const [x,y]=point(e);
  return [Math.min(start[0],x),Math.min(start[1],y),Math.max(start[0],x),Math.max(start[1],y)];
}
canvas.onpointerdown=e=>{start=point(e);canvas.setPointerCapture(e.pointerId);};
canvas.onpointermove=e=>{if(start)draw(rectangle(e));};
canvas.onpointercancel=()=>{start=null;draw();};
canvas.onpointerup=e=>{
  if(!start)return;
  const r=rectangle(e),mode=$('wpDraw').value;start=null;
  if(r[2]>r[0]&&r[3]>r[1]){
    if(mode==='masks')geometry.masks.push(r);else geometry[mode]=r;
  }
  draw();
};
$('wpReset').onclick=()=>{geometry={masks:[]};draw();};
$('wpDismiss').onclick=()=>zoom.close();
$('wpApply').onclick=async()=>{
  if(dirty){$('wpZoomError').textContent='请先保存正文。';return;}
  if(await update({op:'annotate',id:photo.p.id,geometry}))zoom.close();
  else $('wpZoomError').textContent=$('wpInfo').textContent;
};
function ask(q){
  promptTask=q;
  $('wpQuestion').textContent='#'+q.id+'　'+q.name;
  $('wpMissing').textContent='缺少关键截图　'+q.wp.missing.join('、');
  $('wpPromptError').textContent='';
  prompt.showModal();
}
prompt.oncancel=()=>{if(promptTask)deferred.add(promptTask.id);};
$('wpLater').onclick=()=>{deferred.add(promptTask.id);prompt.close();};
$('wpComplete').onclick=()=>window.openStudio(promptTask.id);
$('wpSkip').onclick=async()=>{
  if(!confirm('确认跳过本次缺少的截图？解题状态保持不变。'))return;
  try{await api('wp/'+promptTask.id,{op:'skip',rev:promptTask.wp.rev});prompt.close();await refresh();}
  catch(err){$('wpPromptError').textContent=err.message;}
};
const waiting=()=>state.tasks.filter(q=>q.wp?.verified&&q.wp.status==='待补图');
$('wpQueue').onclick=()=>{if(waiting().length)ask(waiting()[0]);};
window.wpTick=()=>{
  const list=waiting();
  $('wpQueue').hidden=!list.length;$('wpQueue').textContent='WP 待补图 '+list.length;
  if(prompt.open){
    const current=list.find(q=>q.id===promptTask.id);
    if(!current||current.wp.rev!==promptTask.wp.rev)prompt.close();
  }
  if(studio.open){
    const w=getTask(id)?.wp;
    if(doc&&w&&w.rev>doc.rev&&!dirty&&!pending&&!zoom.open)update();
    return;
  }
  const q=list.find(q=>!deferred.has(q.id));
  if(q&&!document.hidden&&!document.querySelector('dialog[open]'))ask(q);
};
})();

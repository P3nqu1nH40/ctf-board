// Edge sees only a private snapshot of a real board record. No external navigation.
import puppeteer from 'puppeteer-core';
import {readFile,writeFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const local = path => fileURLToPath(new URL(path, import.meta.url));
const html = await readFile(local('page.html'), 'utf8');
const input = JSON.parse(await readFile('records.json','utf8'));
const browser = await puppeteer.connect({ browserWSEndpoint:process.argv[2], protocolTimeout:18000 });
async function render(record, i) {
  const context = await browser.createBrowserContext();
  try {
    const page = await context.newPage();
    await page.setViewport({width:1150,height:900,deviceScaleFactor:1});
    const origin='http://127.0.0.1/evidence/'+i;
    await page.setRequestInterception(true);
    page.on('request',r=>r.url()===origin
      ? r.respond({status:200,contentType:'text/html; charset=utf-8',body:html})
      : r.abort());
    await page.goto(origin,{waitUntil:'domcontentloaded',timeout:10000});
    if(record.terminal) {
      await page.addStyleTag({path:local('node_modules/@xterm/xterm/css/xterm.css')});
      await page.addScriptTag({path:local('node_modules/@xterm/xterm/lib/xterm.js')});
    }
    const geometry=await page.evaluate(async r=>{
      const el=s=>document.querySelector(s);
      el('#tag').textContent=r.stage+'   /   '+r.qid;
      el('time').textContent=r.time;
      el('h1').textContent=r.title;
      el('#foot').textContent=r.source;
      const data=el('#data');
      if(r.terminal){
        data.style.whiteSpace='normal';
        const term=new Terminal({cols:96,rows:65,fontSize:17,lineHeight:1.35,
          fontFamily:'Consolas, "Microsoft Yahei", monospace',convertEol:true,
          disableStdin:true,scrollback:0,theme:{background:'#0c1320',foreground:'#dde8f6',cursor:'#0c1320'}});
        term.open(data);
        await new Promise(resolve=>term.write(r.text,resolve));
        term.resize(96,Math.min(65,Math.max(3,term.buffer.active.cursorY+1)));
        term.refresh(0,term.rows-1);
      }else {
        r.text.split('【已遮挡】').forEach((part,n)=>{
          if(n){const m=document.createElement('mark');m.textContent='████████';data.append(m);}
          data.append(document.createTextNode(part));
        });
      }
      if(r.picture){
        const photo=new Image();
        photo.alt="附件预览";
        photo.style.cssText='display:block;max-width:100%;max-height:680px;object-fit:contain;margin:14px auto 0';
        photo.src='data:image/png;base64,'+r.picture;
        await photo.decode();
        data.append(photo);
      }
      await document.fonts.ready;
      await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>setTimeout(done,100))));
      const box=n=>{const {left,top,right,bottom}=n.getBoundingClientRect();
        return [Math.floor(left),Math.floor(top),Math.ceil(right),Math.ceil(bottom)];};
      return {crop:box(el('article')),highlight:r.highlight?box(el('section')):null,
              masks:Array.from(document.querySelectorAll('mark'),box)};
    },record);
    if(geometry.crop[3]>4900)throw new Error('overflow');
    await page.screenshot({path:i+'.png',fullPage:true});
    await writeFile(i+'.json',JSON.stringify(geometry));
  }finally{await context.close();}
}
try{
  const results=await Promise.allSettled(input.map(render));
  if(results.some(r=>r.status==='rejected'))process.exitCode=1;
}finally{await browser.close();}

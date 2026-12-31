export function startNarrative(root){
// [日期, 来源ID, 主要新闻, 次要新闻, 可选的 {narratives, brief}]
const issues=[];
const $=id=>root.getElementById(id);
const svg=d=>'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+d+'"/></svg>';
function theme(t){
 document.documentElement.dataset.theme=t;
 $('theme').innerHTML=svg(t==='dark'?'M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5':'M21 14a9 9 0 0 1-11-11A9.2 9.2 0 1 0 21 14Z');
 try{localStorage.setItem('macro-theme',t)}catch{}
}
let saved;try{saved=localStorage.getItem('macro-theme')}catch{}
if(root===document)theme(saved==='light'?'light':'dark');
$('theme').onclick=()=>theme(document.documentElement.dataset.theme==='dark'?'light':'dark');
const returnsByDay={};
const prefKey='macro-terminal:priorities:v1',baseKey=prefKey+':base';
const endpoint='https://api.github.com/repos/kaiqijin2001/us-macro-dashboard/contents/docs/data/narratives.json';
let editing=false,busy=false,dirty=false,base='',lastRead=0;
let priorities=['加息预期','AI应用','资本开支'].map(name=>({name,note:''}));
const valid=xs=>Array.isArray(xs)&&xs.length===3&&xs.every(x=>typeof x?.name==='string'&&x.name.trim()&&typeof x.note==='string');
const equal=(a,b)=>valid(a)&&valid(b)&&a.every((x,i)=>x.name===b[i].name&&x.note===b[i].note);
function statusMsg(msg,warn=false){
 $('noteStatus').textContent=msg;
 $('noteStatus').style.color=warn?'var(--gold)':'';
}
try{
 const savedPrefs=JSON.parse(localStorage.getItem(prefKey));
 base=localStorage.getItem(baseKey)||'';
 if(valid(savedPrefs)){
  dirty=base?base!==JSON.stringify(savedPrefs):!equal(savedPrefs,priorities);
  priorities=savedPrefs;
 }
}catch{statusMsg('本地存储不可用',true)}
function persist(){
 try{
  localStorage.setItem(prefKey,JSON.stringify(priorities));
  localStorage.setItem(baseKey,base);
 }catch{statusMsg('本地存储不可用，请先复制备注',true)}
}
function savePriorities(){
 dirty=true;
 statusMsg('本地草稿 · 尚未公开',true);
 persist();
}
function adopt(data){
 priorities=data;base=JSON.stringify(data);dirty=false;
 statusMsg('已同步 · 公开可见');persist();drawPriorities();
}
async function getPublic(token){
 const headers={Accept:'application/vnd.github+json'};
 if(token)headers.Authorization='Bearer '+token;
 const res=await fetch(endpoint+'?ref=main',{headers,cache:'no-store',redirect:'error'});
 if(!res.ok)throw Error('读取失败 ('+res.status+')，请检查权限或稍后重试');
 const file=await res.json();
 const data=JSON.parse(new TextDecoder().decode(Uint8Array.from(atob(file.content),c=>c.charCodeAt(0))));
 if(!valid(data)||!file.sha)throw Error('公开主线格式异常');
 return {data,sha:file.sha};
}
async function sync(manual=false){
 if(busy||$('syncDialog').open)return;
 busy=true;lastRead=Date.now();
 try{
  const {data}=await getPublic();
  if($('syncDialog').open)return;
  if(equal(data,priorities)){
   base=JSON.stringify(data);dirty=false;statusMsg('已同步 · 公开可见');persist();return
  }
  if(dirty){
   if(!manual){statusMsg('本地草稿 · 尚未公开',true);return}
   if(!confirm('用 GitHub 公开版本替换本机未发布的草稿？'))return;
  }else if(!manual&&(editing||$('priorities').contains(root.activeElement)))return;
  adopt(data);
 }catch{
  statusMsg(dirty?'本地草稿 · 同步失败':'同步失败 · 显示缓存',true);
  if(!base&&!dirty)try{
   const data=await (await fetch('./data/narratives.json',{cache:'no-cache'})).json();
   if(valid(data)&&!dirty){adopt(data);statusMsg('公开快照 · 实时同步暂不可用',true)}
  }catch{}
 }finally{busy=false}
}
$('pull').onclick=()=>sync(true);
window.addEventListener('focus',()=>{if(Date.now()-lastRead>15000)sync()});
$('publish').onclick=()=>{
 $('preview').textContent=priorities.map((x,i)=>(i+1)+' · '+x.name+'\n'+(x.note||'（无备注）')).join('\n\n');
 $('syncError').textContent='';$('syncDialog').showModal();
};
$('cancelPublish').onclick=()=>$('syncDialog').close();
$('syncDialog').onclose=()=>{$('auth').value=''};
$('confirmPublish').onclick=async()=>{
 const token=$('auth').value.trim();$('auth').value='';
 if(!token||busy){$('syncError').textContent=busy?'正在同步，请稍后重试':'请填写令牌';return}
 busy=true;$('confirmPublish').disabled=true;$('cancelPublish').disabled=true;
 $('syncDialog').oncancel=e=>e.preventDefault();
 try{
  const {data,sha}=await getPublic(token);
  if(!equal(data,priorities)){
   if((!base||!equal(data,JSON.parse(base)))&&!confirm('公开版本与本地基准不同，请核对后决定是否覆盖。当前公开内容：\n'+data.map(x=>x.name+'：'+x.note).join('\n')))return;
   const bytes=new TextEncoder().encode(JSON.stringify(priorities,null,2)+'\n');
   let raw='';for(const byte of bytes)raw+=String.fromCharCode(byte);
   const res=await fetch(endpoint,{method:'PUT',redirect:'error',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
    body:JSON.stringify({branch:'main',sha,message:'Update public macro narratives',content:btoa(raw)})});
   if(!res.ok)throw Error(res.status===409?'其他设备刚刚更新，请重新核对后提交':'提交失败 ('+res.status+')，请检查仓库写入权限');
  }
  adopt(priorities);$('syncDialog').close();
 }catch(e){$('syncError').textContent=e.message||'发布失败，草稿已保留'}
 finally{busy=false;$('confirmPublish').disabled=false;$('cancelPublish').disabled=false;$('syncDialog').oncancel=null}
};
function drawPriorities(){
 $('priorities').replaceChildren();
 priorities.forEach((item,i)=>{
  const card=add($('priorities'),'article');card.className='priority';card.dataset.i=i;
  const head=add(card,'div');head.className='flex';
  add(head,'span','0'+(i+1)).className='rank';
  const title=add(head,'input');title.value=item.name;title.readOnly=!editing;
  title.setAttribute('aria-label','第'+(i+1)+'条主线');
  title.oninput=()=>{if(title.value.trim()){item.name=title.value.trim();savePriorities()}};
  title.onblur=()=>{title.value=item.name};
  if(editing)for(const step of [-1,1]){
   const move=add(head,'button',step<0?'↑':'↓');
   move.setAttribute('aria-label',(step<0?'上移':'下移')+item.name);
   const j=i+step;move.disabled=!priorities[j];
   move.onclick=()=>{[priorities[i],priorities[j]]=[priorities[j],priorities[i]];savePriorities();drawPriorities()};
  }
  const note=add(card,'textarea');note.rows=2;note.value=item.note;
  note.placeholder='添加备注…';note.setAttribute('aria-label',item.name+'备注');
  note.oninput=()=>{item.note=note.value;savePriorities()};
 });
}
$('manage').onclick=()=>{
 editing=!editing;
 $('manage').setAttribute('aria-pressed',editing);
 $('manage').textContent=editing?'完成':'调整主线';
 drawPriorities();
};
drawPriorities();
sync();
const iso=d=>d.toISOString().slice(0,10);
const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date());
const archive=new Map(issues.map(issue=>[issue[0],issue]));
let selected=today;
const lunar=new Intl.DateTimeFormat('zh-CN-u-ca-chinese',{month:'long',day:'numeric',timeZone:'UTC'});
function moon(d){
 const parts=lunar.formatToParts(d);
 const n=Number(parts.find(x=>x.type==='day')?.value);
 if(!n)return '';
 if(n===1)return parts.find(x=>x.type==='month').value+'初一';
 if(n%10===0)return ['','初十','二十','三十'][n/10];
 return ['初','十','廿'][Math.floor(n/10)]+'一二三四五六七八九'[n%10-1]
}
for(const w of '日一二三四五六')add($('week'),'span','周'+w);

const loaded=new Map();
async function loadMonth(month){
 if(!loaded.has(month))loaded.set(month,(async()=>{
  try{
   const res=await fetch('./data/breakfast/'+month+'.json',{cache:'no-cache'});
   if(res.status===404)return;
   if(!res.ok)throw Error(res.status);
   const rows=await res.json();
   for(const row of rows){
    const [day,id,major,minor]=row;
    if(!/^\d{4}-\d{2}-\d{2}$/.test(day)||!day.startsWith(month)||!Number.isInteger(id)||
       !Array.isArray(major)||!major.every(x=>Array.isArray(x)&&x.length===2&&x.every(t=>typeof t==='string'))||
       !Array.isArray(minor)||!minor.every(t=>typeof t==='string'))throw Error('Invalid breakfast');
    archive.set(day,row);
   }
   issues.splice(0,issues.length,...[...archive.values()].sort((a,b)=>a[0].localeCompare(b[0])));
  }catch(e){$('latest').textContent='部分早餐数据读取失败，请刷新重试';console.warn(e)}
 })());
 return loaded.get(month)
}
async function choose(date){
 selected=date;
 await Promise.all([0,-6,6].map(offset=>loadMonth(iso(new Date(Date.parse(date)+offset*86400000)).slice(0,7))));
 if(selected===date)render();
}
let weekly=true;
$('weekly').onclick=()=>{weekly=true;calendar()};
$('monthly').onclick=()=>{weekly=false;calendar()};
async function move(step){
 if(weekly)return choose(iso(new Date(Date.parse(selected)+step*7*86400000)));
 const d=new Date(selected);
 const first=new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+step,1));
 const key=iso(first).slice(0,7);
 await loadMonth(key);
 choose(issues.filter(x=>x[0].startsWith(key)).at(-1)?.[0]||iso(first))
}
$('prev').onclick=()=>move(-1);
$('next').onclick=()=>move(1);
$('today').onclick=()=>choose(today);
function centerSelected(){
 const sc=$('calScroll'),b=$('dates').querySelector('[aria-pressed=true]');
 if(!b)return;
 const x=b.getBoundingClientRect().left-sc.getBoundingClientRect().left;
 if(x<0||x+b.offsetWidth>sc.clientWidth)sc.scrollLeft+=x+(b.offsetWidth-sc.clientWidth)/2;
}
function calendar(){
 const d=new Date(selected),y=d.getUTCFullYear(),m=d.getUTCMonth();
 const start=weekly?d.getUTCDate()-d.getUTCDay():1-new Date(Date.UTC(y,m,1)).getUTCDay();
 const count=weekly?7:Math.ceil((1-start+new Date(Date.UTC(y,m+1,0)).getUTCDate())/7)*7;
 const first=iso(new Date(Date.UTC(y,m,start))),last=iso(new Date(Date.UTC(y,m,start+6)));
 $('month').textContent=weekly?first.slice(0,4)+' 年 '+first.slice(5).replace('-','/')+' – '+last.slice(5).replace('-','/'):y+' 年 '+(m+1)+' 月';
 $('prev').setAttribute('aria-label',weekly?'上一周':'上个月');
 $('next').setAttribute('aria-label',weekly?'下一周':'下个月');
 $('weekly').setAttribute('aria-pressed',weekly);
 $('monthly').setAttribute('aria-pressed',!weekly);
 const indices=['SPX','NDX','SOX'];
 const fmt=v=>Number.isFinite(v)?(v>0?'+':'')+v.toFixed(2)+'%':'—';
 const tone=v=>v>0?'up':v<0?'down':'pending';
 const closeDay=Object.keys(returnsByDay).filter(day=>day<=selected).sort().at(-1);
 const line=$('closeLine');line.replaceChildren();line.hidden=!weekly||!closeDay;
 if(!line.hidden){
  add(line,'small',(closeDay===selected?'当日收盘 · ':'截至所选日最近收盘 · ')+closeDay);
  indices.forEach((name,i)=>{
   const v=returnsByDay[closeDay][i];
   add(add(line,'span',name),'b',fmt(v)).className=tone(v);
  });
 }
 $('dates').classList.toggle('weekly',weekly);
 $('dates').replaceChildren();
 for(let i=0;i<count;i++){
  const dt=new Date(Date.UTC(y,m,start+i)),key=iso(dt);
  const b=add($('dates'),'button');b.dataset.date=key;
  if(!weekly&&dt.getUTCMonth()!==m)b.className='outside';
  if(key===today)b.setAttribute('aria-current','date');
  b.setAttribute('aria-pressed',key===selected);
  const top=add(b,'span');top.className='daytop';
  add(top,'small',moon(dt));
  if(archive.has(key))add(top,'i');
  add(top,'b',dt.getUTCDate());
  let label=key+(archive.has(key)?' 有早餐新闻':'');
  const tags=add(b,'span');tags.className='tags';
  const keywords=archive.get(key)?.[4]?.keywords;
  if(Array.isArray(keywords))for(const word of keywords.slice(0,3)){
   if(typeof word==='string'&&word.trim()){add(tags,'span',word);label+=' '+word}
  }
  if(returnsByDay[key]||(weekly&&i>0&&i<6))indices.forEach((name,j)=>{
   const v=returnsByDay[key]?.[j],pct=fmt(v);
   const q=add(b,'span');q.className='quote '+tone(v);
   add(q,'span',name);q.append(pct);label+=' '+name+pct;
  });
  b.title=label;b.setAttribute('aria-label',label);
  b.onclick=async()=>{await choose(key);$('newsbar').scrollIntoView({block:'start'})}
 }
 centerSelected();
}
function add(parent,tag,text){
 const el=document.createElement(tag);
 if(text)el.textContent=text;
 parent.append(el);
 return el
}
$('copy').onclick=async()=>{
 const title=$('date').textContent.split(' · ')[0]+' 交易室晨报';
 const text=[title,...Array.from($('body').children,p=>p.textContent)].join('\n\n');
 try{await navigator.clipboard.writeText(text);$('copy').textContent='已复制'}
 catch{window.getSelection().selectAllChildren($('body'));$('copy').textContent='已选中，请手动复制'}
};
function render(){
 calendar();
 $('date').textContent=selected.replace('-','年').replace('-','月')+'日 · 每日回顾';
 $('daily').hidden=true;$('report').hidden=true;
 for(const id of ['content','cards','body'])$(id).replaceChildren();
 renderFlowBanner();
 $('source').hidden=!archive.has(selected);
 if(!archive.has(selected)){
  $('source').removeAttribute('href');
  add($('content'),'p','这一天暂无早餐归档，选择带蓝点的日期查看新闻。').className='empty';
  return
 }
 const [,id,major,minor,detail]=archive.get(selected);
 $('daily').hidden=false;
 $('report').hidden=false;
 const themes=detail?.narratives;
 if(Array.isArray(themes)&&themes.length){
  themes.forEach(([name,analysis],i)=>{
   const card=add($('cards'),'article');card.className='card';card.dataset.i=i%3;
   const title=add(card,'div');title.className='topic';
   add(title,'span',String(i+1).padStart(2,'0')).className='num';
   title.append(name);
   add(card,'p',analysis).className='desc';
  });
 }else add($('cards'),'small','本期只归档了重要事件，尚无独立叙事。');
 const change=typeof detail?.marginal==='string'?detail.marginal.trim():'';
 $('delta').hidden=!change;
 $('changeText').textContent=change;
 const ago=n=>iso(new Date(Date.parse(selected)-n*86400000));
 const count=detail?.comparisonDays;
 $('windowLabel').textContent='对比 '+ago(7)+' 至 '+ago(1)+(Number.isInteger(count)?' · '+count+' 期归档':'');
 const brief=detail?.brief;
 const ready=Array.isArray(brief)&&brief.length===5&&brief.every(t=>typeof t==='string'&&t.trim());
 $('copy').hidden=!ready;
 $('copy').textContent='复制晨报';
 if(ready){
  brief.forEach((part,i)=>{
   const line=add($('body'),'p',(i+1)+'、');
   for(const bit of part.split(/(xx)/g)){
    if(bit==='xx')add(line,'span',bit).className='missing';
    else line.append(bit);
   }
  });
 }else add($('body'),'small','本期暂无五段式晨报。');

 $('source').href='https://wallstreetcn.com/articles/'+id;
 for(const [label,items] of [['主要新闻',major],['次要新闻',minor]]){
  const group=add($('content'),'section');group.className='news';
  add(add(group,'h3',label),'small',items.length+' 条');
  items.forEach((item,i)=>{
   const [title,impact]=Array.isArray(item)?item:[item];
   const row=add(group,'article');
   add(row,'small',String(i+1).padStart(2,'0'));
   const body=add(row,'div');
   add(body,'strong',title);
   if(impact)add(body,'p',impact);
  })
 }
}
const flowSessions=[];
const flowCats=[
 {key:'lo',code:'LO',name:'Long Onlys · 长线资金'},
 {key:'hf',code:'HF',name:'Hedge Funds · 对冲基金'},
 {key:'retail',code:'Retail',name:'Retailer · 散户资金'}
];
function renderSector(){
 const body=$('sectorBody');
 body.replaceChildren();
 const date=selected;
 $('sectorDate').value=date;
 $('sectorDate').max=today;
 $('sectorNext').disabled=date>=today;
 const report=archive.get(date)?.[4]?.sectors;
 if(!report||!Array.isArray(report.items)){
  add(body,'p',date+' 暂无板块研判。可选择其他日期或查看最近一期。').className='empty';return;
 }
 const start=iso(new Date(Date.parse(date)-6*86400000));
 add(body,'small',start+' 至 '+date+' · '+report.coverage+' 期早餐 · AI 分析，仅供研究参考');
 add(body,'p',report.summary);
 const colors={'买入':'var(--green)','减持':'var(--gold)','观察':'var(--blue)'};
 const items=report.items.filter(x=>x&&Object.hasOwn(colors,x.action)&&typeof x.name==='string');
 const grid=add(body,'div');grid.className='actions';
 for(const [key,color] of Object.entries(colors)){
  const group=add(grid,'div');group.style.setProperty('--tone',color);
  add(group,'b',key);add(group,'p',items.filter(x=>x.action===key).map(x=>x.name).join('、')||'暂无');
 }
 for(const x of items){
  const card=add(body,'article');card.className='pick';card.style.setProperty('--tone',colors[x.action]);
  const title=add(card,'h3');add(title,'span',x.action).className='call';
  add(title,'span',x.name);add(title,'small',[x.market,x.horizon,'证据强度 '+x.strength].join(' · '));
  const list=add(card,'dl');
  for(const [name,key] of [['事件与持续性','facts'],['市场影响','impact'],['主线关联','theme'],['验证与失效','risk']]){
   add(list,'dt',name);add(list,'dd',x[key]||'暂无');
  }
  for(const day of new Set(Array.isArray(x.sources)?x.sources:[])){
   const id=archive.get(day)?.[1];
   if(!Number.isInteger(id)||day<start||day>date)continue;
   const a=add(card,'a',day.slice(5).replace('-','/')+' 早餐 ↗');a.href='https://wallstreetcn.com/articles/'+id;a.target='_blank';a.rel='noopener';
  }
 }
}
async function sectorDay(d){
 if(!d||d>today)return;
 await choose(d);renderSector();
}
$('sectorDate').onchange=e=>sectorDay(e.target.value);
$('sectorPrev').onclick=()=>sectorDay(iso(new Date(Date.parse(selected)-86400000)));
$('sectorNext').onclick=()=>sectorDay(iso(new Date(Date.parse(selected)+86400000)));
$('sectorLatest').onclick=async()=>{
 let month=today.slice(0,7);
 while(month>='2026-12'){
  await loadMonth(month);
  const row=issues.filter(x=>x[0].startsWith(month)&&x[4]?.sectors).at(-1);
  if(row)return sectorDay(row[0]);
  month=iso(new Date(Date.parse(month+'-01')-86400000)).slice(0,7);
 }
 renderSector();
};
let activeView=location.hash==='#sectors'?'sectors':location.hash==='#flow'?'flow':'review';
let selectedFlowDate='';
let flowFilter='all';
function switchView(view,pushHash=true){
 activeView=['flow','sectors'].includes(view)?view:'review';
 $('tabSector').setAttribute('aria-selected',activeView==='sectors');
 $('sectorView').hidden=activeView!=='sectors';
 $('tabReview').setAttribute('aria-selected',activeView==='review');
 $('tabFlow').setAttribute('aria-selected',activeView==='flow');
 $('reviewView').hidden=activeView!=='review';
 $('flowView').hidden=activeView!=='flow';
 $('subnavHint').textContent=activeView==='flow'?'按美东交易日跟踪 LO / HF / Retail 三大主体资金流向':'每日早餐新闻、AI 叙事解读与交易室晨报';
 if(root===document&&pushHash)try{history.replaceState(null,'','#'+activeView)}catch{}
 if(activeView==='sectors'){
  $('subnavHint').textContent='基于近七日归档 · 方向、期限与失效条件';
  renderSector();
 }else if(activeView==='flow')renderFlow();
 else centerSelected();
}
$('tabReview').onclick=()=>switchView('review');
$('tabSector').onclick=()=>switchView('sectors');
$('tabFlow').onclick=()=>switchView('flow');
if(root===document)window.addEventListener('hashchange',()=>{
 if(location.hash==='#sectors')switchView('sectors',false);
 else if(location.hash==='#flow'&&activeView!=='flow')switchView('flow',false);
 else if(location.hash==='#review'&&activeView!=='review')switchView('review',false);
});
function makeStance(flowObj){
 const s=document.createElement('span');
 const code=flowObj?.stance||'no_data';
 s.className='stance '+code;
 s.textContent=flowObj?.stanceLabel||'无数据';
 return s;
}
function fmtPct(v){return Number.isFinite(v)?(v>0?'+':'')+v.toFixed(2)+'%':'—'}
function renderFlowBanner(){
 const box=$('flowBanner');
 box.replaceChildren();
 const match=flowSessions.find(x=>x.reportDate===selected||x.date===selected);
 box.hidden=!match;
 if(!match)return;
 const left=add(box,'div');left.className='flow-banner-items';
 add(left,'strong','当日资金流 Flow ('+match.date+')');
 for(const cat of flowCats){
  const wrap=add(left,'span');wrap.style.display='inline-flex';wrap.style.alignItems='center';wrap.style.gap='4px';
  add(wrap,'small',cat.code);
  wrap.append(makeStance(match.flows?.[cat.key]));
 }
 const btn=add(box,'button','查看 Flow 详情 →');btn.className='flow-jump';
 btn.onclick=()=>{selectedFlowDate=match.date;switchView('flow');$('flowView').scrollIntoView({block:'start'})};
}
function selectFlow(date){
 selectedFlowDate=date;
 renderFlow();
}
root.querySelectorAll('.flow-filter').forEach(btn=>{
 btn.onclick=()=>{
  flowFilter=btn.dataset.filter;
  root.querySelectorAll('.flow-filter').forEach(b=>b.setAttribute('aria-pressed',b===btn));
  renderFlow();
 };
});
$('flowPrev').onclick=()=>{
 const idx=flowSessions.findIndex(x=>x.date===selectedFlowDate);
 if(idx>=0&&idx<flowSessions.length-1)selectFlow(flowSessions[idx+1].date);
};
$('flowNext').onclick=()=>{
 const idx=flowSessions.findIndex(x=>x.date===selectedFlowDate);
 if(idx>0)selectFlow(flowSessions[idx-1].date);
};
$('flowCopy').onclick=async()=>{
 const cur=flowSessions.find(x=>x.date===selectedFlowDate);
 if(!cur)return;
 const idxLine=(cur.backdrop?.indices||[]).map(x=>x.name+' '+(x.chgText||fmtPct(x.chg))).join(' | ');
 const lines=[
  '【美股资金流 Flow 复盘 · '+cur.date+'】'+cur.title,
  idxLine?'盘面：'+idxLine:'',
  'LO（'+cur.flows.lo.stanceLabel+'）：'+cur.flows.lo.summary,
  'HF（'+cur.flows.hf.stanceLabel+'）：'+cur.flows.hf.summary,
  'Retail（'+cur.flows.retail.stanceLabel+'）：'+cur.flows.retail.summary,
  cur.takeaway?'核心结论：'+cur.takeaway:''
 ].filter(Boolean).join('\n\n');
 try{await navigator.clipboard.writeText(lines);$('flowCopy').textContent='已复制';setTimeout(()=>$('flowCopy').textContent='复制 Flow 摘要',1800)}
 catch{$('flowCopy').textContent='复制失败'}
};
function renderFlow(){
 const tbody=$('flowTableBody');
 tbody.replaceChildren();
 $('flowCards').replaceChildren();
 $('flowBackdrop').replaceChildren();
 $('flowHistory').replaceChildren();
 $('flowBottom').replaceChildren();
 if(!flowSessions.length){
  const tr=add(tbody,'tr');
  const td=add(tr,'td','暂无 Flow 资金流归档数据。');td.colSpan=7;td.className='empty';
  $('flowBackdropWrap').hidden=true;$('flowHistory').hidden=true;$('flowBottom').hidden=true;
  $('flowPrev').disabled=true;$('flowNext').disabled=true;
  return;
 }
 if(!selectedFlowDate||!flowSessions.some(x=>x.date===selectedFlowDate))selectedFlowDate=flowSessions[0].date;
 const curIdx=flowSessions.findIndex(x=>x.date===selectedFlowDate);
 const cur=flowSessions[curIdx];
 $('flowPrev').disabled=curIdx>=flowSessions.length-1;
 $('flowNext').disabled=curIdx<=0;
 for(const s of flowSessions){
  const tr=add(tbody,'tr');
  tr.setAttribute('aria-selected',s.date===selectedFlowDate);
  tr.onclick=()=>selectFlow(s.date);
  const dTd=add(tr,'td');dTd.className='flow-date-cell';
  add(dTd,'b',s.date);
  if(s.reportDate)add(dTd,'small','晨报 '+s.reportDate.slice(5));
  const idxTd=add(tr,'td');
  const spx=s.backdrop?.indices?.find(i=>i.name.includes('S&P'));
  const ndx=s.backdrop?.indices?.find(i=>i.name.includes('Nasdaq'));
  if(spx){const sp=add(idxTd,'div');add(sp,'small','SPX ');const b=add(sp,'b',fmtPct(spx.chg));b.className=spx.chg>0?'up':spx.chg<0?'down':''}
  if(ndx){const np=add(idxTd,'div');add(np,'small','NDX ');const b=add(np,'b',fmtPct(ndx.chg));b.className=ndx.chg>0?'up':ndx.chg<0?'down':''}
  for(const cat of flowCats){
   const td=add(tr,'td');
   td.append(makeStance(s.flows?.[cat.key]));
  }
  const techTd=add(tr,'td');
  if(s.gammaNote)add(techTd,'div',s.gammaNote).style.fontSize='12px';
  if(s.volumeNote)add(techTd,'small',s.volumeNote);
  const sumTd=add(tr,'td',s.title||'');sumTd.className='flow-takeaway-cell';
 }
 $('flowBackdropWrap').hidden=false;
 const head=add($('flowBackdrop'),'div');head.className='flow-head';
 const hLeft=add(head,'div');
 add(hLeft,'h3',cur.date+' · '+(cur.title||'隔夜资金流复盘'));
 const meta=add(hLeft,'div');meta.className='flow-meta';
 if(cur.coverage)add(meta,'span',cur.coverage);
 if(cur.volumeNote)add(meta,'span',cur.volumeNote).className='meta-chip';
 if(cur.gammaNote)add(meta,'span',cur.gammaNote).className='meta-chip';
 if(cur.backdrop?.summary)add($('flowBackdrop'),'p',cur.backdrop.summary).className='flow-summary';
 if(Array.isArray(cur.backdrop?.indices)&&cur.backdrop.indices.length){
  const strip=add($('flowBackdrop'),'div');strip.className='idx-strip';
  for(const item of cur.backdrop.indices){
   const pill=add(strip,'div');pill.className='idx-pill';
   add(pill,'span',item.name);
   if(item.close&&item.close!=='—')add(pill,'b',item.close);
   const chgEl=add(pill,'b',item.chgText||fmtPct(item.chg));
   if(Number.isFinite(item.chg))chgEl.className=item.chg>0?'up':item.chg<0?'down':'';
  }
 }
 const visibleCats=flowFilter==='all'?flowCats:flowCats.filter(c=>c.key===flowFilter);
 $('flowCards').classList.toggle('single',visibleCats.length===1);
 for(const cat of visibleCats){
  const data=cur.flows?.[cat.key]||{stance:'no_data',stanceLabel:'无数据',summary:'暂无该主体数据。',metrics:[],details:[]};
  const card=add($('flowCards'),'article');card.className='flow-card';card.dataset.cat=cat.key;
  const cHead=add(card,'div');cHead.className='flow-card-head';
  const cTitle=add(cHead,'div');cTitle.className='flow-cat';
  add(cTitle,'strong',cat.code);
  add(cTitle,'small',cat.name);
  cHead.append(makeStance(data));
  if(data.dataNote)add(card,'div',data.dataNote).className='flow-note';
  if(data.summary)add(card,'p',data.summary).className='flow-summary';
  if(Array.isArray(data.metrics)&&data.metrics.length){
   const kpis=add(card,'div');kpis.className='flow-kpis';
   for(const m of data.metrics){
    const k=add(kpis,'div');k.className='flow-kpi';
    add(k,'span',m.label);
    const val=add(k,'b',m.value);val.className=m.tone||'neutral';
   }
  }
  if(Array.isArray(data.details)&&data.details.length){
   const list=add(card,'div');list.className='flow-details';
   for(const d of data.details){
    const row=add(list,'div');row.className='flow-item';
    add(row,'strong',d.topic);
    row.append(d.text);
    if(Array.isArray(d.desks)&&d.desks.length){
     const desks=add(row,'span');desks.className='desks';
     for(const dk of d.desks)add(desks,'span',dk).className='desk';
    }
   }
  }
 }
 const hist=cur.historyAnalysis;
 $('flowHistory').hidden=!(hist&&hist.summary);
 if(hist&&hist.summary){
  $('flowHistory').style.borderLeft='3px solid var(--blue)';
  const hBar=add($('flowHistory'),'div');hBar.className='flex';hBar.style.justifyContent='space-between';hBar.style.flexWrap='wrap';
  add(hBar,'h4','历史对比与边际演变 · FLOW EVOLUTION');
  if(hist.window)add(hBar,'small',hist.window);
  add($('flowHistory'),'p',hist.summary);
  if(Array.isArray(hist.signals)&&hist.signals.length){
   const ul=add($('flowHistory'),'ul');ul.className='flow-list';
   for(const sg of hist.signals)add(ul,'li',sg);
  }
 }
 $('flowBottom').hidden=false;
 const leftPanel=add($('flowBottom'),'div');leftPanel.className='flow-panel';
 add(leftPanel,'h4','Net Takeaway · 核心结论');
 add(leftPanel,'p',cur.takeaway||'暂无核心结论。');
 if(cur.disagreements){
  const dis=add(leftPanel,'div');dis.className='disagree-box';
  add(dis,'h4','Where Desks Disagree · 卖方分歧');
  add(dis,'p',cur.disagreements).style.marginTop='8px';
 }
 const rightPanel=add($('flowBottom'),'div');rightPanel.className='flow-panel';
 if(Array.isArray(cur.technicals)&&cur.technicals.length){
  add(rightPanel,'h4','Technicals & Watch Ahead · 后续关键技术流');
  const ul=add(rightPanel,'ul');ul.className='flow-list';
  for(const t of cur.technicals)add(ul,'li',t);
 }
 if(Array.isArray(cur.backdrop?.catalysts)&&cur.backdrop.catalysts.length){
  const catWrap=add(rightPanel,'div');
  if(cur.technicals?.length)catWrap.style.cssText='border-top:1px solid var(--line);padding-top:12px';
  add(catWrap,'h4','Key Catalysts · 当日核心催化');
  const ul=add(catWrap,'ul');ul.className='flow-list';ul.style.marginTop='8px';
  for(const c of cur.backdrop.catalysts)add(ul,'li',c);
 }
}
async function loadFlows(){
 let months=[today.slice(0,7),'2026-12'];
 try{
  const idxRes=await fetch('./data/flow/index.json',{cache:'no-cache'});
  if(idxRes.ok){
   const idx=await idxRes.json();
   if(Array.isArray(idx.months)&&idx.months.length)months=idx.months;
  }
 }catch{}
 const uniqueMonths=[...new Set(months)];
 const byDate=new Map();
 await Promise.all(uniqueMonths.map(async m=>{
  try{
   const res=await fetch('./data/flow/'+m+'.json',{cache:'no-cache'});
   if(!res.ok)return;
   const rows=await res.json();
   if(Array.isArray(rows))for(const r of rows)if(r?.date)byDate.set(r.date,r);
  }catch{}
 }));
 flowSessions.splice(0,flowSessions.length,...[...byDate.values()].sort((a,b)=>b.date.localeCompare(a.date)));
 $('flowBadge').textContent=flowSessions.length?flowSessions[0].date.slice(5):'0';
 if(flowSessions.length&&!selectedFlowDate)selectedFlowDate=flowSessions[0].date;
}
async function init(){
 $('content').textContent='正在读取早餐…';
 const now=new Date(today);
 const prior=iso(new Date(Date.UTC(now.getUTCFullYear(),now.getUTCMonth(),0)));
 await Promise.all([loadMonth(today.slice(0,7)),loadMonth(prior.slice(0,7)),loadMonth('2026-12'),loadFlows(),
  fetch('./data/narrative_market.json',{cache:'no-cache'}).then(r=>r.json()).then(data=>{
   Object.assign(returnsByDay,data);
   $('asof').textContent='Yahoo Finance · 美东收盘日 · 截至 '+Object.keys(data).sort().at(-1);
  }).catch(()=>{$('asof').textContent='行情读取失败，请刷新重试'})]);
 selected=issues.at(-1)?.[0]||today;
 if(!$('latest').textContent)$('latest').textContent=issues.length?'最近一期 · '+selected:'暂无早餐归档';
 render();
 switchView(activeView,false);
}
init();
}

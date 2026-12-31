// calendar.json: [{date:"YYYY-MM-DD", time:"HH:mm", type:"macro"|"earnings", title, actual?, forecast?, previous?, note?}]. Times are Asia/Shanghai.
(()=>{
 const el=id=>document.getElementById(id);
 const day=86400000, iso=d=>d.toISOString().slice(0,10);
 const today=()=>new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date());
 const offset=(d,n)=>iso(new Date(Date.parse(d)+n*day));
 const short=d=>d.slice(5).replace('-','/');
 const names={macro:'经济数据',earnings:'公司财报'};
 let selected=today(),month=false,filter='all',items=[],status='正在读取日程…';
 const add=(root,tag,text)=>{
  const node=document.createElement(tag);
  node.textContent=text??'';root.append(node);return node;
 };
 function render(){
  const date=new Date(selected),y=date.getUTCFullYear(),m=date.getUTCMonth();
  const first=month?iso(new Date(Date.UTC(y,m,1))):selected;
  const start=offset(first,-new Date(first).getUTCDay());
  const count=month?Math.ceil((Date.UTC(y,m+1,1)-Date.parse(start))/(7*day))*7:7;
  const end=offset(start,count-1);
  el('ecRange').textContent=month?y+' 年 '+(m+1)+' 月':start.slice(0,4)+' 年 '+short(start)+' – '+(start.slice(0,4)===end.slice(0,4)?'':end.slice(0,4)+' 年 ')+short(end);
  el('ecWeek').setAttribute('aria-pressed',!month);
  el('ecMonth').setAttribute('aria-pressed',month);
  for(const b of el('ecFilters').children)b.setAttribute('aria-pressed',b.dataset.kind===filter);
  const grid=el('ecDays');grid.replaceChildren();grid.classList.toggle('month',month);
  for(const w of '日一二三四五六')add(grid,'span','周'+w);
  const list=d=>items.filter(e=>e.date===d&&(filter==='all'||e.type===filter));
  const now=today();
  for(let i=0;i<count;i++){
   const d=offset(start,i),events=list(d),btn=add(grid,'button');
   btn.dataset.date=d;
   if(month&&d.slice(0,7)!==selected.slice(0,7))btn.className='outside';
   if(d===now)btn.setAttribute('aria-current','date');
   btn.setAttribute('aria-pressed',selected===d);
   btn.setAttribute('aria-label',d+'，'+events.length+' 项日程');
   add(btn,'b',Number(d.slice(-2)));
   for(const e of events.slice(0,2)){
    const chip=add(btn,'span',(e.time?e.time+' ':'')+e.title);
    chip.className='ec-event';chip.dataset.kind=e.type;chip.title=chip.textContent;
   }
   if(events.length>2)add(btn,'small','+'+(events.length-2)).className='ec-note';
   btn.onclick=()=>{selected=d;render();grid.querySelector('[aria-pressed=true]').focus({preventScroll:true})};
  }
  const agenda=el('ecAgenda');agenda.replaceChildren();
  const events=list(selected);
  add(agenda,'strong',selected.replace('-','年').replace('-','月')+'日');
  add(agenda,'span',status||(events.length?events.length+' 项日程':'暂无'+(names[filter]||'日程'))).className='ec-note';
  for(const e of events){
   const row=add(agenda,'article');
   add(row,'span',names[e.type]).dataset.kind=e.type;
   add(row,'span',e.time||'时间待定');
   add(row,'strong',e.title);
   for(const [key,label] of [['actual','实际'],['forecast','预期'],['previous','前值'],['note','']]){
    if(e[key]!=null&&e[key]!=='')add(row,'span',label+' '+e[key]).className='ec-note';
   }
  }
 }
 function move(n){
  const d=new Date(selected);
  selected=month?iso(new Date(Date.UTC(d.getUTCFullYear(),d.getUTCMonth()+n,1))):offset(selected,7*n);
  render();
 }
 el('ecPrev').onclick=()=>move(-1);
 el('ecNext').onclick=()=>move(1);
 el('ecToday').onclick=()=>{selected=today();render()};
 el('ecMonth').onclick=()=>{month=true;render()};
 el('ecWeek').onclick=()=>{month=false;render()};
 for(const b of el('ecFilters').children)b.onclick=()=>{filter=b.dataset.kind;render()};
 render();
 fetch('./data/calendar.json',{cache:'no-cache'}).then(r=>{
  if(!r.ok)throw Error(r.status);return r.json();
 }).then(data=>{
  items=data.filter(e=>e&&Object.hasOwn(names,e.type)&&typeof e.title==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(e.date))
   .sort((a,b)=>String(a.time||'99').localeCompare(String(b.time||'99')));
  status='';
 }).catch(()=>{status='日程暂时无法加载，请刷新重试'}).finally(render);
})();

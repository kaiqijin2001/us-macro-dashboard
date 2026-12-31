// Overview derives its signals from the same dated records as the detail views.
const marketHome = (() => {
  const $ = id => document.getElementById(id);
  const day = 86400000, num = Number.isFinite;
  const recent = (date, limit) => {
    const age = Math.floor(Date.now()/day) - Date.parse(date)/day;
    return age >= 0 && age <= limit;
  };
  const sign = (v, precision=2) => num(v) ? (v>0?'+':'')+v.toFixed(precision) : '—';
  const pct = v => num(v) ? sign(v)+'%' : '—';
  const md = date => date?.slice(5).replace('-','/') || '—';
  const ink = level => ({red:'var(--rose)',yellow:'var(--gold)',green:'var(--aqua)',
    warning:'var(--gold)',bullish:'var(--aqua)',neutral:'var(--sky)',blue:'var(--sky)'})[level] || 'var(--muted)';
  const names = ['标普 500','纳斯达克 100','费城半导体'];
  const paints = ['var(--sky)','var(--aqua)','var(--lav)'];
  let period=20, attention=false, market=[], signals=[], cursor=null;
  function add(el, tag, text, cls) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (cls) node.className = cls;
    el.append(node);
    return node;
  }
  function action(root,cls,tab,anchor) {
    const b=add(root,'button',null,cls);
    b.type='button';
    b.onclick=()=>{
      switchTab(tab);
      if (anchor) requestAnimationFrame(() => $(anchor)?.scrollIntoView({block:'center'}));
    };
    return b;
  }
  function line(values, width, height, color) {
    const good=values.filter(num);
    if (good.length<2) return '<span></span>';
    const min=Math.min(...good), diff=Math.max(...good)-min;
    const points=values.map((v,i)=>num(v) ?
      (i && num(values[i-1])?'L':'M')+(i*width/(values.length-1)).toFixed(2)+' '+(diff?height-3-(height-6)*(v-min)/diff:height/2).toFixed(2):'').join(' ');
    return `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-hidden="true"><path d="${points}" stroke="${color}" fill="none" stroke-linejoin="round" vector-effect="non-scaling-stroke" stroke-width="1.7"/></svg>`;
  }

  // Use compounded daily close-to-close returns rather than mixing US and China calendars.
  function returns(rows) {
    return names.map((_,i)=>(rows.reduce((v,row)=>v*(1+row[1][i]/100),1)-1)*100);
  }
  function chart() {
    const root=$('ov-plot'), legend=$('ov-legend');
    const data=market.slice(-period-1), n=data.length-1;
    legend.replaceChildren();
    for(const b of $('ov-period').children) {
      const chosen=+b.dataset.days===period;
      b.classList.toggle('active',chosen);
      b.setAttribute('aria-pressed',chosen);
      b.disabled=market.length<=+b.dataset.days;
    }
    if (n<1) { root.textContent='暂无连续收盘数据'; return; }
    const points=data.map((_,i)=>returns(data.slice(1,i+1)));
    const vals=points.flat(), low=Math.min(...vals), high=Math.max(...vals);
    const w=Math.max(210,root.clientWidth-52), h=108;
    const x=i=>i*w/n+5, y=v=>10+h*(high-v)/(high-low || 1);
    const idx=cursor===null?n:Math.max(0,Math.min(n,cursor));
    let svg=`<svg viewBox="0 0 ${w+52} 142" role="img" aria-label="近 ${n} 个交易日累计表现">`;
    const label=(x,y,t,anchor='start')=>`<text x="${x}" y="${y}" fill="var(--muted)" text-anchor="${anchor}" font-size="11">${t}</text>`;
    const ticks=[high,(high+low)/2,low];
    if (high>0 && low<0 && Math.min(high,-low)>(high-low)*.15) ticks[1]=0;
    for (const v of new Set(ticks)) {
      svg+=`<path d="M5 ${y(v)}h${w}" stroke="var(--ov-line)" stroke-dasharray="${v===0?'0':'3 4'}"/>`;
      svg+=label(w+51,y(v)+4,v.toFixed(1)+'%','end');
    }
    for(const i of [0,Math.floor(n/2),n]) svg+=label(x(i),138,md(data[i][0]),i===0?'start':i===n?'end':'middle');
    if (cursor!==null) svg+=`<path d="M${x(idx)} 6V121" stroke="var(--muted)" stroke-dasharray="3 3"/>`;
    paints.forEach((color,j)=>{
      const path=points.map((row,i)=>(i?'L':'M')+x(i).toFixed(1)+' '+y(row[j]).toFixed(1)).join(' ');
      svg+=`<path d="${path}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/><circle cx="${x(idx)}" cy="${y(points[idx][j])}" r="3.2" fill="${color}"/>`;
      add(legend,'span',['SPX','NDX','SOX'][j]+' '+pct(points[idx][j])).style.color=color;
    });
    root.innerHTML=svg+'</svg>';
    root.previousElementSibling.querySelector('h3').textContent=cursor===null?'指数累计表现':'累计至 '+data[idx][0];
  }
  $('ov-period').onclick=e=>{
    if(!e.target.dataset.days) return;
    period=Number(e.target.dataset.days); cursor=null; chart();
  };
  const plot=$('ov-plot');
  plot.onpointermove=e=>{
    const n=Math.min(period,market.length-1);
    cursor=Math.round((e.clientX-plot.getBoundingClientRect().left-5)*n/Math.max(1,plot.clientWidth-52));
    chart();
  };
  plot.onpointerleave=plot.onblur=()=>{cursor=null;chart();};
  plot.onkeydown=e=>{
    if(!['ArrowLeft','ArrowRight','Escape'].includes(e.key))return;
    e.preventDefault();
    const n=Math.min(period,market.length-1);
    cursor=e.key==='Escape'?null:Math.max(0,Math.min(n,(cursor??n)+(e.key==='ArrowLeft'?-1:1)));
    chart();
  };
  new ResizeObserver(()=>{if(plot.clientWidth)chart();}).observe(plot);

  function board() {
    const grid=$('overview-grid');
    grid.replaceChildren();
    for(const s of signals) {
      if(attention && ['neutral','blue','green','bullish'].includes(s.level)) continue;
      const row=action(grid,'ov-item',s.tab,s.anchor);
      row.setAttribute('aria-label', [s.title,s.caption,s.value,s.label,s.date,'查看详情'].join(' · '));
      row.style.setProperty('--ink',ink(s.level));
      const title=add(row,'span');
      add(title,'b',s.title);
      add(title,'small',s.caption);
      row.insertAdjacentHTML('beforeend',line(s.values.slice(-24),106,30,ink(s.level)));
      const metric=add(row,'span',null,'ov-metric');
      add(metric,'b',s.value);
      add(metric,'small',s.date || '无观测日期');
      add(row,'span',s.label,'ov-flag');
      add(row,'i','›');
    }
    if (!grid.childElementCount) add(grid,'div',signals.length?'暂无需关注的信号':'暂未取得模块数据','ov-empty');
  }
  $('ov-filter').onclick=e=>{
    if (!e.target.dataset.filter) return;
    attention=e.target.dataset.filter==='attention';
    for(const b of $('ov-filter').children) {
      b.classList.toggle('active',b===e.target);
      b.setAttribute('aria-pressed',b===e.target);
    }
    board();
  };
  function events(items) {
    const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date());
    const selected=items.filter(e=>e.date===today).sort((a,b)=>(b.star||0)-(a.star||0));
    const event=selected.find(e=>e.time && Date.parse(today+'T'+e.time+':00+08:00')>Date.now()) || selected[0];
    const root=$('ov-event');
    root.replaceChildren();root.hidden=false;
    add(root,'b',event?'今日财经日历':'财经日历');
    if (event) {
      add(root,'strong',[event.time,event.title].filter(Boolean).join('  '));
      add(root,'small',[['实际',event.actual],['预期',event.forecast],['前值',event.previous]]
        .filter(([,v])=>v!=null&&v!=='').map(([k,v])=>k+' '+v).concat('北京时间').join(' · '));
    }
    add(root,'span',selected.length?'查看今日 '+selected.length+' 项日程 ↓':'查看全部日程 ↓');
    root.onclick=()=>{$('ecToday').click();$('ecFilters').firstElementChild.click();$('econCal').scrollIntoView({block:'start'});};
  }

  function render(s) {
    const liq=s.liq, eps=s.eps, cap=s.aiCapex, cn=s.ashare;
    const k=liq?.kpis||{}, ek=eps?.kpis||{}, ck=cap?.kpis||{}, ak=cn?.kpis||{};
    const obs=liq?.observations||{}, g=liq?.gamma_weather;
    const cds=s.aiRisk ? cdsView(s.aiRisk) : null;
    const ls=liq ? liquidityStatus(liq) : null;
    const good=(key,v)=>num(v)&&recent(obs[key]?.date,obs[key]?.max_age);
    const epsOK=recent(eps?.latest_eps_date,14), capOK=recent(cap?.latest_date,14);
    const gammaOK=recent(g?.date,5), cnOK=recent(cn?.latest_date,5);
    market=Object.entries(s.market||{}).filter(([date,v])=>/^\d{4}-\d\d-\d\d$/.test(date)&&Array.isArray(v)&&v.length===3&&v.every(num)).sort(([a],[b])=>a.localeCompare(b));
    const [close,ret]=market.at(-1)||[], usOK=recent(close,5);
    $('ov-close').textContent=close?'美股收盘 · '+close+(usOK?'':' · 待更新'):'暂无收盘数据';
    const tape=$('ov-tape'); tape.replaceChildren();
    if(ret) names.forEach((name,i)=>{
      const box=add(tape,'div');add(box,'span',name);
      add(box,'b',pct(ret[i])).style.color=ink(!usOK || ret[i]===0?'unknown':ret[i]>0?'green':'red');
    });
    if(market.length<=period && market.length>5) period=market.length>20?20:5;
    chart();
    const sp=ek.spx_27_1m, so=ek.sox_27_1m;
    let title=usOK ? (ret.every(v=>v<0)?'美股三大指数同步回落':ret.every(v=>v>0)?'美股三大指数同步走高':'美股三大指数表现分化') : '市场信号概览';
    let deck=usOK?'标普 500 '+pct(ret[0])+'，费城半导体 '+pct(ret[2])+'。':'';
    if(epsOK && num(sp) && num(so) && sp*so<0) {
      title=sp<0?'大盘盈利下修，半导体上修':'大盘盈利上修，半导体下修';
      deck='近一个月，标普 2027 年每股盈利预期'+(sp<0?'下调':'上调')+Math.abs(sp).toFixed(2)+'%，半导体'+(so<0?'下调':'上调')+Math.abs(so).toFixed(2)+'%。';
    }
    if(good('sofr_iorb_bp',k.sofr_iorb_bp)&&k.sofr_iorb_bp>5) deck+='回购利差为 '+sign(k.sofr_iorb_bp,1)+' bp，高于 5 bp 观察线。';
    $('ov-headline').textContent=title;
    $('ov-deck').textContent=deck;
    signals=[];
    function signal(key,tab,title,caption,value,date,values,rating,fresh,anchor) {
      const ok=fresh && rating?.label;
      signals.push({key,tab,title,caption,value,date,values:values||[],level:ok?rating.level:'unknown',
        label:!ok?'待核验':rating.level==='unknown'?'暂停评级':rating.label,anchor});
    }
    if(liq) signal('liquidity','liquidity','宏观流动性','净流动性 · 4周 '+pct(k.net_liq_4w_pct),
      num(k.net_liq_t)?'$'+k.net_liq_t.toFixed(3)+'T':'—',obs.net_liq_t?.date,
      liq.series.net_liq_t?.filter((v,i)=>liq.series.dates[i]===liq.series.weekly_dates?.[i]),ls.regime,good('net_liq_t',k.net_liq_t));
    for(const [key,title] of [['SPX','标普盈利'],['SOX','半导体盈利']]) {
      if(!eps) continue;
      const col=key.toLowerCase()+'_27';
      signal(key,'earnings',title,key+' 2027E · 近1月',pct(ek[col+'_1m']),eps.latest_eps_date,
        eps.series[col]?.filter((_,i)=>eps.series.dates[i]<=eps.latest_eps_date),eps.regime.indices?.[key],epsOK && num(ek[col+'_1m']),key==='SOX'?'chart-eps-sox':'chart-eps-spx');
    }
    if(cds) {
      const top=cds.active.slice().sort((a,b)=>b.latest_bp-a.latest_bp)[0];
      signal('ai_risk','ai_risk','AI 信用风险',top?'最高利差 · '+top.ticker+' · '+cds.active.length+'/'+cds.items.length+' 有效':'无有效报价',
        top?top.latest_bp.toFixed(1)+' bp':'—',top?.latest_date,top?.values,cds.regime,!!top);
    }
    if(cap) signal('ai_capex','ai_capex','资本开支','五家合计 · 2027E',num(ck.total_2027_b)?'$'+ck.total_2027_b.toFixed(1)+'B':'—',
      cap.latest_date,cap.consensus.series.TOTAL['2027'],cap.regime,capOK && num(ck.total_2027_b));
    if(liq) signal('gamma','liquidity','标普 Gamma','净 GEX · 百万美元/点',num(g?.net_gex_1pt_m)?sign(g.net_gex_1pt_m,1)+'M':'—',
      g?.date,liq.gamma_history?.map(x=>x.net_gex_1pt_m),{level:g?.level,label:g?.weather_zh?.split(' · ').at(-1)},gammaOK && num(g?.net_gex_1pt_m),'gex-weather-card');
    if(cn) signal('ashare','ashare','A 股量能',cn.session==='intraday'?'盘中累计成交额':'总成交额 · '+pct(ak.turnover_chg_1d_pct),
      num(ak.total_turnover_t)?ak.total_turnover_t.toFixed(2)+' 万亿':'—',cn.latest_date,cn.turnover.total,cn.regime,cnOK&&num(ak.total_turnover_t));
    board();

    const changes=$('ov-changes'), splits=$('ov-divergences');
    changes.replaceChildren();splits.replaceChildren();
    function story(parent,tag,title,detail,tab,level='neutral',anchor) {
      const b=action(parent,'ov-story',tab,anchor);
      b.style.setProperty('--ink',ink(level));
      const body=add(b,'span');
      add(body,'em',tag);add(body,'b',title);add(body,'small',detail);add(b,'i','›');
    }
    if(usOK && s.overview?.history?.at(-1)?.close===close) {
      for(const c of s.overview.changes || []) {
        const row=signals.find(r=>r.key===c.key);
        if (!row || row.level!==c.after.level || row.label!==c.after.label) continue;
        const severity={green:0,bullish:0,neutral:0,yellow:1,warning:1,red:2};
        const delta=severity[c.after.level]-severity[c.before.level];
        story(changes,delta>0?'风险上升':delta<0?'风险缓和':'状态变化',row.title,c.before.label+' → '+c.after.label,row.tab,row.level);
      }
    }
    const prev=liq?.gamma_history?.find(x=>x.date===market.at(-2)?.[0]);
    if(usOK && gammaOK && g.date===close && num(prev?.net_gex_1pt_m) && num(g.net_gex_1pt_m)) {
      const a=prev.net_gex_1pt_m,b=g.net_gex_1pt_m;
      if(a!==b) story(changes,md(close),a*b<0?'标普净 Gamma '+(b<0?'由正转负':'由负转正'):'标普净 Gamma 更新',
        sign(a,1)+'M → '+sign(b,1)+'M 美元/点（估算）','liquidity',b<0?'yellow':'neutral','gex-weather-card');
    }
    if(usOK && ret[2]!==ret[0]) story(changes,md(close),'半导体'+(ret[2]>ret[0]?'跑赢':'跑输')+'标普 '+Math.abs(ret[2]-ret[0]).toFixed(2)+' 个百分点',
      '当日 · SOX '+pct(ret[2])+'，SPX '+pct(ret[0]),'earnings');
    if(cnOK && cn.session!=='intraday' && num(ak.turnover_chg_1d_pct) && ak.turnover_chg_1d_pct!==0)
      story(changes,md(cn.latest_date),'A 股成交额'+(ak.turnover_chg_1d_pct>0?'增加':'减少')+' '+Math.abs(ak.turnover_chg_1d_pct).toFixed(2)+'%',
        '较前一交易日 · 上证指数 '+pct(ak.sse_chg_1d),'ashare');
    if(good('net_liq_t',k.net_liq_4w_pct)&&good('sofr_iorb_bp',k.sofr_iorb_bp)&&k.net_liq_4w_pct>0&&k.sofr_iorb_bp>5)
      story(splits,'资金','净流动性回升，短端仍偏紧','净流动性四周 '+pct(k.net_liq_4w_pct)+'（'+md(obs.net_liq_t.date)+'），SOFR − IORB '+sign(k.sofr_iorb_bp,1)+' bp（'+md(obs.sofr_iorb_bp.date)+'）','liquidity','yellow');
    if (good('net_liq_t',k.net_liq_4w_pct) && num(k.gap_pp)) {
      const spx4w=k.net_liq_4w_pct+k.gap_pp;
      if (spx4w*k.net_liq_4w_pct<0) story(splits,'资金',spx4w>0?'标普上涨，净流动性下降':'净流动性回升，标普下跌',
        '截至 '+md(obs.net_liq_t.date)+' 的四周 · 标普 '+pct(spx4w)+'，净流动性 '+pct(k.net_liq_4w_pct),'liquidity','yellow','chart-main');
    }
    if(epsOK && market.length) {
      const end=eps.latest_eps_date;
      const base=new Date(Date.parse(end)-30*day).toISOString().slice(0,10);
      const start=eps.series.dates.filter(d=>d<=base).at(-1);
      const rows=market.filter(([d])=>d>start && d<=end);
      if (start && market[0][0]<=start && rows.length>=15 && Date.parse(end)-Date.parse(rows.at(-1)[0])<=4*day) {
        const performance=returns(rows);
        for(const [i,key,revision] of [[0,'标普',sp],[2,'半导体',so]]) {
          const move=performance[i];
          if(num(revision)&&move*revision<0) story(splits,'估值',key+(move>0?'指数上涨，盈利下修':'指数下跌，盈利上修'),
            md(start)+'–'+md(end)+' · 指数 '+pct(move)+'，2027E EPS '+pct(revision),'earnings','yellow');
        }
      }
    }
    if (capOK && cds) {
      const series=cap.consensus.series;
      for(const x of cds.active) {
        const a=series[x.ticker]?.['2027'];
        if (!a || !num(a.at(-1)) || !(a.at(-5)>0) || x.chg_30d<25 || !num(x.chg_30d)) continue;
        if (a.at(-1)>a.at(-5)) story(splits,'信用',x.ticker+' 开支上修，信用利差走阔',
          '2027E 四周 '+pct((a.at(-1)/a.at(-5)-1)*100)+'，CDS 30 天 '+sign(x.chg_30d,1)+' bp','ai_risk','yellow');
      }
    }
    const near=ck.near_4w_avg_pct, far=ck.far_4w_avg_pct;
    if(capOK&&num(near)&&num(far)&&near*far<0) story(splits,'投资','资本开支'+(near>0?'近强远弱':'近弱远强'),
      '四周修正均值 · 27–28E '+pct(near)+'，29–31E '+pct(far),'ai_capex','yellow');
    for(const block of [changes,splits]) if(!block.childElementCount)
      add(block,'div',block===changes?'暂无可比较的新变化':'当前有效数据未触发背离','ov-empty');
  }
  return {render,events};
})();

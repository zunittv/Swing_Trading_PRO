/* Swing Score Pro · hosted trading desk. Local state uses the existing V33 key. */
const Hosted=(()=>{
  const pages=["desk","watch","saved","tools","pair","opening","cloud"];
  const current=()=>document.querySelector("section.page.active")?.id.slice(5);
  const tfList=["1m","5m","15m","30m","1h"];
  const up="#46d5ae",down="#ff808d",ink="#deeeff",muted="#91a7c2",sky="#76c5ff";
  const numeric=x=>x!==null && x!=="" && Number.isFinite(+x);
  const f=(x,n=2)=>numeric(x)?Number(x).toLocaleString("en-US",{maximumFractionDigits:n,minimumFractionDigits:n}):"—";
  const px=x=>!numeric(x)?"—":Number(x).toLocaleString("en-US",{maximumFractionDigits:Math.abs(x)<1?8:Math.abs(x)<200?4:2,minimumFractionDigits:2});
  const tc=t=>new Date(t).toLocaleString(undefined,{month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"});
  const utc=t=>new Date(t*1000).toISOString().slice(11,16);
  const sym=s=>{s=String(s||"").trim().toUpperCase().replaceAll(" ","");return ["XAU/USD","XAU-USD","GOLDUSD","GOLD/USD"].includes(s)?"XAUUSD":s};
  const isContract=s=>/^HL:[A-Z0-9._:-]{1,55}$/.test(s);
  const valid=s=>isContract(s)||/^[A-Z0-9^][A-Z0-9.^=_-]{0,23}$/.test(s)&&s!=="DEMO";
  const el=id=>document.getElementById(id);
  let snapshot, preview, selected=[], historical=[], active="Plays", loading=false, problem="",request=0;
  let timer, toastId, marketNames=[], hlRef={}, hlInFlight=false, books={}, stamp=0, serverAt=0, gen=0, feedError="";
  const regularPins=["xyz:SOXL","xyz:SOXS","xyz:GOLD"];
  const prefs=()=>state.hosted;
  const plan=()=>prefs().plan;
  function init(){
    const initial=sym(state.position?.ticker||state.product?.ticker||"ORCL");
    const start=valid(initial)?initial:"ORCL";
    const base={ticker:start,watch:[...new Set([start,"SOXL","SOXS","NVDA","XAUUSD"])],saved:[],
      tf:"5m",ema:false,volume:true,zones:false,guides:true,limit:72,
      plan:{risk:50,unit:1,entries:[15,30,50,70],capture:90,buffer:0.5,rr:1.5},
      perps:{enabled:false,follow:true,pins:regularPins}};
    if(!prefs()||typeof prefs()!=="object") state.hosted={};
    state.hosted=merge(base,prefs());
    if(!valid(prefs().ticker))prefs().ticker=start;
    if(!tfList.includes(prefs().tf))prefs().tf="5m";
    if(!Array.isArray(prefs().watch))prefs().watch=base.watch;
    prefs().watch=[...new Set(prefs().watch.filter(x=>typeof x==="string"&&valid(x)))];
    if(!Array.isArray(prefs().saved))prefs().saved=[];
    prefs().saved=prefs().saved.filter(x=>x && valid(x.ticker)&&[x.entry,x.target,x.stop].every(n=>numeric(n)&&n>0));
    if(!prefs().perps||!Array.isArray(prefs().perps.pins))prefs().perps=base.perps;
    if(!plan()||!Array.isArray(plan().entries))prefs().plan=base.plan;
  }
  function toast(text){
    el("toast").textContent=text;el("toast").hidden=false;clearTimeout(toastId);
    toastId=setTimeout(()=>el("toast").hidden=true,3100);
  }
  function modal(title,content){
    const d=el("sheet");
    d.innerHTML=`<div class="between sheet-title"><h2>${esc(title)}</h2><button data-do="close" aria-label="Close">×</button></div>${content}`;
    if(!d.open)d.showModal();
    d.scrollTop=0;
  }
  const act=(id,label,value="",cls="")=>`<button type="button" data-do="${id}" data-v="${esc(value)}" class="${cls}">${esc(label)}</button>`;
  const nav=(page,label)=>act("nav",label,page);
  const chip=(id,label,v,on)=>`<button data-do="${id}" data-v="${esc(v)}" aria-pressed="${on}">${esc(label)}</button>`;
  const tick=(id,label,on,val="1")=>`<label class="switch"><input type="checkbox" name="${id}" value="${esc(val)}" ${on?"checked":""}>${esc(label)}</label>`;
  const field65=(id,label,v,min,max,step=1)=>`<label>${esc(label)}<input name="${id}" type="number" required inputmode="decimal" value="${esc(v)}" min="${min}" max="${max}" step="${step}"></label>`;
  const ok=(label)=>`<div class="sheet-footer"><button class="primary full" type="submit">${label}</button></div>`;
  function table(names,rows){
    return `<div class="scroll"><table><thead><tr>${names.map(n=>`<th>${esc(n)}</th>`).join("")}</tr></thead><tbody>${rows.map(r=>"<tr>"+r.map(n=>`<td>${esc(n)}</td>`).join("")+"</tr>").join("")}</tbody></table></div>`;
  }
  function useSymbol(value){
    const t=sym(value);
    if(!valid(t))return false;
    if(prefs().ticker!==t){
      request++;loading=false;problem="";prefs().ticker=t;snapshot=null;selected=[];historical=[];active="Plays";resetFeed();
    }
    return true;
  }
  function setData(d){
    snapshot=d;historical=[];active="Plays";selected=[];
    for(const side of ["LONG","SHORT"])selected.push(...d.plays.filter(p=>p.direction===side).slice(0,2).map(p=>p.id));
  }
  async function analyze(t){
    if(!useSymbol(t)){toast("Choose a single market symbol.");return}
    const id=++request;const a=plan();loading=true;problem="";saveState();
    if(snapshot?.demo)snapshot=null;
    if(el("pickForm")&&el("sheet").open)el("sheet").close();
    showPage("desk");
    try{
      const d=await api("/api/desk",{method:"POST",body:JSON.stringify({ticker:prefs().ticker,entries:a.entries,capture:a.capture,buffer:a.buffer,rr:a.rr})});
      if(id!==request)return;
      if(el("pickForm")&&el("sheet").open)el("sheet").close();
      if(!d.plays?.length || !d.frames?.["1m"]?.length)throw new Error("No price history returned.");
      prefs().ticker=d.ticker;setData(d);saveState();
    }catch(e){
      if(id===request)problem=navigator.onLine?e.message:"Reconnect to refresh this chart.";
    }finally{
      if(id===request){loading=false;if(current()==="desk")renderDesk(true)}
    }
  }
  function volumeRows(d){
    let n={LONG:0,SHORT:0};
    return d.plays.map(p=>{
      const amount=Math.abs(p.entry-p.stop)*plan().unit;
      const units=amount>0?Math.floor(plan().risk/amount*100)/100:0;
      return {...p,lane:p.direction[0]+(++n[p.direction]),units,risk:amount*units};
    })
  }
  function rows(d){
    const now=volumeRows(d).filter(p=>selected.includes(p.id)).sort((a,b)=>a.direction.localeCompare(b.direction));
    const then=prefs().saved.filter(p=>p.ticker===d.ticker&&historical.includes(p.uid)).map((p,i)=>({...p,lane:"Q"+(i+1),historical:true}));
    return now.concat(then)
  }
  function gauge(name,value,color){
    return `<div><small>${name} score</small><b style="color:${color}">${f(value,1)}</b><i><em style="color:${color};width:${Math.max(0,Math.min(100,Number(value)||0))}%"></em></i></div>`;
  }
  // Keep one subscription alive across Desk repaints. Reset the observation
  // window on a ticker change, a page change or a hidden/backgrounded app.
  let volume;
  function pauseVolume(){volume?.follow(volume.symbol,false)}
  function openVolume(){
    if(current()!=="desk")showPage("desk");
    if(!volume)return;
    volume.box.open=true;
    window.scrollTo(0,0);
  }
  function attachVolume(t){
    if(!volume){
      const root=document.createElement("div");
      root.id="perp-volume";
      volume=new PerpVolume(root);
      volume.box.addEventListener("toggle",()=>{
        if(!volume.box.open&&location.hash==="#volume")history.replaceState(null,"",location.pathname+location.search);
      });
    }
    el("volumeSlot").append(volume.root);
    volume.follow(t,current()==="desk");
  }
  function renderDesk(keepEdit=false){
    const typed=el("tickerForm")?.querySelector("input");
    const pending=keepEdit&&typed&&sym(typed.value)!==prefs().ticker?typed.value:"";
    const t=prefs().ticker,d=snapshot, watch=prefs().watch.includes(t);
    const box=el("page-desk");
    box.innerHTML=`<form class="row65" id="tickerForm">
      <input class="symbol flex" name="ticker" aria-label="Ticker" list="symbols" value="${esc(t)}" maxlength="58" autocapitalize="characters" spellcheck="false" autocomplete="off" required>
      <datalist id="symbols">${prefs().watch.map(s=>`<option value="${esc(s)}">`).join("")}</datalist>
      <button type="button" data-do="star" aria-label="${watch?"Remove from":"Add to"} watchlist" class="${watch?"warn":""}" style="font-size:18px">${watch?"★":"☆"}</button>
      <button class="primary" type="submit" ${loading?"disabled":""}>${loading?"Loading…":"Analyze"}</button>${act("plan","Plan")}</form>
      <div class="open-shortcuts"><button data-bell="desk">Opening scenarios</button><button type="button" data-cloud="show">Watchlist opens</button><button data-bell="timing">News &amp; timing</button></div>
      <div id="volumeSlot"></div>
      <div id="tickerHint" hidden class="msg">Tap Analyze to load this ticker.</div>
      <div id="deskBody">${problem?`<div class="msg">${esc(problem)} ${d?"Previous snapshot shown below.":""} ${isContract(t)?"":nav("health","Data Health")}</div>`:""}
      ${t==="XAUUSD"&&(problem||loading)?act("openContract","Chart gold perpetual · xyz:GOLD","xyz:GOLD","full stack"):""}
      ${loading?'<p>Loading minute bars and comparing timeframes…</p>':""}
      ${d?summary(d):(!loading?'<div class="panel">Tap Analyze for price history. '+act("preview","Show example")+'</div>':"")}</div>`;
    attachVolume(d?.demo?"DEMO":t);
    const input=box.querySelector("input");
    input.onfocus=()=>input.select();
    input.oninput=()=>{
      const different=sym(input.value)!==t;
      const submitter=box.querySelector("button[type=submit]");submitter.disabled=loading&&!different;submitter.textContent=submitter.disabled?"Loading…":"Analyze";
      el("volumeSlot").hidden=different;
      volume.follow(d?.demo?"DEMO":t,!different&&current()==="desk");
      el("tickerHint").hidden=!different;el("deskBody").hidden=different;
      box.querySelector('[data-do=star]').disabled=different;
      box.querySelector('[data-do=plan]').disabled=different;
    };
    if(pending){input.value=pending;input.oninput()}
    if(d){
      details(d);
      paint(d);
    }
  }
  function summary(d){
    const rr=rows(d), page=prefs(),tf=page.tf;
    const label=d.demo?"Synthetic preview":tc(d.asof);
    const older=!d.demo && Date.now()-Date.parse(d.asof)>20*60000;
    const long=d.alignment.signal.replace("_CANDIDATE","");
    return `<div class="panel">
      ${isContract(d.ticker)?'<small class="warn">HYPERLIQUID · PERPETUAL CONTRACT</small>':""}
      <div class="between"><div class="price"><span>${esc(isContract(d.ticker)?d.ticker.slice(3):d.ticker)}</span> ${px(d.price)}</div>
       <div class="right"><b class="${d.demo||older?"warn":"muted"}" style="font-size:11px">${esc(label)}</b><small>${d.demo?"Analyze for market data":older?"Older snapshot · 1m":"1m close · snapshot"}</small></div></div>
      <div class="metrics">${gauge("Long",d.long,up)}${gauge("Short",d.short,down)}<div><small>Alignment</small><b class="${long==="WAIT"?"warn":long==="LONG"?"up":"down"}">${esc(long)}</b></div></div>
    </div>
    <div class="between candlebar"><div class="strip">${tfList.map(x=>chip("tf",x,x,tf===x)).join("")}</div>${act("layers","Layers")}</div>
    <div id="chart"></div>
    <div class="legend"><span>◆ Entry</span><span class="up">▲ Target</span><span class="down">× Stop</span><span>Time in UTC</span></div>
    <div class="compare">${act("choose","Compare plays")}<div class="picks">${rr.map(r=>`<span class="pill ${r.direction==="LONG"?"up":"down"}">${esc(r.lane)}</span>`).join("")}</div>
    ${!d.demo?act("save","Save"):""}</div>
    <div class="strip insights">${["Plays","Timeframes","Zones","Cascade","Strategies"].map(n=>chip("tab",n,n,active===n)).join("")}</div>
    <div id="insights"></div>
    <p>${esc(d.source)} · ${d.demo?"Example data only":esc(new Date(d.asof).toLocaleString())} · Scores are model readings out of 100. They do not predict a win rate.</p>
    ${isContract(d.ticker)?'<p>These levels apply to the perpetual contract. Check its unit value in Plan. Enter a stock or spot ticker for the other research tools.</p>':`<div class="tool-grid">${[["pressure","Volume pressure"],["gex","GEX & walls"],["inverse","Inverse chart"],["timeframes","Timeframes"]].map(([k,l])=>act("related",l,k)).join("")}</div>`}`
  }
  function details(d){
    const r=rows(d), t=el("insights");
    if(active==="Plays"){
      t.innerHTML=(r.length?table(["Play","Entry","Stop","Target","R:R","Units","Risk $","Status","Setup"],r.map(p=>[p.lane+" "+(p.direction==="LONG"?"↑":"↓"),px(p.entry),px(p.stop),px(p.target),f(p.rr)+"R",f(p.units),f(p.risk),p.historical?"Historical":p.eligible?"Aligned":p.confirmation?"Below minimum":"Waiting",p.style])):"<p>Tap Compare plays to choose a scenario.</p>")+
      `<p>15m range ${px(d.low)} – ${px(d.high)} · ATR ${px(d.atr)}<br>${esc(d.alignment.reason)}. Each play uses its own risk budget. Check the unit multiplier, fees and spread before using estimates.</p>`;
    }else if(active==="Timeframes"){
      t.innerHTML=table(["Interval","Long","Short","Pressure","POC","Signal"],d.coverage.map(v=>[v.timeframe,f(v.long,1),f(v.short,1),f(v.pressure_score,1),px(v.poc),v.signal?.replaceAll("_"," ")||"—"]))+"<p>A dash means that input was unavailable. POC is the modeled point of control.</p>";
    }else if(active==="Zones"){
      t.innerHTML=(d.zones.length?table(["Center","Votes","Model","Buy intervals","Sell intervals"],d.zones.map(z=>[px(z.price),z.timeframe_count,z.label,z.buy_timeframes||"—",z.sell_timeframes||"—"])):"<p>No zones with at least two distinct timeframes.</p>")+act("overlay",prefs().zones?"Hide zones on chart":"Show zones on chart","","full stack")+"<p>Nearby modeled pressure levels are grouped within 0.15% of the reference price. Amber indicates disagreement.</p>";
    }else if(active==="Cascade"){
      t.innerHTML="<h3>2R stage alignment</h3>"+(d.stages.length?table(["Path","Stage","Low","High","Intervals"],d.stages.map(x=>[x.start_branch,x.stage,px(x.zone_low),px(x.zone_high),x.timeframes])):"<p>No matching stages.</p>")+"<h3>Conversion overlap</h3>"+(d.conversions.length?table(["Path","Flow","Low","High","Intervals"],d.conversions.map(x=>[x.start_branch,x.conversion_flow,px(x.zone_low),px(x.zone_high),x.timeframes])):"<p>No overlapping conversions.</p>")+"<p>Four modeled stages from the last close. Matching levels across timeframes can occur at different times. Use Volume pressure below to set up a custom cascade.</p>";
    }else{
      t.innerHTML=table(["Strategy","Bias","Fit /100","Focus","Evidence"],d.strategies.map(x=>[x.Strategy,x.Bias,f(x["Fit /100"],1),x.Focus,x.Evidence]))+"<p>Fit uses this chart’s history. Insufficient pressure or technical data leaves the score blank. Swipe the table for evidence.</p>";
    }
  }


  function paint(d){
    const container=el("chart");if(!container || !d || current()!=="desk")return;
    const cfg=prefs(), chart=d.frames[cfg.tf]||[], candles=chart.slice(-cfg.limit), list=rows(d);
    if(!candles.length){container.textContent="No bars for this interval.";return}
    const W=Math.max(290,container.clientWidth),H=W>=560?365:288;
    const vol=cfg.volume&&candles.some(r=>r[5]>0), y0=21,y1=H-(vol?48:24);
    const values=candles.flatMap(r=>[r[2],r[3]]).concat(list.flatMap(x=>[x.entry,x.stop,x.target]),[d.price]);
    const lo=Math.min(...values), hi=Math.max(...values), pad=Math.max((hi-lo)*0.08,hi*0.00001,0.000001);
    const dec=hi-lo>1?2:hi-lo>.01?4:6;
    const l=Math.min(W*.34,f(hi+pad,dec).length*7.6+9),end=W-3,split=end-(list.length?Math.min(W*.45,Math.max(W*.25,list.length*25)):0);
    const pitch=(split-l-3)/candles.length,dx=i=>l+pitch*(i+.55);
    const dy=n=>y1-(n-lo+pad)/(hi-lo+2*pad)*(y1-y0);
    const line=(a,b,x,y,color,w=1,dash="")=>`<path d="M${a} ${b}L${x} ${y}" stroke="${color}" stroke-width="${w}" ${dash?'stroke-dasharray="'+dash+'"':""}/>`;
    const label=(x,y,s,color=muted,align="start",size=12)=>`<text x="${x}" y="${y}" font-size="${size}" fill="${color}" text-anchor="${align}">${esc(s)}</text>`;
    const rect=(x,y,w,h,c)=>`<rect x="${x}" y="${y}" width="${Math.max(0,w)}" height="${Math.max(.8,h)}" fill="${c}"/>`;
    let html=`<svg class="plot" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(d.ticker)} ${cfg.tf} candlesticks with ${list.length} play columns"><defs><clipPath id="prices"><rect x="${l}" y="${y0}" width="${split-l}" height="${y1-y0}"/></clipPath></defs>`;
    if(list.length)html+=rect(split,y0,end-split,y1-y0,"#112034");
    for(let i=0;i<5;i++){
      const y=y0+(y1-y0)*i/4, n=hi+pad-(hi-lo+2*pad)*i/4;
      html+=line(l,y,end,y,"#23344a");
      if(Math.abs(dy(d.price)-y)>17)html+=label(l-5,y+4,f(n,dec),muted,"end");
    }
    html+='<g clip-path="url(#prices)">';
    if(cfg.zones)for(const z of d.zones){
      const c=z.label.startsWith("BUY")?up:z.label.startsWith("SELL")?down:"#f4b759";
      html+=rect(l,dy(z.high)-1,split-l,Math.max(2,dy(z.low)-dy(z.high)+2),c+"2d")+line(l,dy(z.price),split,dy(z.price),c,1,"3 5");
    }
    if(cfg.guides)for(const p of list) html+=line(l,dy(p.entry),split,dy(p.entry),p.direction==="LONG"?"#2c7466":"#824150",.8,"2 4");
    candles.forEach((r,i)=>{
      const [,o,h,b,c]=r, color=c>=o?up:down,x=dx(i);
      html+=line(x,dy(h),x,dy(b),color,.85)+rect(x-pitch*.34,dy(Math.max(o,c)),pitch*.68,Math.abs(dy(o)-dy(c)),color);
    });
    if(cfg.ema)for(const period of [9,21]){
      let m=chart[0][4];const a=2/(period+1);
      const pts=chart.map(r=>m=r[4]*a+m*(1-a)).slice(-cfg.limit).map((v,i)=>dx(i)+","+dy(v)).join(" ");
      html+=`<polyline points="${pts}" fill="none" stroke="${period===9?sky:"#ffc96b"}" stroke-width="1.35"/>`;
    }
    html+="</g>";
    if(vol){
      const max=Math.max(...candles.map(r=>r[5]));
      candles.forEach((r,i)=>{const v=r[5]/max*22;if(v>0)html+=rect(dx(i)-pitch*.37,H-21-v,pitch*.74,v,r[4]>=r[1]?"#266959":"#813c53")});
    }
    const cols=split-l>300?5:split-l>165?3:2;
    for(let j=0;j<cols;j++){
      const i=Math.round((candles.length-1)*j/(cols-1));
      html+=label(dx(i),H-5,utc(candles[i][0]),muted,!j?"start":j===cols-1?"end":"middle");
    }
    html+=line(l,dy(d.price),end,dy(d.price),sky,1,"5 4");
    html+=rect(0,dy(d.price)-8,l-1,16,"#1f527b")+label(l-4,dy(d.price)+3.5,f(d.price,dec),ink,"end");
    const slot=(end-split)/Math.max(list.length,1);
    list.forEach((p,i)=>{
      const c=p.direction==="LONG"?up:down,x=split+(i+.5)*slot,b=slot*.34,y=dy(p.entry),s=dy(p.stop),t=dy(p.target);
      html+=label(x,14,p.lane,p.historical?"#cfafff":c,"middle",slot<19?10:12);
      html+=rect(x-b,Math.min(t,y),b*2,Math.abs(t-y),up+"35")+rect(x-b,Math.min(s,y),b*2,Math.abs(s-y),down+"38");
      html+=line(x-b,t,x+b,t,up,1.6)+line(x-b,s,x+b,s,down,1.6)+line(x-b,y,x+b,y,ink,1.7);
      html+=label(x,y+3.4,"◆",ink,"middle",9)
        +label(x,t+(t<y?-2:11),t<y?"▲":"▼",up,"middle",11)
        +label(x,s+(s<y?-2:11),"×",down,"middle",13);
    });
    container.innerHTML=html+`<g id="hair"></g></svg><div id="candleTip" class="hint" hidden></div>`+
      Charts.values(["Lane","Play","Side","Entry","Stop","Target"],list.map(r=>[r.lane,r.style,r.direction,r.entry,r.stop,r.target]),"Play levels")+
      Charts.values(["UTC","Open","High","Low","Close","Volume"],candles.map(([t,...r])=>[Charts.utc(t),...r]).reverse());
    const inspect=e=>{
      if(!e.target.closest("svg.plot"))return;
      const x=e.clientX-container.getBoundingClientRect().left;
      if(x>split&&list.length){
        const row=list[Math.max(0,Math.min(list.length-1,Math.floor((x-split)/slot)))];
        el("candleTip").textContent=`${row.lane} · ${row.style} · ${row.historical?"Saved levels":row.status||"Modeled"}`;
        el("hair").innerHTML="";
      }else{
        const i=Math.max(0,Math.min(candles.length-1,Math.floor((x-l)/pitch)));
        const [a,o,h,b,c]=candles[i];
        el("candleTip").textContent=`${new Date(a*1000).toISOString().slice(5,16).replace("T"," ")} UTC · O ${px(o)}  H ${px(h)}  L ${px(b)}  C ${px(c)}`;
        el("hair").innerHTML=line(dx(i),y0,dx(i),y1,"#c0d9eb",1,"2 2");
      }
      el("candleTip").hidden=false;
    };
    container.onpointerdown=inspect;
    container.onpointermove=e=>{if(e.buttons===1)inspect(e)};
  }
  function openPlan(){
    const p=plan();
    modal("Plan settings",`<form id="planForm"><p>Risk and unit value recalculate sizing on this phone. Changes to range structure require fresh analysis.</p>
     <div class="two">${field65("risk","Risk per play ($)",p.risk,1,1e7,.01)}${field65("unit","USD per point per unit",p.unit,.001,1e7,.001)}
     ${field65("rr","Minimum reward / risk",p.rr,.5,10,.25)}${field65("capture","Target capture (%)",p.capture,5,125)}
     ${field65("buffer","Stop buffer (15m ATR)",p.buffer,0,3,.25)}
     <label>Entry levels (%)<input name="entries" required value="${esc(p.entries.join(", "))}"></label></div>
     <p>Use up to six comma-separated whole percentages from 5 to 95. Risk applies independently to each setup. Estimates exclude fees and slippage.</p>
     <div id="planErr" class="down"></div>${ok("Apply plan")}</form>`)
  }
  function options(title){
    const d=snapshot, cfg=prefs(); if(!d)return;
    if(title==="layers"){
      modal("Chart layers",`<form id="layerForm">${tick("volume","Volume bars",cfg.volume)}${tick("ema","EMA 9 in blue and 21 in gold",cfg.ema)}
      ${tick("guides","Dotted entry guides",cfg.guides)}${tick("zones","Multi-timeframe pressure zones",cfg.zones)}
      <label>Bars shown<select name="limit">${[36,72,108,180].map(n=>`<option ${cfg.limit===n?"selected":""}>${n}</option>`).join("")}</select></label>
      <p>Trading gaps are compressed. Plays share the candle price scale. Tap a candle or a play column for details.</p>${ok("Apply layers")}</form>`);return;
    }
    const save=title==="save",all=volumeRows(d).filter(p=>!save||selected.includes(p.id));
    if(save&&!all.length){toast("Choose a current play first.");return}
    const saved=cfg.saved.filter(p=>p.ticker===d.ticker);
    modal(save?"Save research":"Compare plays",`<form id="pickForm" data-saving="${save}">
      <p>${save?"These levels and sizes stay fixed in Saved on this device.":"Show up to six plays, including up to four saved sets of levels."}</p>
      ${["LONG","SHORT"].map(side=>`<h3 class="${side==="LONG"?"up":"down"}">${side}</h3>${all.filter(p=>p.direction===side).map(p=>tick("play",p.lane+" · "+p.style+(p.entry_pct?" "+p.entry_pct+"%":"")+" · "+px(p.entry)+" · "+f(p.rr,1)+"R",selected.includes(p.id),p.id)).join("")}`).join("")}
      ${!save&&saved.length?"<h3>Saved levels · "+esc(d.ticker)+"</h3>"+saved.map(p=>tick("historical",p.direction+" · "+px(p.entry)+" · "+tc(p.savedAt),historical.includes(p.uid),p.uid)).join(""):""}
      <div class="sheet-footer"><p class="down" id="pickErr"></p><button class="primary full" type="submit">${save?"Save selected":"Apply selection"}</button></div></form>`);
  }
  function renderSaved(){
    const saved=prefs().saved;
    el("page-saved").innerHTML=`<div class="between"><h2>Saved plays</h2>${act("backup","Backup")}</div>
      <button class="full stack" data-bell="saved">Saved opens</button><p>Historical levels on this device. Compare loads a new chart and adds the saved play as Q1.</p>${!saved.length?'<div class="panel">Analyze a ticker on Desk and tap Save to keep the plays you want to revisit.</div>':""}
      ${saved.map((p,i)=>`<div class="panel"><div class="between"><b>${esc(p.ticker)} · <span class="${p.direction==="LONG"?"up":"down"}">${esc(p.direction)}</span></b><small>${esc(tc(p.savedAt))}</small></div>
      <small>${esc(p.style)} · ${f(p.rr)}R · ${f(p.units)} units · $${f(p.risk)} risk</small>
      <div class="metrics">${["entry","stop","target"].map(n=>`<div><small>${n.toUpperCase()}</small><b>${px(p[n])}</b></div>`).join("")}</div>
      <p>Chart as of ${esc(tc(p.asof))}</p><div class="between">${act("compareOld","Compare on Desk",i)}${act("remove","Remove",i,"down")}</div></div>`).join("")}`;
  }
  function renderTools(){
    const sections={
      "Research":[["cloud","Watchlist opens"],["opening","Opening scenarios"],["volume","Hyperliquid volume"],["home","Strategy center"],["momentum","Momentum"],["timeframes","Timeframes"],["macd","MACD Lab"],["pressure","Volume pressure"],["candle","Candle volume"],["bounce","Bounce ladder"],["inverse","Inverse chart"],["gex","GEX & walls"],["pair","SOXL / SOXS"]],
      "Planning":[["risk","Risk & positions"],["exit","Exit calculator"],["saved","Saved plays"]],
      "Device":[["health","Data Health"],["learn","Tool guide"],["settings","Settings"],["backup","Backup & restore"]]};
    el("page-tools").innerHTML='<h2>Tools</h2>'+Object.entries(sections).map(([title,links])=>`<h3>${title}</h3><div class="tool-grid">${links.map(([p,l])=>["backup","volume"].includes(p)?act(p,l):nav(p,l)).join("")}</div>`).join("")+`<div class="panel"><b>Hosted mobile · V67.2</b><p id="versionInfo">${esc(el("apiHealth").title)}</p>${act("installInfo","Install on Android")} ${act("checkUpdate","Check for update")}</div>`;
  }


  let watchEpoch=0, pairEpoch=0;
  async function renderWatch(){
    const symbols=prefs().watch,token=++watchEpoch, root=el("page-watch");
    root.innerHTML=`<div class="between"><h2>Watchlist</h2>${act("watchRefresh","Refresh")}</div><p>Tap a row to analyze. The star on Desk adds or removes a ticker.</p>
      <button type="button" data-cloud="show" class="full between stack"><b>Watchlist opens</b><span id="cloudHint">${esc(WatchOpens.statusText())}</span></button>
      <form class="row65" id="watchForm"><input aria-label="Add ticker" class="symbol flex" name="symbol" placeholder="Ticker" required maxlength="58"><button class="primary">Add</button></form>
      ${symbols.map((s,i)=>`<button class="watch go" data-do="watchOpen" data-v="${esc(s)}"><b>${esc(s)}</b><div class="right flex" id="watch-${i}">Checking…</div></button>`).join("")}`;
    let next=0;
    async function worker(){
      while(next<symbols.length&&token===watchEpoch&&current()==="watch"){
        const i=next++,s=symbols[i];let text="Unavailable";
        try{
          if(isContract(s)){
            if(!contractFor(s))await loadMarkets();
            const coin=contractFor(s);
            if(coin){
              const response=await api("/api/perps?coins="+encodeURIComponent(coin)), book=response.books[coin];
              if(book&&!book.error)text=`<b>${px(book.mid)}</b><small>Perp mid · ${utc(book.timestamp)} UTC</small>`;
            }
          }else{
          const q=await api("/api/quote/"+encodeURIComponent(s));
          text=`<b>${px(q.price)}</b><small>${q.fallback_close?"Last close · ":q.stale?"Stale · ":""}${esc(q.source||"Quote")} ${q.timestamp?"· "+esc(tc(q.timestamp)):""}</small>`;
          }
        }catch{}
        if(token===watchEpoch&&el("watch-"+i))el("watch-"+i).innerHTML=text;
      }
    }
    await Promise.all([worker(),worker()]);
  }
  async function renderPair(refresh=false){
    const token=++pairEpoch, box=el("page-pair");
    box.innerHTML=`<h2>SOXL / SOXS</h2><p>Compare the same 15-minute timestamps and see each ETF’s range and alignment.</p>
      ${act("pairLoad",refresh?"Comparing…":"Compare ETFs","","primary full")}
      <div id="pairOut"></div><div class="tool-grid stack">${["SOXL","SOXS"].map(t=>act("watchOpen","Analyze "+t,t)).join("")}</div>`;
    if(!refresh)return;
    box.querySelector("button").disabled=true;
    const pair=await Promise.all(["SOXL","SOXS"].map(t=>api("/api/desk",{method:"POST",body:JSON.stringify({ticker:t})}).catch(()=>null)));
    if(token!==pairEpoch)return;
    box.querySelector("button").disabled=false;
    box.querySelector("button").textContent="Compare ETFs";
    const [a,b]=pair,out=el("pairOut");
    if(!a||!b){out.innerHTML='<p>Both ETFs need price history. Try one individually below.</p>';return}
    const prices=new Map(b.frames["15m"].map(x=>[x[0],x[4]])), rows=a.frames["15m"].filter(x=>prices.has(x[0])).slice(-72);
    if(rows.length<2){out.textContent="No matching candle window.";return}
    const series=[rows.map(r=>r[4]),rows.map(r=>prices.get(r[0]))].map(ns=>ns.map(v=>100*(v/ns[0]-1)));
    const limit=Math.max(0.01,...series.flat().map(Math.abs)), y=x=>82-x/limit*62;
    out.innerHTML=`<div class="panel"><div class="between">${series.map((s,i)=>`<b class="${i?"down":"up"}">${pair[i].ticker} ${f(s.at(-1))}%</b>`).join("")}</div>
      <svg viewBox="0 0 340 156" role="img" aria-label="Relative returns over common candles"><path d="M0 82H340" stroke="#4b6681" stroke-dasharray="3 3"/>
      ${series.map((s,i)=>`<polyline points="${s.map((v,j)=>j*340/(s.length-1)+","+y(v)).join(" ")}" fill="none" stroke="${i?down:up}" stroke-dasharray="${i?"7 3":"none"}" stroke-width="2"/>`).join("")}</svg>
      <small>${esc(tc(rows[0][0]*1000))} – ${esc(tc(rows.at(-1)[0]*1000))} · Return from first shared close. SOXL solid, SOXS dashed.</small>
      ${Charts.values(["UTC","SOXL","SOXS","SOXL %","SOXS %"],rows.map((r,i)=>[Charts.utc(r[0]),r[4],prices.get(r[0]),f(series[0][i]),f(series[1][i])]).reverse())}</div>`+
      table(["ETF","Close","15m low","15m high","Long","Short"],pair.map(d=>[d.ticker,px(d.price),px(d.low),px(d.high),f(d.long,1),f(d.short,1)]));
  }
  const perps=()=>prefs().perps;
  function contractFor(t){
    if(isContract(t)){
      const val=t.slice(3);
      return [...marketNames,...perps().pins,...regularPins,...Object.values(hlRef)].find(x=>x.toUpperCase()===val)||"";
    }
    return hlRef[t]||({XAUUSD:"xyz:GOLD",SOXL:"xyz:SOXL",SOXS:"xyz:SOXS",ORCL:"xyz:ORCL",NVDA:"xyz:NVDA",SOFI:"para:SOFI"})[t]||
      (/-(USD|USDC|USDT)$/.test(t)&&marketNames.includes(t.split("-")[0])?t.split("-")[0]:"");
  }
  function following(){return perps().follow?contractFor(prefs().ticker):""}
  function coins(){return [...new Set([following(),...perps().pins].filter(Boolean))].slice(0,5)}
  function feedView(){
    const strip=el("perpStrip"),p=perps();
    el("hlOpen").classList.toggle("on",p.enabled);
    strip.hidden=!p.enabled;if(!p.enabled)return;
    const now=serverAt+(Date.now()-stamp)/1000;
    const cards=coins().map(coin=>{
      const q=books[coin],error=!navigator.onLine?"Offline":feedError||q?.error||(!q?"Connecting…":(now-q.timestamp>20||now-q.timestamp< -5)?"Stale feed":"");
      return `<button type="button" data-do="openContract" data-v="${esc(coin)}" aria-label="Chart ${esc(coin)} perpetual"><i>PERP · ${esc(coin)} ↗</i>${error?`<small>${esc(error)}</small>`:
       `<br><b>${px(q.mid)}</b> <small style="display:inline">${utc(q.timestamp)} UTC</small><small>Bid ${px(q.bid)} · Ask ${px(q.ask)}</small>`}</button>`;
    }).join("");
    const scroll=strip.firstElementChild?.scrollLeft||0;
    strip.innerHTML=`<div class="quote-strip">${cards||'<small>No matching contract. Tap Perps to pin one.</small>'}</div>`;
    strip.firstElementChild.scrollLeft=scroll;
  }
  async function loadMarkets(){
    try{
      const r=await api("/api/perps/markets");
      marketNames=r.markets;hlRef=r.references;
      if(perps().enabled)refreshFeed();
      if(el("perpList"))el("perpList").innerHTML=marketNames.map(n=>`<option value="${esc(n)}">`).join("");
      if(el("perpNote"))el("perpNote").textContent=marketNames.length+" public markets available.";
    }catch{if(el("perpNote"))el("perpNote").textContent="Directory unavailable. Existing pins still work."}
  }
  function perpSheet(){
    const p=perps();
    modal("Hyperliquid",`${act("volume","Open Hyperliquid volume","","full stack")}<form id="perpForm">
     ${tick("enabled","Show perpetual quotes",p.enabled)}${tick("follow","Follow the Desk ticker",p.follow)}
     <p>Public contract midpoints, separate from spot and stock prices. They can diverge when exchanges are closed. Charts use completed trades. Perpetual levels and saved plays stay separate from the underlying.</p>
     <h3>Pin up to four contracts</h3><div class="two">${[0,1,2,3].map(i=>`<label>Pin ${i+1}<input list="perpList" name="pin" autocomplete="off" placeholder="Optional" maxlength="55" value="${esc(p.pins[i]||"")}"></label>`).join("")}</div>
      <datalist id="perpList"></datalist><p id="perpNote">Checking active markets…</p>
      <p>Tap a quote to chart its perpetual contract separately. Swipe for more. Refreshes about every 5 seconds while open. Quotes older than 20 seconds are hidden. No wallet or key needed.</p><div id="perpErr" class="down"></div>${ok("Apply settings")}</form>`);
    loadMarkets();
  }
  async function refreshFeed(){
    if(document.hidden||hlInFlight||!perps().enabled||!navigator.onLine||!coins().length)return;
    const token=gen, names=coins();hlInFlight=true;
    try{
      const r=await api("/api/perps?coins="+encodeURIComponent(names.join(",")));
      if(token===gen){books=r.books;stamp=Date.now();serverAt=r.serverTime;feedError=""}
    }catch{if(token===gen)feedError="Feed unavailable"}
    finally{hlInFlight=false;feedView()}
  }
  function resetFeed(){gen++;books={};feedError="";feedView();refreshFeed()}
  function render(name){
    if(name==="desk")renderDesk();
    if(name==="watch")renderWatch();
    if(name==="saved")renderSaved();
    if(name==="tools")renderTools();
    if(name==="pair")renderPair();
    if(name==="cloud")WatchOpens.render();
    if(name==="opening")Opening.render(prefs().ticker,plan().rr);
  }
  function health(data){
    const bulb=el("apiHealth");
    bulb.classList.toggle("good",!!data?.ok);
    bulb.title=data?.ok?"Online · "+data.version:"Waiting for Render. Check your connection or retry shortly.";
    bulb.setAttribute("aria-label",bulb.title);
    if(el("versionInfo"))el("versionInfo").textContent=bulb.title;
    if(data?.ok&&data.version!=="67.2-render-volume")updateBanner();
  }
  function updateBanner(){
    const box=el("updateBox");
    box.hidden=false;box.innerHTML="A different release is available. "+act("reload","Reload");
  }
  function connect(){
    el("offlineFlag").hidden=navigator.onLine;
    if(!navigator.onLine){gen++;books={}}else{refreshFeed()}
    feedView();
  }
  async function start(){
    init();
    WatchOpens.reconnect();
    el("hlOpen").onclick=perpSheet;
    el("sheet").addEventListener("click",e=>{if(e.target===el("sheet")&&e.clientY<el("sheet").getBoundingClientRect().top)el("sheet").close()});
    document.addEventListener("click",handleClick);
    document.addEventListener("submit",submit);
    window.addEventListener("resize",()=>{if(snapshot&&current()==="desk")paint(snapshot)});
    window.addEventListener("offline",connect);window.addEventListener("online",connect);
    document.addEventListener("visibilitychange",()=>{if(!document.hidden)connect()});
    if("serviceWorker" in navigator){
      const hadController=!!navigator.serviceWorker.controller;
      navigator.serviceWorker.addEventListener("controllerchange",()=>{if(hadController)updateBanner()});
      navigator.serviceWorker.register("/service-worker.js",{updateViaCache:"none"}).then(r=>r.update()).catch(()=>{});
    }
    if(navigator.onLine)analyze(prefs().ticker);else showPage("desk");
    if(perps().enabled)loadMarkets();
    connect();setInterval(refreshFeed,5000);setInterval(()=>{if(!document.hidden&&perps().enabled)feedView()},1000);
    try{
      preview=await fetch("/assets/preview.json").then(r=>r.json());

    }catch{}
  }


  async function handleClick(e){
    const button=e.target.closest("[data-do]");
    if(!button)return;
    const {do:action,v}=button.dataset,c=prefs();
    switch(action){
      case "close":el("sheet").close();break;
      case "nav":if(v==="health")state.product.ticker=c.ticker;showPage(v);break;
      case "backup":state.ui=state.ui||{};state.ui.settings="Backup";showPage("settings");break;
      case "related":
        if(state[v]&&sym(state[v].ticker)!==c.ticker){
          state[v]={...state[v],ticker:c.ticker,manualPrice:0,priceMode:"Prefer live; manual fallback"};
          saveState();
        }
        showPage(v);break;
      case "star":
        if(c.watch.includes(c.ticker))c.watch=c.watch.filter(t=>t!==c.ticker);
        else if(c.watch.length<25)c.watch.unshift(c.ticker);
        else {toast("Your watchlist holds up to 25 tickers.");return}
        saveState();WatchOpens.changed();renderDesk();break;
      case "volume":el("sheet").close();showPage("desk");openVolume();break;
      case "openContract":await analyze("HL:"+v);break;
      case "watchOpen":await analyze(v);break;
      case "watchRefresh":renderWatch();break;
      case "pairLoad":if(!button.disabled)renderPair(true);break;
      case "preview":if(preview&&!loading){setData(preview);problem="";renderDesk()}else toast("Example unavailable.");break;
      case "plan":openPlan();break;
      case "save":case "choose":case "layers":options(action);break;
      case "tf":c.tf=v;saveState();renderDesk();break;
      case "overlay":c.zones=!c.zones;saveState();paint(snapshot);details(snapshot);break;
      case "tab":
        active=v;
        el("page-desk").querySelectorAll("[data-do=tab]").forEach(b=>b.setAttribute("aria-pressed",String(b===button)));
        details(snapshot);break;
      case "remove":
        if(confirm("Remove this saved play from this device?")){
          const [removed]=c.saved.splice(Number(v),1);
          historical=historical.filter(x=>x!==removed.uid);
          saveState();renderSaved();
        }
        break;
      case "compareOld":{
        const p=c.saved[Number(v)];await analyze(p.ticker);
        if(snapshot?.ticker===p.ticker&&!problem&&!snapshot.demo&&!loading&&current()==="desk"){historical=[p.uid];renderDesk()}
        break;
      }
      case "reload":location.reload();break;
      case "checkUpdate":
        try{
          const r=await navigator.serviceWorker.getRegistration();
          if(!r)throw new Error();
          await r.update();toast(r.installing||r.waiting?"Downloading update…":"Update check complete.");
        }catch{toast("Reconnect and reopen this page to check for updates.")}
        break;
      case "installInfo":
        modal("Install on Android",`<p>Open this site in Chrome on Android. Tap ⋮, then Add to Home screen and Install. If Chrome shows Create shortcut, you can use that instead.</p><p>Your PC can stay off. Use an internet connection for prices and analysis. Saved plays and settings stay on this device. Export them before clearing site data.</p>${deferredPrompt?act("install","Install app","","primary full"):""}`);break;
      case "install":el("sheet").close();el("installBtn").click();break;
    }
  }

  function submit(e){
    const id=e.target.id;
    if(!["tickerForm","watchForm","planForm","layerForm","pickForm","perpForm"].includes(id))return;
    e.preventDefault();
    const fd=new FormData(e.target),c=prefs(),close=()=>el("sheet").close();
    if(id==="tickerForm"){analyze(fd.get("ticker"));return}
    if(id==="watchForm"){
      const t=sym(fd.get("symbol"));
      if(!valid(t)){toast("Choose one market ticker.");return}
      if(c.watch.includes(t)){toast(t+" is already on your watchlist.");return}
      if(c.watch.length>=25){toast("Your watchlist holds up to 25 tickers.");return}
      c.watch.unshift(t);saveState();WatchOpens.changed();renderWatch();return;
    }
    if(id==="planForm"){
      const entries=fd.get("entries").split(",").map(x=>Number(x.trim())).sort((a,b)=>a-b);
      if(entries.length>6||new Set(entries).size!==entries.length||entries.some(n=>!Number.isInteger(n)||n<5||n>95)){
        el("planErr").textContent="Choose 1–6 different whole numbers between 5 and 95.";return;
      }
      const next={entries};
      for(const key of ["risk","unit","rr","capture","buffer"])next[key]=Number(fd.get(key));
      const refresh=["rr","capture","buffer","entries"].some(k=>JSON.stringify(next[k])!==JSON.stringify(plan()[k]));
      c.plan=next;saveState();WatchOpens.changed();close();
      if(refresh){snapshot=null;analyze(c.ticker)}else renderDesk();
      return;
    }
    if(id==="layerForm"){
      for(const key of ["ema","volume","guides","zones"])c[key]=fd.has(key);
      c.limit=Number(fd.get("limit"));saveState();close();renderDesk();return;
    }
    if(id==="pickForm"){
      const plays=fd.getAll("play"),old=fd.getAll("historical"),n=plays.length+old.length;
      if(n<1||n>6||old.length>4){el("pickErr").textContent="Select 1–6 plays with at most four saved plays.";return}
      if(e.target.dataset.saving==="true"){
        if(!snapshot||snapshot.demo)return;
        const items=volumeRows(snapshot).filter(p=>plays.includes(p.id)).map(p=>({...p,
          uid:crypto.randomUUID?.()||Date.now()+"-"+p.id,ticker:snapshot.ticker,asof:snapshot.asof,savedAt:new Date().toISOString()}));
        c.saved.unshift(...items);
        if(!saveState()){c.saved.splice(0,items.length);return}
        close();toast(items.length+" saved on this device.");return;
      }
      selected=plays;historical=old;close();renderDesk();return;
    }
    if(id==="perpForm"){
      const allowed=[...marketNames,...perps().pins,...regularPins];
      const pins=fd.getAll("pin").map(x=>x.trim()).filter(Boolean).map(x=>allowed.find(a=>a.toLowerCase()===x.toLowerCase()));
      if(pins.some(x=>!x)){el("perpErr").textContent="Choose a contract from the market list or clear the field.";return}
      c.perps={enabled:fd.has("enabled"),follow:fd.has("follow"),pins:[...new Set(pins)]};
      saveState();close();resetFeed();
    }
  }
  return {pages,render,start,health,useSymbol,pauseVolume,openVolume};
})();

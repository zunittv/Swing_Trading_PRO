
const API="";
const KEY="swingScoreMobileV32";
let deferredPrompt=null;
let momentumCache=null;
let productCatalog=null;
let liveRRTimer=null;
let liveMacdTimer=null;
let pressureStackTimer=null;
let inverseTimer=null;
let inverseLastHtml="";
let exitSuite=null;
let exitManualResult=null;
let bounceLastHtml="";
let bounceMarketHtml="";
let bounceSavedHtml="";
let bounceClassicHtml="";
let liveRRLastScore=0;
let liveRRLastNotify=0;
let liveRRLastSellerReady=0;
let liveRRLastLowStops=0;

const defaults={
  product:{ticker:"ORCL",strategy:"Trend Pullback Swing"},
  gex:{ticker:"XAUUSD",priceMode:"Prefer live; manual fallback",manualPrice:0},
  account:{total:10000,hwm:10000,maxDD:10},
  position:{ticker:"ORCL",shares:100,averageCost:50,dayOpen:50,peakPrice:50,openPb:0,costPb:10,currentOpenPb:50,currentPriceMode:"Prefer live; manual fallback",manualCurrentPrice:0},
  timeframes:{ticker:"ORCL",priceMode:"Prefer live; manual fallback",manualPrice:0},
  candleVolume:{ticker:"ORCL",days:0,hours:4,minutes:0,interval:"Auto",priceMode:"Prefer live; manual fallback",manualPrice:0},
  liveRR:{timeframes:["1m","5m","10m","15m","30m","1h","4h","1D"],cohortBars:12,alerts:false},
  liveMacd:{ticker:"ORCL",basis:"ATR normalized",timeframes:["5s","10s","30s","1m","2m","3m","5m","10m","15m","30m","1h","4h","1D"],points:60,fast:12,slow:26,signal:9,refresh:5},
  pattern:{logicMode:"Suggested",customMacd:true,customGex:true,risks:{},planTimeframes:["1m","5m","10m","15m","30m","1h","4h","1D"]},
  pressure:{ticker:"ORCL",interval:"15m",sessions:10,bins:28,priceMode:"Prefer live; manual fallback",manualPrice:0,useGex:true},
  exit:{ticker:"ORCL",shares:100,averageCost:0,interval:"15m",sessions:10,bins:28,priceMode:"Prefer live; manual fallback",manualPrice:0,useGex:true,scenario:"NO_BREAKOUT",risk:"MEDIUM",manualCount:2,normalize:true,manualRanges:[{low:0,high:0,percent:50},{low:0,high:0,percent:50}]},
  pressureCascade:{seed:null,stages:6,tolerance:0.01,stageSpecs:[],includeHits:true,includeMinor:true,includeMajor:true,realtime:false,timeframes:["1m","2m","10m","15m","1h","4h"],refresh:10,recentBars:240,minWeight:30,externalSeeds:[],stackSnapshot:null,pathMode:"AUTO",reversalThreshold:60,predictionTf:"5m",atrPct:33,reservePct:35,minClusterPct:10,sequential:true,autoMode:"Manual",timeUnit:"Hours",windowMinutesControl:240,halfMinutesControl:60,windowHoursControl:4,halfHoursControl:1,maxAutoRisks:4,autoResult:null},
  pressureCascadePresets:{},
  bounce:{ticker:"XAUUSD",timeframe:"5m",low:100,high:120,start:110,direction:"Auto from starting point",preset:"Balanced · Volume + Incentive",cascadeProfile:"",refreshStandard:false,cascadeTicker:"XAUUSD",showOptions:true},
  inverse:{ticker:"XAUUSD",timeframe:"5m",mode:"Recent window",period:"5d",extended:true,live:false,refresh:10,maxRows:300,start:"",end:""},
  sabio:{
    initial:20000,prev:20000,hwm:20000,balance:20000,equity:20000,
    desiredRR:2,leverage:20,riskBufferPct:20,marginPct:20,priceMode:"Prefer live; manual fallback",manualPrice:0
  },
  sabioPlans:{},
  macdProfiles:{},
  activeMacdProfile:"",
  capturedMacdProfile:null,
  lastMacdReplay:null,
  ui:{candle:"Snapshot",pressure:"Overview",exit:"Auto",bounce:"Market Stack",sabio:"Build Plan",macd:"Live",settings:"App"}
};

function clone(v){return JSON.parse(JSON.stringify(v))}
function merge(base,existing){
  if(base && typeof base==="object" && !Array.isArray(base) && existing && typeof existing==="object" && !Array.isArray(existing)){
    const out=clone(base);
    for(const [k,v] of Object.entries(existing)) if(!["__proto__","constructor","prototype"].includes(k)) out[k]=k in out?merge(out[k],v):v;
    return out;
  }
  return existing===undefined?base:existing;
}
function loadState(){
  try{return merge(defaults,JSON.parse(localStorage.getItem(KEY)||"{}"))}catch{return clone(defaults)}
}
let state=loadState();
function saveState(value=state){try{localStorage.setItem(KEY,JSON.stringify(value));return true}catch{alert("Storage is unavailable or full. These changes have not been saved.");return false}}
function esc(s){return String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#039;"}[c]))}
function money(v,p=2){const n=Number(v);return Number.isFinite(n)?`$${n.toLocaleString(undefined,{minimumFractionDigits:p,maximumFractionDigits:p})}`:"—"}
function num(v,p=1){const n=Number(v);return Number.isFinite(n)?n.toFixed(p):"—"}
function get(id){return document.getElementById(id)}
function card(title,main,sub="",tone=""){return `<div class="card ${tone}"><div class="kicker">${esc(title)}</div><div class="main">${esc(main)}</div><div class="sub">${esc(sub)}</div></div>`}
function stats(items){return `<div class="grid">${items.map(([l,v])=>`<div class="stat"><label>${esc(l)}</label><b>${esc(v)}</b></div>`).join("")}</div>`}
function notice(msg,kind=""){return `<div class="notice ${kind}">${msg}</div>`}
function bounceChart(model,title){
  const pts=(model&&model.path)||[];
  if(!pts.length)return notice("No chart data.","warn");
  const W=620,H=250,P=32;
  const prices=pts.map(p=>+p.price).filter(Number.isFinite);
  const lows=pts.map(p=>+p.lower_envelope).filter(Number.isFinite), highs=pts.map(p=>+p.upper_envelope).filter(Number.isFinite);
  const ymin=Math.min(...prices,...lows), ymax=Math.max(...prices,...highs);
  const span=Math.max(0.000001,ymax-ymin);
  const x=i=>P+(W-2*P)*(pts.length===1?0:i/(pts.length-1));
  const y=v=>H-P-(H-2*P)*((v-ymin)/span);
  const poly=pts.map((p,i)=>`${x(i).toFixed(1)},${y(+p.price).toFixed(1)}`).join(" ");
  const anchorY=y(+pts[0].anchor);
  const dots=pts.map((p,i)=>`<circle class="bounce-dot" cx="${x(i)}" cy="${y(+p.price)}" r="3"><title>${esc(p.label)}: ${money(p.price,2)}</title></circle>`).join("");
  return `<div class="card"><div class="kicker">${esc(title)}</div><svg class="bounce-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">
    <line class="bounce-axis" x1="${P}" y1="${H-P}" x2="${W-P}" y2="${H-P}"/><line class="bounce-axis" x1="${P}" y1="${P}" x2="${P}" y2="${H-P}"/>
    <line class="bounce-anchor" x1="${P}" y1="${anchorY}" x2="${W-P}" y2="${anchorY}"/>
    <polyline class="bounce-line" points="${poly}"/>${dots}
    <text class="bounce-label" x="4" y="${P+4}">${money(ymax,2)}</text><text class="bounce-label" x="4" y="${H-P}">${money(ymin,2)}</text>
    <text class="bounce-label" x="${W-P-70}" y="${Math.max(P+10,anchorY-5)}">start ${money(pts[0].anchor,2)}</text>
  </svg></div>`;
}


function candleSvg(rows,title,pivot=null){
  rows=Array.isArray(rows)?rows:[];
  if(!rows.length)return notice("No candle data.","warn");
  const W=700,H=310,P=42;
  const lows=rows.map(r=>+r.low).filter(Number.isFinite), highs=rows.map(r=>+r.high).filter(Number.isFinite);
  const ymin=Math.min(...lows), ymax=Math.max(...highs), span=Math.max(0.000001,ymax-ymin);
  const step=(W-2*P)/Math.max(1,rows.length), body=Math.max(1.5,Math.min(9,step*.62));
  const x=i=>P+step*(i+.5), y=v=>H-P-(H-2*P)*((v-ymin)/span);
  const bars=rows.map((r,i)=>{
    const o=+r.open,h=+r.high,l=+r.low,c=+r.close,up=c>=o,cls=up?"candle-up":"candle-down";
    const yy=Math.min(y(o),y(c)), hh=Math.max(1.2,Math.abs(y(o)-y(c)));
    const when=new Date(r.time).toLocaleString();
    return `<g><title>${esc(when)} O ${num(o,4)} H ${num(h,4)} L ${num(l,4)} C ${num(c,4)}</title><line class="candle-wick ${cls}" x1="${x(i)}" x2="${x(i)}" y1="${y(h)}" y2="${y(l)}"/><rect class="${cls}" x="${x(i)-body/2}" y="${yy}" width="${body}" height="${hh}" rx=".7"/></g>`;
  }).join("");
  const pivotLine=Number.isFinite(+pivot)?`<line class="candle-pivot" x1="${P}" x2="${W-P}" y1="${y(+pivot)}" y2="${y(+pivot)}"/><text class="candle-time" x="${W-P-95}" y="${Math.max(P+10,y(+pivot)-4)}">pivot ${num(+pivot,4)}</text>`:"";
  const first=new Date(rows[0].time).toLocaleString([], {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"});
  const last=new Date(rows[rows.length-1].time).toLocaleString([], {month:"short",day:"numeric",hour:"2-digit",minute:"2-digit"});
  return `<div class="card"><div class="kicker">${esc(title)}</div><svg class="candle-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}"><line class="bounce-axis" x1="${P}" y1="${H-P}" x2="${W-P}" y2="${H-P}"/><line class="bounce-axis" x1="${P}" y1="${P}" x2="${P}" y2="${H-P}"/>${pivotLine}${bars}<text class="candle-time" x="4" y="${P+4}">${num(ymax,4)}</text><text class="candle-time" x="4" y="${H-P}">${num(ymin,4)}</text><text class="candle-time" x="${P}" y="${H-12}">${esc(first)}</text><text class="candle-time" text-anchor="end" x="${W-P}" y="${H-12}">${esc(last)}</text></svg></div>`;
}
function inverseResultBlock(r){
  if(!r||!Array.isArray(r.rows)||!r.rows.length)return notice("No inverse chart data returned.","warn");
  const route=r.route||{};
  const last=r.rows[r.rows.length-1]||{};
  return `${stats([["Candles",String(r.count||r.rows.length)],["Timeframe",r.timeframe||state.inverse.timeframe],["Last close",money(last.close,4)],["Mirror pivot",money(r.pivot,4)]])}<div class="small">${esc(r.ticker||state.inverse.ticker)} · ${esc(route.provider||"market data")} · ${esc(r.start||"")} → ${esc(r.end||"")}</div><div class="inverse-grid">${candleSvg(r.rows,`${r.ticker||state.inverse.ticker} · Normal ${r.timeframe||state.inverse.timeframe}`)}${candleSvg(r.inverse_rows,`${r.ticker||state.inverse.ticker} · Inverse ${r.timeframe||state.inverse.timeframe}`,r.pivot)}</div>${notice("Inverse price = 2 × pivot − source price. Time order is unchanged; candle direction/colors flip automatically because OHLC geometry is mirrored.")}`;
}
function inverseRecentWindows(tf){
  if(["1m","3m"].includes(tf))return ["1d","2d","5d","7d"];
  if(["2m","5m","10m","15m","30m"].includes(tf))return ["1d","5d","1mo","2mo"];
  if(["1h","4h"].includes(tf))return ["5d","1mo","3mo","6mo","1y","2y"];
  if(tf==="1d")return ["1mo","3mo","6mo","1y","2y","5y"];
  return ["6mo","1y","2y","5y","10y"];
}
function localInputValue(offsetHours=0){
  const d=new Date(Date.now()+offsetHours*3600000);const z=n=>String(n).padStart(2,"0");
  return `${d.getFullYear()}-${z(d.getMonth()+1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`;
}
async function loadInverse(silent=false){
  const x=state.inverse||defaults.inverse,btn=get("invRun");if(btn&&!silent)busy(btn,true,"Loading…");
  try{
    const ticker=(get("invTicker")?.value||x.ticker||"XAUUSD").trim().toUpperCase();
    const timeframe=get("invTf")?.value||x.timeframe||"5m", mode=get("invMode")?.value||x.mode||"Recent window";
    const extended=!!get("invExtended")?.checked, live=mode==="Recent window"&&!!get("invLive")?.checked;
    const refresh=+(get("invRefresh")?.value||x.refresh||10),maxRows=+(get("invRows")?.value||x.maxRows||300);
    const period=mode==="Recent window"?(get("invPeriod")?.value||x.period||"5d"):null;
    const start=mode==="Custom range"?(get("invStart")?.value||null):null,end=mode==="Custom range"?(get("invEnd")?.value||null):null;
    state.inverse={...x,ticker,timeframe,mode,extended,live,refresh,maxRows,period:period||x.period,start:start||x.start,end:end||x.end};saveState();
    const r=await api("/api/inverse/chart",{method:"POST",body:JSON.stringify({ticker,timeframe,period,start,end,include_extended:extended,max_rows:maxRows})});
    inverseLastHtml=inverseResultBlock(r);
    const out=get("inverseResult");if(out)out.innerHTML=inverseLastHtml;
  }catch(e){inverseLastHtml=notice(esc(e.message),"error");const out=get("inverseResult");if(out)out.innerHTML=inverseLastHtml}
  finally{if(btn&&!silent)busy(btn,false)}
}
function scheduleInverse(){
  if(inverseTimer){clearInterval(inverseTimer);inverseTimer=null;}
  const x=state.inverse||defaults.inverse;
  if(x.live&&x.mode==="Recent window") inverseTimer=setInterval(()=>loadInverse(true),Math.max(5,+x.refresh||10)*1000);
}
function renderInverse(){
  const x=state.inverse||defaults.inverse,el=get("page-inverse");
  const windows=inverseRecentWindows(x.timeframe),period=windows.includes(x.period)?x.period:windows[Math.min(1,windows.length-1)];
  if(!x.start)x.start=localInputValue(-24);if(!x.end)x.end=localInputValue(0);
  const custom=x.mode==="Custom range";
  el.innerHTML=`<h2>🔃 Inverse Chart</h2>${notice("Same candles, same time order, exact vertical mirror. Green source candles become red inverse candles and red source candles become green.")}<div class="card"><div class="grid">${field("invTicker","Ticker",x.ticker,"text")}${selectField("invTf","Timeframe",["1m","2m","3m","5m","10m","15m","30m","1h","4h","1d","1w"],x.timeframe)}${selectField("invMode","View",["Recent window","Custom range"],x.mode)}${field("invRows","Max candles",x.maxRows,"number","50")}</div>${custom?`<div class="grid"><div class="field"><label>Start (ET)</label><input id="invStart" type="datetime-local" value="${esc(x.start)}"></div><div class="field"><label>End (ET)</label><input id="invEnd" type="datetime-local" value="${esc(x.end)}"></div></div>`:`${selectField("invPeriod","Recent lookback",windows,period)}`}<div class="row wrap"><label class="chip"><input id="invExtended" type="checkbox" ${x.extended?"checked":""}> Pre/post market</label><label class="chip"><input id="invLive" type="checkbox" ${(!custom&&x.live)?"checked":""} ${custom?"disabled":""}> Live feed</label>${selectField("invRefresh","Refresh",["5","10","30","60"],String(x.refresh||10))}</div>${custom?`<div class="small">Custom ranges use Eastern Time. Live refresh is paused until you return to Recent window.</div>`:""}${button("invRun","Load / refresh chart")}</div><div id="inverseResult">${inverseLastHtml||notice("Choose a ticker/timeframe and load the chart.","warn")}</div>`;
  get("invRun").onclick=()=>loadInverse(false);
  get("invTf").onchange=()=>{state.inverse={...state.inverse,timeframe:get("invTf").value,period:null};saveState();renderInverse()};
  get("invMode").onchange=()=>{state.inverse={...state.inverse,mode:get("invMode").value,live:false};saveState();renderInverse()};
  ["invExtended","invLive"].forEach(id=>{const e=get(id);if(e)e.onchange=()=>{state.inverse={...state.inverse,extended:!!get("invExtended").checked,live:!!get("invLive")?.checked};saveState();scheduleInverse()}});
  get("invRefresh").onchange=()=>{state.inverse={...state.inverse,refresh:+get("invRefresh").value};saveState();scheduleInverse()};
  scheduleInverse();
}

function phaseTone(p){return ["PRE-RUN DIP / COIL","FIRST PULLBACK"].includes(p)?"good":p==="EARLY BREAKOUT WATCH"?"warn":p==="LATE / EXTENDED"?"bad":""}
async function api(path,opts={}){
  const res=await fetch(API+path,{headers:{"Content-Type":"application/json",...(opts.headers||{})},...opts});
  let data;
  try{data=await res.json()}catch{throw new Error("The hosted server did not return data. Try again when it is ready.")}
  if(!res.ok) throw new Error(typeof data.detail==="string"?data.detail:(data.detail?.[0]?.msg||`HTTP ${res.status}`));
  return data;
}
function field(id,label,value,type="number",step="any"){
  let shown=value,actualStep=step;
  if(type==="number"){
    const n=Number(value);
    const integerIds=new Set(["cvDays","cvHours","cvMinutes","pSessions","pBins","cvLiveBars","pcStages","pcRecentBars","eSessions","eBins","eManualCount"]);
    if(Number.isFinite(n)){
      shown=integerIds.has(id)?String(Math.round(n)):n.toFixed(2);
      if(step==="any") actualStep=integerIds.has(id)?"1":"0.01";
    }
  }
  return `<div class="field"><label for="${id}">${esc(label)}</label><input id="${id}" type="${type}" value="${esc(shown)}" step="${actualStep}"></div>`
}
function selectField(id,label,options,value){
  return `<div class="field"><label>${esc(label)}</label><select id="${id}">${options.map(o=>`<option ${o===value?"selected":""}>${esc(o)}</option>`).join("")}</select></div>`
}
function button(id,label,cls="primary"){return `<button class="btn ${cls}" id="${id}">${label}</button>`}
function subnav(key,items,fallback){
  state.ui=state.ui||{};
  const active=items.includes(state.ui[key])?state.ui[key]:(fallback||items[0]);
  state.ui[key]=active;
  return `<div class="subnav" data-subnav="${esc(key)}">${items.map(x=>`<button type="button" class="subnav-btn ${x===active?"active":""}" data-subview="${esc(x)}">${esc(x)}</button>`).join("")}</div>`;
}
function wireSubnav(key,renderFn){
  document.querySelectorAll(`[data-subnav="${key}"] .subnav-btn`).forEach(btn=>btn.addEventListener("click",()=>{
    state.ui=state.ui||{};state.ui[key]=btn.dataset.subview;saveState();renderFn();
  }));
}
function busy(btn,on,label){
  if(!btn)return;
  if(on){btn.dataset.old=btn.innerHTML;btn.disabled=true;btn.innerHTML=`<span class="spinner"></span>${label||"Working…"}`}
  else{btn.disabled=false;btn.innerHTML=btn.dataset.old||label||"Done"}
}

async function health(){
  try{
    const h=await api("/api/health");
    Hosted.health(h);
  }catch(e){Hosted.health(null)}
}

const PAGE_GROUP={
  home:"home",discover:"discover",momentum:"discover",macd:"discover",
  analyze:"analyze",timeframes:"analyze",gex:"analyze",candle:"analyze",pressure:"analyze",bounce:"analyze",inverse:"analyze",
  plan:"plan",risk:"plan",exit:"plan",sabio:"plan",learn:"learn",system:"system",health:"system",settings:"system"
};
function showPage(name){
  if(name!=="inverse" && inverseTimer){clearInterval(inverseTimer);inverseTimer=null;}
  document.querySelectorAll(".page").forEach(x=>x.classList.remove("active"));
  const group=["desk","watch","saved"].includes(name)?name:"tools";
  document.querySelectorAll(".nav button").forEach(x=>x.classList.toggle("active",x.dataset.page===group));
  const page=get(`page-${name}`);
  if(!page)return;
  page.classList.add("active");
  renderPage(name);
  window.scrollTo(0,0);
}
document.querySelectorAll(".nav button").forEach(b=>b.addEventListener("click",()=>showPage(b.dataset.page)));

function openDrawer(){get("sideDrawer")?.classList.add("open");get("menuBackdrop")?.classList.add("open")}
function closeDrawer(){get("sideDrawer")?.classList.remove("open");get("menuBackdrop")?.classList.remove("open")}
if(get("menuBtn"))get("menuBtn").addEventListener("click",openDrawer);
if(get("menuClose"))get("menuClose").addEventListener("click",closeDrawer);
if(get("menuBackdrop"))get("menuBackdrop").addEventListener("click",closeDrawer);
document.querySelectorAll(".drawer-scroll button[data-page]").forEach(b=>b.addEventListener("click",()=>{
  const subKey=b.dataset.subviewKey,subValue=b.dataset.subviewValue;
  if(subKey&&subValue){state.ui=state.ui||{};state.ui[subKey]=subValue;saveState()}
  showPage(b.dataset.page);closeDrawer();
}));

window.addEventListener("beforeinstallprompt",e=>{
  e.preventDefault();deferredPrompt=e;get("installBtn").hidden=false;
});
get("installBtn").addEventListener("click",async()=>{
  if(!deferredPrompt)return;
  deferredPrompt.prompt();
  await deferredPrompt.userChoice;
  deferredPrompt=null;get("installBtn").hidden=true;
});


async function getMomentum(force=false){
  if(momentumCache && !force)return momentumCache;
  momentumCache=await api(`/api/momentum${force?"?force=true":""}`);
  return momentumCache;
}

const MOBILE_TOOL_NAMES=new Set(["🏠 Start Here","⚡ Dashboard","🔎 Scanners","🎯 MACD Lab","📊 Timeframes","🧲 GEX","🧱 Volume Pressure","🟩🟥 Candle Volume","↕️ Bounce Ladder","🔃 Inverse Chart","🛡️ Risk Manager","🚪 EXIT Calculator","🏦 Sabio Risk","📘 Guide","🩺 Data Health","⚙️ Settings"]);
async function getProductCatalog(){
  if(productCatalog)return productCatalog;
  productCatalog=await api("/api/product/catalog");
  return productCatalog;
}
function toolButton(page,title,summary){return `<button class="tool-launch" data-launch="${esc(page)}"><b>${esc(title)}</b><span>${esc(summary)}</span></button>`}
function bindToolLaunchers(root=document){root.querySelectorAll("[data-launch]").forEach(b=>b.onclick=()=>showPage(b.dataset.launch));}
function workspaceIntro(title,detail){return `<div class="workspace-intro"><h3>${esc(title)}</h3><p>${esc(detail)}</p></div>`}
function applyMobileStrategy(name,ticker,catalog){
  const preset=(catalog?.strategies||{})[name]||{}, st=preset.settings||{};
  const t=(preset.force_ticker||ticker||"ORCL").toUpperCase();
  state.product={ticker:t,strategy:name};
  Hosted.useSymbol(t);
  state.timeframes={...state.timeframes,ticker:t};
  state.candleVolume={...state.candleVolume,ticker:t,interval:st.candle_volume_interval||state.candleVolume.interval};
  state.pressure={...state.pressure,ticker:t,interval:st.volume_pressure_interval||state.pressure.interval,sessions:st.volume_pressure_lookback_sessions||state.pressure.sessions,bins:st.volume_pressure_bins||state.pressure.bins,useGex:st.volume_pressure_use_gex??state.pressure.useGex};
  state.exit={...state.exit,ticker:t,interval:st.exit_calculator_interval||state.exit.interval,sessions:st.exit_calculator_sessions||state.exit.sessions,useGex:st.exit_calculator_use_gex??state.exit.useGex};
  state.bounce={...state.bounce,ticker:t,cascadeTicker:t,timeframe:st.bounce_market_timeframe||state.bounce.timeframe,preset:st.bounce_stack_preset||state.bounce.preset,showOptions:st.bounce_show_options_walls??state.bounce.showOptions};
  state.inverse={...state.inverse,ticker:t,timeframe:st.inverse_chart_timeframe||state.inverse.timeframe};
  state.liveRR={...state.liveRR,timeframes:st.volume_rr_live_timeframes||state.liveRR.timeframes};
  state.liveMacd={...state.liveMacd,ticker:t,timeframes:st.live_macd_timeframes||state.liveMacd.timeframes,refresh:st.volume_rr_live_refresh_seconds||state.liveMacd.refresh};
  state.gex={...state.gex,ticker:t};
  state.position={...state.position,ticker:t};
  saveState();
}
function renderDiscover(){
  const el=get("page-discover");
  el.innerHTML=`<h2>🔎 Discover</h2>${workspaceIntro("Find a candidate first","Use broad scanning when you do not already have a ticker; use MACD Lab when you know the exact momentum geometry you want.")}<div class="tool-grid">${toolButton("momentum","Market Scanners","Find early momentum and first-pullback candidates.")}${toolButton("macd","MACD Lab","Test, replay and monitor exact multi-timeframe MACD structures.")}</div>`;
  bindToolLaunchers(el);
}
function renderAnalyze(){
  const el=get("page-analyze");
  el.innerHTML=`<h2>🔬 Analyze</h2>${workspaceIntro("Validate the setup","Move from broad structure into participation, options context, stop-conversion scenarios and bias checks.")}<div class="tool-grid">${toolButton("timeframes","Multi-Timeframe","Trend, momentum, ATR and alignment.")}${toolButton("gex","GEX & Options Walls","Call/put walls, zero gamma and gold reference context.")}${toolButton("candle","Candle Volume","Green/red volume, Live 2R and candle-pattern behavior.")}${toolButton("pressure","Volume Pressure","Pressure map plus cascade conversion logic.")}${toolButton("bounce","Bounce Ladder","Run cascade logic inside any chosen range.")}${toolButton("inverse","Inverse Chart","Mirror price structure to check visual bias.")}</div>`;
  bindToolLaunchers(el);
}
function renderPlan(){
  const el=get("page-plan");
  el.innerHTML=`<h2>🧭 Plan</h2>${workspaceIntro("Turn analysis into a controlled trade","Position size, drawdown limits and exits should be planned after the structure is validated.")}<div class="tool-grid">${toolButton("risk","Risk / Drawdown","Protect account risk and manage an open position.")}${toolButton("exit","EXIT Calculator","Build staged exits from pressure and GEX structure.")}${toolButton("sabio","Sabio Risk","Leverage-aware sizing for daily/trailing drawdown limits.")}</div>`;
  bindToolLaunchers(el);
}
async function renderLearn(){
  const el=get("page-learn");el.innerHTML=`<h2>📚 Learn</h2>${card("Guide","Loading…","")}`;
  try{
    const cat=await getProductCatalog();let html=`${workspaceIntro("How to use Swing Score Pro","Each tool is evidence for a decision stage. Presets are starting configurations, not trade signals.")}`;
    for(const [ws,meta] of Object.entries(cat.workspaces||{})){
      html+=`<div class="card"><div class="kicker">${esc(ws)}</div><div class="sub">${esc(meta.description||"")}</div>`;
      for(const tool of meta.tools||[]){
        if(!MOBILE_TOOL_NAMES.has(tool))continue;
        const info=(cat.tool_catalog||{})[tool];
        if(info)html+=`<div class="guide-item"><b>${esc(info.title||tool)}</b><p>${esc(info.summary||"")}</p><p><strong>Best for:</strong> ${esc((info.best_for||[]).join(" · "))}</p><p><strong>Limit:</strong> ${esc(info.caution||"")}</p></div>`;
      }
      html+=`</div>`;
    }
    html+=`<h3>Playbooks</h3>`+Object.entries(cat.strategies||{}).map(([n,p])=>`<div class="card"><div class="kicker">${esc(n)}</div><div class="main">${esc(p.risk_label||"")}</div><div class="sub">${esc(p.description||"")}</div></div>`).join("");
    el.innerHTML=`<h2>📚 Learn</h2>${html}`;
  }catch(e){el.innerHTML=`<h2>📚 Learn</h2>${notice(esc(e.message),"error")}`}
}
function renderSystem(){
  const el=get("page-system");
  el.innerHTML=`<h2>⚙️ System</h2>${workspaceIntro("Keep the app trustworthy","Check the actual data route before debugging analysis, then manage device settings.")}<div class="tool-grid">${toolButton("health","Data Health","Test provider routing, freshness and OHLCV integrity.")}${toolButton("settings","Settings","Device preferences, export/import and server info.")}</div>`;
  bindToolLaunchers(el);
}
function renderHealth(){
  const x=state.product||defaults.product,el=get("page-health");
  el.innerHTML=`<h2>🩺 Data Health</h2>${workspaceIntro("First troubleshooting stop","A blank/stale feed should be fixed before interpreting any score or chart.")}<div class="card"><div class="field"><label>Ticker</label><input id="healthTicker" value="${esc(x.ticker||"XAUUSD")}"></div><div class="field"><label>Timeframe</label><select id="healthTf">${["1m","5m","15m","30m","1h","1d"].map(v=>`<option ${v==="5m"?"selected":""}>${v}</option>`).join("")}</select></div><button id="healthRun" class="btn primary">Run provider test</button></div><div id="healthResult"></div>`;
  get("healthRun").onclick=async()=>{const b=get("healthRun");busy(b,true,"Testing…");try{const t=get("healthTicker").value.trim().toUpperCase(),tf=get("healthTf").value;const r=await api(`/api/data-health/${encodeURIComponent(t)}?interval=${encodeURIComponent(tf)}&prepost=true`);const h=r.provider_test||{};get("healthResult").innerHTML=`${stats([["Provider",h.route?.provider||"—"],["Rows",String(h.rows||0)],["OHLC",h.ohlc_valid?"Valid":"Problem"],["Volume",h.volume_present?"Present":"Missing"]])}${card(h.ok?"Healthy":"Needs attention",h.symbol||t,`${h.interval||tf} · ${h.source||""} · last age ${h.age_minutes??"—"} min`,h.ok?"good":"bad")}${(h.warnings||[]).map(w=>notice(esc(w),"warn")).join("")}${h.error?notice(esc(h.error),"error"):""}`;}catch(e){get("healthResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}};
}
async function renderGex(){
  const x=state.gex||defaults.gex,el=get("page-gex");
  el.innerHTML=`<h2>🧲 GEX & Options Walls</h2>${workspaceIntro("Options positioning context","Use call/put walls, zero gamma and magnet levels as context beside price/volume structure—not as standalone entries.")}<div class="card"><div class="field"><label>Ticker</label><input id="gexTicker" value="${esc(x.ticker)}"></div><div class="field"><label>Manual price fallback</label><input id="gexManual" type="number" step="0.01" value="${x.manualPrice||0}"></div><button id="gexRun" class="btn primary">Analyze options walls</button></div><div id="gexResult"></div>`;
  get("gexRun").onclick=async()=>{const b=get("gexRun");busy(b,true,"Analyzing…");try{const ticker=get("gexTicker").value.trim().toUpperCase(),manual=+get("gexManual").value||0;state.gex={...x,ticker,manualPrice:manual};state.product={...state.product,ticker};saveState();const r=await api("/api/gex/analyze",{method:"POST",body:JSON.stringify({ticker,manual_price:manual,price_mode:x.priceMode})});const g=r.gex||{};get("gexResult").innerHTML=`${stats([["Spot",money(g.spot||r.price_info?.price,2)],["Call wall",money(g.call_wall,2)],["Put wall",money(g.put_wall,2)],["Zero gamma",money(g.zero_gamma_spot??g.zero_gamma,2)]])}${stats([["Gamma magnet",money(g.gamma_magnet,2)],["Net GEX",num(g.net_gex_mm,2)+"M"],["Regime",g.direction||g.regime||"—"],["Reference",g.reference_market||g.reference_symbol||"Native"]])}${g.reference_only?notice("XAUUSD options values are a labeled gold-options reference layer, not native spot options.","warn"):""}`;}catch(e){get("gexResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}};
}

async function renderHome(){
  const el=get("page-home");
  let cat=null;
  try{cat=await getProductCatalog()}catch{}
  const prod=state.product||defaults.product, names=Object.keys(cat?.strategies||{}), chosen=names.includes(prod.strategy)?prod.strategy:(names[0]||"Trend Pullback Swing");
  const options=names.map(n=>`<option ${n===chosen?"selected":""}>${esc(n)}</option>`).join("");
  const pinfo=(cat?.strategies||{})[chosen]||{};
  el.innerHTML=`<h2>🏠 Start Here</h2>
    <div class="playbook"><h3>Strategy Center</h3><p>Pick a ticker and playbook. Suggested fills are copied into the relevant mobile tools; they are starting settings, not a signal.</p>
      <div class="field"><label>Ticker</label><input id="homeTicker" value="${esc(prod.ticker||"ORCL")}"></div>
      <div class="field"><label>Playbook</label><select id="homeStrategy">${options}</select></div>
      <div id="homeStrategyInfo" class="small">${esc(pinfo.description||"")}</div>
      <button id="homeApply" class="btn primary">Apply suggested fills</button>
    </div>
    <div class="tool-grid">${toolButton("discover","Discover","Find a candidate or exact momentum pattern.")}${toolButton("analyze","Analyze","Validate structure, pressure, options and bounce logic.")}${toolButton("plan","Plan","Size risk and build exits.")}${toolButton("health","Data Health","Verify the feed before debugging analysis.")}</div>
    ${notice("The hosted scanner is shared, but your risk/Sabio/MACD/playbook settings remain private in this device's local storage.")}
    <div id="homeMomentum">${card("Momentum","Loading…","")}</div><div id="homeRisk"></div><div id="homeSabio"></div>`;
  bindToolLaunchers(el);
  if(get("homeStrategy"))get("homeStrategy").onchange=()=>{const n=get("homeStrategy").value,p=(cat?.strategies||{})[n]||{};get("homeStrategyInfo").textContent=p.description||"";};
  if(get("homeApply"))get("homeApply").onclick=()=>{const n=get("homeStrategy").value,t=get("homeTicker").value.trim().toUpperCase()||"ORCL";applyMobileStrategy(n,t,cat);renderHome();};
  try{
    const m=await getMomentum();
    const x=(m.top5||[])[0];
    get("homeMomentum").innerHTML=`<h3>Top early momentum</h3>`+(x?
      card(`${x.ticker} · ${x.entry_phase||"BUILDING"}`,`Timing ${num(x.entry_timing_score,0)}/100`,`${money(x.price)} · Opportunity ${num(x.opportunity_score,0)}/100`,phaseTone(x.entry_phase)):
      card("Momentum","No result","Try a refresh from Discover"));
  }catch(e){get("homeMomentum").innerHTML=`<h3>Momentum</h3>${notice(esc(e.message),"error")}`}

  const pos=state.position;
  let riskHtml="<h3>Your open-position snapshot</h3>";
  try{
    const q=await api(`/api/quote/${encodeURIComponent(pos.ticker)}?manual_price=${encodeURIComponent(pos.manualCurrentPrice||0)}&mode=${encodeURIComponent(pos.currentPriceMode||"Prefer live; manual fallback")}`);
    const req={
      shares_held:+pos.shares,average_cost:+pos.averageCost,current_price:+q.price,
      day_open:+pos.dayOpen,peak_price:Math.max(+pos.peakPrice,+q.price),
      pullback_from_open_pct:+pos.openPb,pullback_from_cost_pct:+pos.costPb,
      pullback_current_to_open_pct:+pos.currentOpenPb,max_trailing_drawdown_pct:+state.account.maxDD,
      account_total:+state.account.total,account_high_water_mark:Math.max(+state.account.total,+state.account.hwm)
    };
    const r=await api("/api/risk/position",{method:"POST",body:JSON.stringify(req)});
    riskHtml+=card(pos.ticker,`KEEP ${r.max_shares_allowed_to_remain} · SELL ${r.minimum_shares_to_sell}`,`${money(q.price,2)} · ${esc(q.source||"Price")} · DD left ${money(r.remaining_drawdown_budget)}`,r.minimum_shares_to_sell>0?"bad":"good");
  }catch(e){riskHtml+=card(pos.ticker,"Set/verify position inputs",e.message,"warn")}
  get("homeRisk").innerHTML=riskHtml;

  const plans=Object.values(state.sabioPlans||{});
  get("homeSabio").innerHTML=`<h3>Saved Sabio plans</h3>`+(plans.length?plans.slice(0,2).map(p=>card(p.sabio_symbol,`Preferred ${p.preferred_direction||p.direction}`,`Long ${num(p.long_score,0)}/100 · Short ${num(p.short_score,0)}/100`,p.preferred_direction&&p.preferred_direction!=="NEUTRAL"?"good":"warn")).join(""):card("Sabio","No saved plans","Analyze one from Plan → Sabio Risk"));
}

async function renderMomentum(){
  const el=get("page-momentum");
  el.innerHTML=`<h2>⚡ Early Momentum</h2><div class="row"><button id="momRefresh" class="btn primary">Refresh scanner</button></div><div id="momBody">${card("Scanner","Loading…","")}</div>`;
  get("momRefresh").onclick=async()=>{
    const b=get("momRefresh");busy(b,true,"Scanning…");
    try{momentumCache=null;await getMomentum(true);await drawMomentum()}catch(e){get("momBody").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
  };
  await drawMomentum();
}
async function drawMomentum(){
  const body=get("momBody");
  try{
    const m=await getMomentum();
    const rows=m.top5||[];
    body.innerHTML=rows.length?rows.map(x=>`
      <div class="card ${phaseTone(x.entry_phase)}">
        <div class="kicker">#${x.rank} · ${esc(x.ticker)} · ${esc(x.name||x.ticker)}</div>
        <div class="main">${esc(x.entry_phase||"BUILDING")}</div>
        <div class="sub">${esc(x.early_entry_note||x.reason||"")}</div>
        ${stats([
          ["Timing",`${num(x.entry_timing_score,0)}/100`],["Opportunity",`${num(x.opportunity_score,0)}/100`],
          ["Impulse",`${num(x.impulse_pct,1)}%`],["Off peak",`${num(x.pullback_from_impulse_high_pct,1)}%`]
        ])}
        ${x.trade_plan?stats([
          ["Entry",money(x.trade_plan.entry_low)],["Entry high",money(x.trade_plan.entry_high)],
          ["Stop",money(x.trade_plan.hard_stop)],["T1",money(x.trade_plan.target1)]
        ]):""}
        <details><summary>More setup details</summary><div class="details small">
          Retracement ${num(x.impulse_retracement_pct,0)}% · Daily ${num(x.daily_score,1)}/12 · 4H ${num(x.four_hour_score,1)}/12 · 1H ${num(x.hourly_score,1)}/12<br>
          RSI ${num(x.rsi14,1)} · ADX ${num(x.adx14,1)} · RVOL ${num(x.rvol,2)}x
        </div></details>
      </div>`).join(""):notice("No momentum candidates were returned.","warn");
  }catch(e){body.innerHTML=notice(esc(e.message),"error")}
}

function renderRisk(){
  const p=state.position,a=state.account,el=get("page-risk");
  el.innerHTML=`
    <h2>📉 Open Position Drawdown</h2>
    ${notice("Account-level DD is based on total account HWM even if this stock is only part of the account.")}
    ${field("rTicker","Ticker",p.ticker,"text")}
    ${selectField("rPriceMode","Current price source",["Prefer live; manual fallback","Live only","Manual only"],p.currentPriceMode||"Prefer live; manual fallback")}
    ${field("rManualPrice","Manual current price",p.manualCurrentPrice||0)}
    <div class="grid">
      ${field("rShares","Shares",p.shares)}
      ${field("rAvg","Average entry",p.averageCost)}
      ${field("rAcct","Current account equity",a.total)}
      ${field("rHwm","Account HWM",a.hwm)}
    </div>
    <div class="grid">
      ${field("rOpen","Regular day open",p.dayOpen)}
      ${field("rPeak","Position peak price",p.peakPrice)}
      ${field("rMaxDD","Max account DD %",a.maxDD)}
      ${field("rCostPb","Drop from buy price %",p.costPb)}
    </div>
    <details><summary>Other protective rules</summary>
      ${field("rOpenPb","Below regular open %",p.openPb)}
      ${field("rCurrentOpenPb","Current → open retracement %",p.currentOpenPb)}
    </details>
    ${button("riskCalc","Update current price + calculate")}
    <div id="riskResult"></div>
    <h3>Drop-from-entry scenarios</h3>
    <div id="riskTable" class="card small">Calculate first.</div>`;
  get("riskCalc").onclick=calculateRisk;
}
async function calculateRisk(){
  const b=get("riskCalc");busy(b,true,"Calculating…");
  try{
    state.position={
      ticker:get("rTicker").value.trim().toUpperCase(),shares:+get("rShares").value,averageCost:+get("rAvg").value,
      dayOpen:+get("rOpen").value,peakPrice:+get("rPeak").value,openPb:+get("rOpenPb").value,
      costPb:+get("rCostPb").value,currentOpenPb:+get("rCurrentOpenPb").value,
      currentPriceMode:get("rPriceMode").value,manualCurrentPrice:+get("rManualPrice").value
    };
    state.account={total:+get("rAcct").value,hwm:+get("rHwm").value,maxDD:+get("rMaxDD").value};
    saveState();
    const p=state.position,a=state.account;
    const q=await api(`/api/quote/${encodeURIComponent(p.ticker)}?manual_price=${encodeURIComponent(p.manualCurrentPrice||0)}&mode=${encodeURIComponent(p.currentPriceMode||"Prefer live; manual fallback")}`);
    p.peakPrice=Math.max(+p.peakPrice,+q.price);
    const req={
      shares_held:p.shares,average_cost:p.averageCost,current_price:q.price,day_open:p.dayOpen,peak_price:p.peakPrice,
      pullback_from_open_pct:p.openPb,pullback_from_cost_pct:p.costPb,pullback_current_to_open_pct:p.currentOpenPb,
      max_trailing_drawdown_pct:a.maxDD,account_total:a.total,account_high_water_mark:Math.max(a.total,a.hwm)
    };
    const r=await api("/api/risk/position",{method:"POST",body:JSON.stringify(req)});
    const buy=await api("/api/risk/buy-price",{method:"POST",body:JSON.stringify({
      shares_held:p.shares,average_cost:p.averageCost,current_price:q.price,account_total:a.total,
      account_high_water_mark:Math.max(a.total,a.hwm),max_trailing_drawdown_pct:a.maxDD,drop_from_entry_pct:p.costPb
    })});
    get("riskResult").innerHTML=
      card(`${p.ticker} · ${r.status}`,`KEEP ${r.max_shares_allowed_to_remain} · SELL ${r.minimum_shares_to_sell}`,`${esc(q.source||"Price")} ${money(q.price,2)} · ${esc(q.session||"")} · Protective stop ${money(r.protective_stop,2)}`,r.minimum_shares_to_sell>0?"bad":"good")+
      stats([["Account DD",money(r.drawdown_budget)],["DD used",money(r.current_drawdown)],["DD left",money(r.remaining_drawdown_budget)],["Allocation",`${num(r.position_allocation_pct,1)}%`]])+
      `<h3>Buy-price rule</h3>`+
      stats([[`${p.costPb}% level`,money(buy.target_price,2)],["Max from entry",buy.max_shares_from_entry],["KEEP now",buy.max_shares_keep_now],["TRIM now",buy.shares_to_trim_now]]);
    const pcts=[2,5,7.5,10,15,20,25,30,40,50];
    const rows=[];
    for(const pct of pcts){
      rows.push(await api("/api/risk/buy-price",{method:"POST",body:JSON.stringify({
        shares_held:p.shares,average_cost:p.averageCost,current_price:q.price,account_total:a.total,
        account_high_water_mark:Math.max(a.total,a.hwm),max_trailing_drawdown_pct:a.maxDD,drop_from_entry_pct:pct
      })}));
    }
    get("riskTable").innerHTML=`<table><thead><tr><th>Drop</th><th>Price</th><th>Max entry</th><th>Keep</th><th>Trim</th></tr></thead><tbody>${rows.map(x=>`<tr><td>${x.drop_from_entry_pct}%</td><td>${money(x.target_price,2)}</td><td>${x.max_shares_from_entry}</td><td>${x.max_shares_keep_now}</td><td>${x.shares_to_trim_now}</td></tr>`).join("")}</tbody></table>`;
  }catch(e){get("riskResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
}

function renderTimeframes(){
  const x=state.timeframes||defaults.timeframes,el=get("page-timeframes");
  el.innerHTML=`<h2>📊 Timeframes</h2>${field("tfTicker","Ticker",x.ticker,"text")}${selectField("tfPriceMode","Current price source",["Prefer live; manual fallback","Live only","Manual only"],x.priceMode)}${field("tfManual","Manual current price",x.manualPrice||0)}${button("tfAnalyze","Analyze 7 timeframes")}<div id="tfResult"></div>`;
  get("tfAnalyze").onclick=async()=>{
    const b=get("tfAnalyze");busy(b,true,"Analyzing…");
    try{
      state.timeframes={ticker:get("tfTicker").value.trim().toUpperCase(),priceMode:get("tfPriceMode").value,manualPrice:+get("tfManual").value};saveState();
      const out=await api("/api/timeframes/analyze",{method:"POST",body:JSON.stringify({ticker:state.timeframes.ticker,manual_price:state.timeframes.manualPrice,price_mode:state.timeframes.priceMode})});
      const r=out.analysis,pi=out.price_info||{};
      const rows=(r.timeframes||[]).map(v=>`<tr><td>${esc(v.timeframe)}</td><td>${num(v.score,1)}</td><td>${esc(v.signal)}</td><td>${num(v.rsi14,1)}</td><td>${money(v.support20,2)}</td><td>${money(v.resistance20,2)}</td><td>${num(v.reward_risk,2)}</td></tr>`).join("");
      get("tfResult").innerHTML=card(r.ticker,`${num(r.alignment_score,1)}% alignment`,`${money(r.live_price,2)} · ${esc(pi.source||r.live_source||"")} · ${esc(r.alignment_label||"")}`,r.alignment_score>=68?"good":"warn")+stats([["Core",`${num(r.base_swing_score,1)}/12`],["Bullish",`${r.bullish_timeframes}/${(r.timeframes||[]).length}`],["Strong",r.strong_timeframes],["Bearish",r.bearish_timeframes]])+`<div class="card"><table><thead><tr><th>TF</th><th>Score</th><th>Signal</th><th>RSI</th><th>Support</th><th>Resistance</th><th>R/R</th></tr></thead><tbody>${rows}</tbody></table></div>`;
    }catch(e){get("tfResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
  };
}

function renderCandleVolume(){
  if(liveRRTimer){clearInterval(liveRRTimer);liveRRTimer=null;}
  const x=state.candleVolume||defaults.candleVolume,lr=state.liveRR||defaults.liveRR,el=get("page-candle");
  const view=((state.ui||{}).candle)||"Snapshot";
  const allTF=["1m","5m","10m","15m","30m","1h","4h","1D"];
  const tfChecks=allTF.map(tf=>`<label class="tag"><input class="cvLiveTF" type="checkbox" value="${tf}" ${(lr.timeframes||[]).includes(tf)?"checked":""}> ${tf}</label>`).join("");
  el.innerHTML=`<h2>🟩🟥 Candle Volume</h2>${subnav("candle",["Snapshot","Live 2R","Pattern"],"Snapshot")}<div class="subpanel ${view==="Snapshot"?"active":""}">${notice("<b>How to read:</b> Green/Red totals → Majority range/POC → Structure → High-volume nodes → Stop/2R bands → Stack zones → Strict 2R map → Live tracker → Pattern Engine.")}<details open><summary>📘 Detailed Candle Volume guide</summary><div class="details small">
<b>Green / Red Volume</b> — candle volume classified by Close ≥ Open or Close < Open. Candle color is not trader identity.<br>
<b>Majority Range</b> — main contiguous neighborhood containing most of that color's allocated volume.<br>
<b>POC</b> — busiest individual estimated price bin for that color.<br>
<b>Weighted Average</b> — volume center of gravity.<br><br>
<b>Support Low / Resistance High</b> — broader structural wick extremes.<br>
<b>Low / High Rejection Close</b> — closes of the candles making those extremes and used as reward/reference lines.<br><br>
<b>High-Volume Node</b> — local concentration kept separate so support-side and resistance-side activity are not averaged together.<br>
<b>Node Strength</b> — combines node volume share and concentration around its local POC.<br>
<b>GREEN near support</b> — possible accumulation/support longs.<br>
<b>GREEN near resistance</b> — possible breakout/late longs.<br>
<b>RED near resistance</b> — possible short/distribution activity.<br>
<b>RED near support</b> — possible breakdown/late shorts.<br><br>
<b>Minor Structure</b> — nearest local risk pivot. <b>Major Structure</b> — wider structural swing. For SHORTS, the app selects a logical prior major run-up resistance instead of blindly using an old absolute high.<br>
<b>Stop Band</b> — estimated tight-to-wide invalidation area.<br>
<b>2R TP Band</b> — exact 2R reward range from the modeled entry + stop band. Short targets never go negative; a Major SHORT 2R is marked unavailable when the closest major support turnaround arrives before 2R.<br><br>
<b>SELL Pressure Stack</b> — long stops and/or long TPs overlap.<br>
<b>BUY / Squeeze Stack</b> — short stops and/or short-cover TPs overlap.<br>
<b>Stack / Weighted Strength</b> — number and relative importance of independently inferred bands clustering together.<br><br>
<b>Strict LONG 2R</b> — buy at/under the highest price still giving 2R from Support Low to High Rejection Close.<br>
<b>Strict SHORT 2R</b> — short at/above the lowest price still giving 2R from Resistance High to Low Rejection Close.<br><br>
<b>Live Tracker</b> — compares seller cover targets, buyer TPs/stops, fresh short entries, late-short stops and major/minor timeframe alignment.<br>
<b>Flip / Spike Zone</b> — area where several volume-weighted 2R incentives overlap and a reaction may be more likely.<br>
<b>Pattern Engine</b> — live decision layer using major/minor risk, moving 2R lines, volume pressure and optional MACD/GEX confirmation.<br><br>
All buyer/seller and stop/TP labels are inferred from OHLCV. Actual hidden orders and trader identities are not visible.
</div></details>${notice("Exact wall-clock tracking window. High-volume candles dominate because volume is distributed across the price bins touched by each candle, not averaged equally per candle.")}${field("cvTicker","Ticker",x.ticker,"text")}<div class="grid">${field("cvDays","Days (0-30)",x.days)}${field("cvHours","Hours (0-23)",x.hours)}${field("cvMinutes","Minutes (0-59)",x.minutes)}</div>${selectField("cvInterval","Candle interval",["Auto","1m","5m","15m","30m","1h"],x.interval)}${selectField("cvPriceMode","Current price source",["Prefer live; manual fallback","Live only","Manual only"],x.priceMode)}${field("cvManual","Manual current price",x.manualPrice||0)}${button("cvAnalyze","Analyze red / green volume")}<div id="cvResult"></div></div><div class="subpanel ${view==="Live 2R"?"active":""}"><h3>🔄 Live multi-timeframe 2R incentive tracker</h3>${notice("RED cohorts: 1m-confirmed seller entry → nearest prior close high stop → exact 2R cover target. GREEN cohorts: 1m-confirmed buyer entry → nearest prior close low stop → exact 2R take profit. Major 1h/4h/1D and minor 30m/15m/10m/5m/1m are compared for convergence.")}<div class="field"><label>Timeframes</label><div class="row wrap">${tfChecks}</div></div>${field("cvLiveBars","Recent cohorts / timeframe",lr.cohortBars||12)}<div class="field"><label><input id="cvBrowserAlerts" type="checkbox" ${lr.alerts?"checked":""}> Browser alerts while this app is open</label></div><div class="row"><button class="btn primary grow" id="cvLiveStart">Start / refresh live tracker</button><button class="btn grow" id="cvNotifyPermission">Allow notifications</button></div><div id="cvLiveResult"></div></div><div class="subpanel ${view==="Pattern"?"active":""}"><h3>🧩 Candle-by-Candle Pattern Engine</h3>${notice("<b>How to read:</b> Major risk → Minor risk → Live 2R TP → Long/Short 2R entry → Buy/Sell % + Vol x → Flip zones → Pattern score/prediction. MACD/GEX are confirmation overlays, not the base signal.")}<details open><summary>📘 Key terms / what the numbers mean</summary><div class="details small"><b>Major Buyer Risk</b> — main support/close line for the larger long structure.<br><b>Minor Buyer Risk</b> — newest short-term support from a valid red pullback close.<br><b>Buyer 2R TP</b> — moving long TP: entry + 2 × (entry − buyer risk).<br><br><b>Major Seller Risk</b> — main resistance/close line for the larger short structure.<br><b>Minor Seller Risk</b> — newest short-term resistance from a valid green rebound close.<br><b>Seller 2R TP</b> — moving short TP/cover: entry − 2 × (seller risk − entry).<br><br><b>Long 2R Entry</b> — exact new-long entry giving 2R from the recent low close to recent high close.<br><b>Short 2R Entry</b> — exact new-short entry giving 2R from the recent high close to recent low close.<br><b>Down Flip</b> — seller covers + buyer stops + new long interest beginning to overlap.<br><b>Up Flip</b> — buyer TPs + seller stops + new short interest beginning to overlap.<br><b>Buy % / Sell %</b> — estimated participation inside the candle; both sides exist in every candle.<br><b>Vol x</b> — current candle volume versus typical recent volume for that timeframe.<br><b>Pattern Score</b> — strength/alignment only; read the Prediction for direction.<br><b>1m confirmation</b> — matching 1-minute volume refines higher-timeframe entry pressure when available.</div></details>${notice("Every candle keeps estimated buyer AND seller participation. Manual major risk lines stay fixed while 2R reward lines move with price; latest opposing-color pullbacks create minor risk lines.")}${selectField("cvPatternLogic","Decision logic",["Suggested","Custom","All"],(state.pattern||defaults.pattern).logicMode||"Suggested")}<div id="cvPatternCustom" class="small"><label><input id="cvPatternMacd" type="checkbox" ${(state.pattern||defaults.pattern).customMacd!==false?"checked":""}> MACD</label> &nbsp; <label><input id="cvPatternGex" type="checkbox" ${(state.pattern||defaults.pattern).customGex!==false?"checked":""}> GEX</label></div><div class="card"><div class="kicker">Manual major risk lines · 0 = auto</div>${allTF.map(tf=>`<div class="grid">${field(`pBuy_${tf}`,`${tf} buyer risk`,(((state.pattern||{}).risks||{})[tf]||{}).buyer||0)}${field(`pSell_${tf}`,`${tf} seller risk`,(((state.pattern||{}).risks||{})[tf]||{}).seller||0)}</div>`).join("")}</div>${button("cvPatternStart","Start / refresh candle pattern")}<div id="cvPatternResult"></div></div>`;
  wireSubnav("candle",renderCandleVolume);
  get("cvAnalyze").onclick=async()=>{
    const b=get("cvAnalyze");busy(b,true,"Profiling…");
    try{
      state.candleVolume={ticker:get("cvTicker").value.trim().toUpperCase(),days:+get("cvDays").value,hours:+get("cvHours").value,minutes:+get("cvMinutes").value,interval:get("cvInterval").value,priceMode:get("cvPriceMode").value,manualPrice:+get("cvManual").value};saveState();
      const out=await api("/api/candle-volume/analyze",{method:"POST",body:JSON.stringify({ticker:state.candleVolume.ticker,days:state.candleVolume.days,hours:state.candleVolume.hours,minutes:state.candleVolume.minutes,candle_interval:state.candleVolume.interval,manual_price:state.candleVolume.manualPrice,price_mode:state.candleVolume.priceMode})});
      const r=out.analysis,pi=out.price_info||{},g=r.green_profile||{},red=r.red_profile||{},stx=r.structure||{},rr=r.rr2||{},lp=rr.long||{},sp=rr.short||{};
      const rows=(r.profile_rows||[]).filter(v=>v.total_volume>0).sort((a,b)=>b.total_volume-a.total_volume).slice(0,12).map(v=>`<tr><td>${money(v.price_low,2)}-${money(v.price_high,2)}</td><td>${num(v.green_volume/1e6,1)}M</td><td>${num(v.red_volume/1e6,1)}M</td></tr>`).join("");
      const positioning=r.positioning_2r||{};
      const positioningHtml=(positioning.nodes||[]).map(n=>{
        const tone=n.color==="GREEN"?"good":"bad";
        const planHtml=(label,p)=>{
          if(!p)return `<div class="small">${label}: no valid structure line on the risk side of this node.</div>`;
          const valid=(p.valid_2r!==false && p.target_2r_range_low!=null && p.target_2r_range_high!=null);
          const tp=valid?`2R TP ${money(p.target_2r_range_low,2)}–${money(p.target_2r_range_high,2)}`:`2R TP unavailable · ${esc(p.target_constraint||"support first")}`;
          const floor=p.support_turnaround?`<br><span class="small">Major support floor ${money(p.support_turnaround.level,2)}${p.achievable_rr_to_floor!=null?` · ${num(p.achievable_rr_to_floor,2)}R available to support`:""}${p.selection_reason?` · ${esc(p.selection_reason)}`:""}</span>`:"";
          return card(`${label} structure`,`${money(p.structure_level,2)} · stop ${money(p.stop_range_low,2)}–${money(p.stop_range_high,2)}`,`${tp}${floor}`);
        };
        return `<details><summary>${esc(n.color)} #${n.rank} · ${esc(n.context||"")} · ${num(n.color_volume_pct,1)}% · strength ${num(n.strength,0)}/100</summary><div class="details">`+
          card(n.interpretation||`${n.color} node`,`Entry ${money(n.entry_range_low,2)}–${money(n.entry_range_high,2)}`,`POC ${money(n.poc,2)} · avg ${money(n.weighted_average,2)}`,tone)+
          planHtml("Minor",n.minor_plan)+planHtml("Major",n.major_plan)+`</div></details>`;
      }).join("");
      const clusterRows=(positioning.stacked_order_clusters||[]).slice(0,10).map(c=>`<tr><td>${c.flow_group==="SELL"?"SELL":"BUY / squeeze"}</td><td>${money(c.range_low,2)}-${money(c.range_high,2)}</td><td>${c.stack_count}</td><td>${num(c.weight,1)}</td></tr>`).join("");
      const clustersHtml=clusterRows?`<details><summary>Likely automatic stop / take-profit stacks</summary><div class="details"><table><thead><tr><th>Flow</th><th>Price range</th><th>Stack</th><th>Strength</th></tr></thead><tbody>${clusterRows}</tbody></table></div></details>`:"";
      get("cvResult").innerHTML=card(`${r.ticker} · ${r.candle_interval} candles`,r.dominant_color,`${r.bars} bars · ${money(r.current_price,2)} · ${esc(pi.source||"")}`,r.dominant_color==="GREEN"?"good":r.dominant_color==="RED"?"bad":"warn")+stats([["Green",`${num(r.green_total_volume/1e6,1)}M`],["Red",`${num(r.red_total_volume/1e6,1)}M`],["Green %",`${num(r.green_volume_pct,1)}%`],["Red %",`${num(r.red_volume_pct,1)}%`]])+card("Green majority",`${money(g.range_low,2)} – ${money(g.range_high,2)}`,`POC ${money(g.poc,2)} · weighted avg ${money(g.weighted_average,2)}`,"good")+card("Red majority",`${money(red.range_low,2)} – ${money(red.range_high,2)}`,`POC ${money(red.poc,2)} · weighted avg ${money(red.weighted_average,2)}`,"bad")+notice(`Suggested support/resistance timeframe: <b>${esc(r.recommended_structure_timeframe)}</b> · ${esc(r.structure_timeframe_reason||"")}`)+stats([["Support low",money(stx.support_low,2)],["Low close",money(stx.support_rejection_close,2)],["High close",money(stx.resistance_rejection_close,2)],["Resistance high",money(stx.resistance_high,2)]])+`<h3>Estimated 2R stop / TP positioning</h3>`+notice("Multiple high-volume nodes are kept separately. GREEN nodes are treated as likely long-buyer positioning; RED nodes as likely short/seller positioning. Major SHORTS use a logical prior major run-up resistance and only show a 2R TP if it stays at/above the closest major support turnaround; otherwise the major 2R is marked unavailable instead of projecting negative/below-support. Stops and take-profit bands are inferred, not visible broker orders.")+positioningHtml+clustersHtml+card("LONG 2R",`Buy ≤ ${money(lp.max_entry_for_2r,2)}`,`Stop ${money(lp.stop,2)} · target ${money(lp.target,2)}`,"good")+card("SHORT 2R",`Short ≥ ${money(sp.min_entry_for_2r,2)}`,`Stop ${money(sp.stop,2)} · target ${money(sp.target,2)}`,"bad")+notice(`<b>Current geometry:</b> ${esc(rr.current_status||"WAIT / MIDDLE")}`)+`<div class="card"><div class="kicker">Highest-volume price bins</div><table><thead><tr><th>Price</th><th>Green</th><th>Red</th></tr></thead><tbody>${rows}</tbody></table></div>`;
    }catch(e){get("cvResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
  };

  get("cvNotifyPermission").onclick=async()=>{
    if(!("Notification" in window)){alert("Browser notifications are not supported here.");return;}
    const permission=await Notification.requestPermission();
    alert(permission==="granted"?"Notifications allowed while the PWA is open.":"Notification permission was not granted.");
  };

  async function runLiveRR(){
    const tfs=[...document.querySelectorAll(".cvLiveTF:checked")].map(x=>x.value);
    state.liveRR={timeframes:tfs,cohortBars:Math.max(4,Math.min(30,+get("cvLiveBars").value||12)),alerts:get("cvBrowserAlerts").checked};
    state.candleVolume={...state.candleVolume,ticker:get("cvTicker").value.trim().toUpperCase(),priceMode:get("cvPriceMode").value,manualPrice:+get("cvManual").value};saveState();
    if(!state.candleVolume.ticker||!tfs.length){get("cvLiveResult").innerHTML=notice("Choose ticker and at least one timeframe.","warn");return;}
    try{
      const out=await api("/api/candle-volume/live-rr",{method:"POST",body:JSON.stringify({ticker:state.candleVolume.ticker,timeframes:tfs,cohort_bars:state.liveRR.cohortBars,manual_price:state.candleVolume.manualPrice,price_mode:state.candleVolume.priceMode})});
      const r=out.analysis||{},pi=out.price_info||{},major=r.major||{},minor=r.minor||{};
      const rows=(r.timeframes||[]).filter(v=>v.available).map(v=>{
        const stp=v.seller_tp_band||{},hbs=v.high_buyer_stop_band||{},ns=v.new_seller_2r||{},lse=v.low_seller_entry_band||{},lss=v.low_seller_stop_band||{},lst=v.low_seller_tp_band||{};
        return `<tr><td>${esc(v.timeframe)}</td><td>${num(v.alignment_score,0)}</td><td>${money(stp.center,2)}</td><td>${money(ns.entry_2r,2)}</td><td>${money(ns.stop,2)}</td><td>${money(ns.target_2r,2)}</td><td>${money(lse.center,2)}</td><td>${money(lss.center,2)}</td><td>${money(lst.center,2)}</td><td>${num(v.low_seller_squeeze_score,0)}</td><td>${money(hbs.center,2)}</td><td>${money(v.convergence_center,2)}</td></tr>`;
      }).join("");
      const sellerDetails=(r.timeframes||[]).filter(v=>v.available).map(v=>{
        const ns=v.new_seller_2r||{},lse=v.low_seller_entry_band||{},lss=v.low_seller_stop_band||{},lst=v.low_seller_tp_band||{};
        return `<details><summary>${esc(v.timeframe)} seller detail · fresh ${num(v.fresh_seller_score,0)}/100 · low-short squeeze ${num(v.low_seller_squeeze_score,0)}/100</summary><div class="details">`+
          card("New 2R seller",`Entry ${money(ns.entry_2r,2)}`,`Stop ${money(ns.stop,2)} · target ${money(ns.target_2r,2)} · ${esc(ns.status||"")}`,"bad")+
          (lse.center!=null?card("Low sellers / late shorts",`Entry ${money(lse.low,2)}–${money(lse.high,2)}`,`Stop ${money(lss.low,2)}–${money(lss.high,2)} · 2R TP ${money(lst.low,2)}–${money(lst.high,2)}`,"warn"):notice("No qualifying low-entry seller cohort in the recent bars."))+
          `</div></details>`;
      }).join("");
      const score=+r.master_alignment_score||0;
      get("cvLiveResult").innerHTML=card(r.master_signal||"2R tracker",`${num(score,0)}/100`,`${money(r.current_price,2)} · flip ${money(r.overall_convergence_center,2)} · ${esc(pi.source||"")}`,score>=78?"good":score>=60?"warn":"")+stats([["Major",`${num(major.score,0)}/100`],["Minor",`${num(minor.score,0)}/100`],["New 2R sellers",(r.new_seller_ready_timeframes||[]).length],["Low-short stops",(r.low_seller_stop_near_timeframes||[]).length]])+`<div class="card"><table><thead><tr><th>TF</th><th>Align</th><th>Seller TP</th><th>New short</th><th>New stop</th><th>New TP</th><th>Low-short entry</th><th>Low-short stop</th><th>Low-short TP</th><th>Squeeze</th><th>High-buyer stop</th><th>Flip</th></tr></thead><tbody>${rows}</tbody></table></div>`+sellerDetails+notice(esc(r.method_note||""));
      const now=Date.now();
      const sellerReady=(r.new_seller_ready_timeframes||[]).length;
      const lowStops=(r.low_seller_stop_near_timeframes||[]).length;
      if(state.liveRR.alerts && "Notification" in window && Notification.permission==="granted"){
        const cooled=now-liveRRLastNotify>10*60*1000;
        const crossedFull=score>=78 && liveRRLastScore<78;
        const crossedNear=score>=65 && liveRRLastScore<65 && cooled;
        const sellerCross=sellerReady>liveRRLastSellerReady && sellerReady>0 && cooled;
        const lowStopCross=lowStops>liveRRLastLowStops && lowStops>0 && cooled;
        if(crossedFull || crossedNear || sellerCross || lowStopCross){
          let label=crossedFull?"ALIGNMENT":crossedNear?"near-alignment":sellerCross?"new 2R sellers":"low-seller stop pressure";
          new Notification(`${r.ticker} ${label}`,{body:`${r.master_signal} · ${score.toFixed(0)}/100 · new sellers ${sellerReady} · low-short stops ${lowStops} · flip ${money(r.overall_convergence_center,2)}`,icon:"/assets/icon-192.png"});
          liveRRLastNotify=now;
        }
      }
      liveRRLastScore=score;
      liveRRLastSellerReady=sellerReady;
      liveRRLastLowStops=lowStops;
    }catch(e){get("cvLiveResult").innerHTML=notice(esc(e.message),"error")}
  }
  get("cvLiveStart").onclick=()=>{runLiveRR();if(liveRRTimer)clearInterval(liveRRTimer);liveRRTimer=setInterval(()=>{if(get("page-candle").classList.contains("active"))runLiveRR();},15000);};

  async function runPattern(){
    const tfs=[...document.querySelectorAll(".cvLiveTF:checked")].map(x=>x.value);
    const risks={};
    allTF.forEach(tf=>{risks[tf]={buyer:+get(`pBuy_${tf}`).value||0,seller:+get(`pSell_${tf}`).value||0};});
    state.pattern={logicMode:get("cvPatternLogic").value,customMacd:get("cvPatternMacd").checked,customGex:get("cvPatternGex").checked,risks,planTimeframes:tfs};
    saveState();
    try{
      const out=await api("/api/candle-volume/pattern-live",{method:"POST",body:JSON.stringify({
        ticker:get("cvTicker").value.trim().toUpperCase(),timeframes:tfs,bars:+get("cvLiveBars").value||14,
        manual_price:+get("cvManual").value||0,price_mode:get("cvPriceMode").value,manual_risk_lines:risks,
        plan_timeframes:tfs,logic_mode:state.pattern.logicMode,custom_macd:state.pattern.customMacd,custom_gex:state.pattern.customGex
      })});
      const r=out.analysis||{},plan=r.plan||{};
      const rows=(r.timeframes||[]).filter(x=>x.available).map(x=>{
        const cb=x.current_buyer||{},cs=x.current_seller||{},br=x.buyer_minor_risk||{},sr=x.seller_minor_risk||{};
        return `<tr><td>${esc(x.timeframe)}</td><td>${num(x.pattern_score,0)}</td><td>${money(br.price,2)}</td><td>${money(cb.tp_2r,2)}</td><td>${money(sr.price,2)}</td><td>${money(cs.tp_2r,2)}</td><td>${num(x.buyer_pressure_pct,0)}%</td><td>${num(x.seller_pressure_pct,0)}%</td><td>${num(x.volume_multiple,2)}x</td><td>${esc(x.prediction||"")}</td></tr>`;
      }).join("");
      get("cvPatternResult").innerHTML=
        card(r.pattern_signal||"Pattern",`${num(r.pattern_alignment_score,0)}/100`,`${money(r.current_price,2)} · major ${num(r.major_score,0)} · minor ${num(r.minor_score,0)}`,r.pattern_alignment_score>=70?"good":r.pattern_alignment_score>=55?"warn":"")+
        card(`Plan · ${plan.direction||"WAIT"}`,`Entry ${money(plan.entry,2)}`,`Stop ${money(plan.stop,2)} · 2R target ${money(plan.target_2r,2)} · strongest ${(plan.strongest_timeframes||[]).join(", ")}`,plan.direction==="LONG"?"good":plan.direction==="SHORT"?"bad":"warn")+
        `<div class="card"><table><thead><tr><th>TF</th><th>Score</th><th>Buyer risk</th><th>Buyer TP</th><th>Seller risk</th><th>Seller TP</th><th>Buy</th><th>Sell</th><th>Vol</th><th>Prediction</th></tr></thead><tbody>${rows}</tbody></table></div>`+
        notice(esc(r.method_note||""));
    }catch(e){get("cvPatternResult").innerHTML=notice(esc(e.message),"error")}
  }
  get("cvPatternStart").onclick=runPattern;
}

function pressureCascadeSvg(r){
  const rows=(r.graph_rows||[]);
  if(!rows.length)return "";
  const W=700,H=360,P=42;
  const prices=rows.map(x=>+x.price).filter(Number.isFinite);
  if(!prices.length)return "";
  let lo=Math.min(...prices),hi=Math.max(...prices);
  if(!(hi>lo)){hi=lo+1}
  const pad=(hi-lo)*0.08;
  lo-=pad;hi+=pad;
  const maxStage=Math.max(...rows.map(x=>+x.stage||0),1);
  const x=s=>P+(W-2*P)*(+s/maxStage);
  const y=v=>H-P-(H-2*P)*((+v-lo)/(hi-lo));
  const circles=rows.map(row=>{
    const flow=String(row.flow||"");
    const color=flow==="BUY"?"#2ecc71":flow==="SELL"?"#ff6b81":"#70a1ff";
    const visualWeight=Number.isFinite(+row.weighted_strength)?+row.weighted_strength:(+row.stack_count||1);
    const radius=Math.min(17,4+Math.sqrt(Math.max(1,visualWeight))*1.6);
    return `<circle cx="${x(row.stage).toFixed(1)}" cy="${y(row.price).toFixed(1)}" r="${radius.toFixed(1)}" fill="${color}" fill-opacity=".78"><title>Stage ${row.stage} · ${flow} · ${money(row.price,2)} · stack ${row.stack_count||1}</title></circle>`;
  }).join("");
  const guides=Array.from({length:maxStage+1},(_,i)=>`<line x1="${x(i)}" y1="${P}" x2="${x(i)}" y2="${H-P}" stroke="rgba(255,255,255,.08)"/><text x="${x(i)-12}" y="${H-12}" class="bounce-label">${i===0?"A":`S${i}`}</text>`).join("");
  return `<div class="card"><div class="kicker">2R stack-conversion graph</div><svg class="bounce-chart" viewBox="0 0 ${W} ${H}" role="img">${guides}${circles}</svg><div class="row wrap"><span class="tag">🟢 BUY conversion</span><span class="tag">🔴 SELL conversion</span><span class="tag">🔵 Anchor</span></div></div>`;
}

function cascadeRiskValues(text){
  const out=[];
  String(text||"").replaceAll("$","").replaceAll("%","").split(",").forEach(part=>{
    const n=+part.trim();
    if(Number.isFinite(n)&&n>0&&!out.includes(n))out.push(n);
  });
  return out;
}

function pressureCascadeCandleSvg(r){
  const rows=r.simulated_candles||[];
  if(!rows.length)return notice("No modeled cascade candles were produced.","warn");
  const W=760,H=420,P=48;
  const vals=rows.flatMap(x=>[+x.low,+x.high]).filter(Number.isFinite);
  let lo=Math.min(...vals),hi=Math.max(...vals);
  if(!(hi>lo)){lo-=1;hi+=1}
  const pad=(hi-lo)*0.08;lo-=pad;hi+=pad;
  const x=i=>P+(W-2*P)*((i+.5)/Math.max(rows.length,1));
  const y=v=>H-P-(H-2*P)*((+v-lo)/(hi-lo));
  const bodyW=Math.max(5,Math.min(24,(W-2*P)/Math.max(rows.length,1)*.52));
  const candles=rows.map((c,i)=>{
    const green=String(c.color)==="GREEN";
    const fill=green?"#22c55e":"#ef4444";
    const yy1=y(c.open),yy2=y(c.close),top=Math.min(yy1,yy2),height=Math.max(2,Math.abs(yy1-yy2));
    const title=`Stage ${c.stage} · ${c.color} · O ${num(c.open,2)} H ${num(c.high,2)} L ${num(c.low,2)} C ${num(c.close,2)} · TP hits ${c.tp_hits} · Stop hits ${c.stop_hits} · ${c.wick_reason}`;
    return `<g><line x1="${x(i)}" y1="${y(c.high)}" x2="${x(i)}" y2="${y(c.low)}" stroke="${fill}" stroke-width="2"/><rect x="${x(i)-bodyW/2}" y="${top}" width="${bodyW}" height="${height}" rx="2" fill="${fill}" fill-opacity=".88"><title>${esc(title)}</title></rect></g>`;
  }).join("");
  const labels=rows.map((c,i)=>`<text x="${x(i)-8}" y="${H-12}" class="bounce-label">S${c.stage}</text>`).join("");
  return `<div class="card"><div class="kicker">Modeled stack-transition candles</div><svg class="bounce-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Modeled stack-transition candlesticks">${candles}${labels}</svg><div class="small">🟢 Green = modeled upward body · 🔴 Red = modeled downward body. Lower wicks show BUY conversion rejection of a down move; upper wicks show SELL conversion rejection of an up move. These are scenario candles, not historical exchange candles.</div></div>`;
}

function renderPressureCascadeControls(){
  const el=get("pCascadeResult"); if(!el)return;
  const pc=state.pressureCascade||clone(defaults.pressureCascade);
  const seed=pc.seed;
  if(!seed){el.innerHTML="";return;}
  const count=Math.max(1,Math.floor(+pc.stages||6));
  const specs=[];
  let prev=seed.defaultFirstSide||"SHORT";
  for(let i=1;i<=count;i++){
    const existing=(pc.stageSpecs||[])[i-1]||{};
    const suggested=i===1?prev:(prev==="SHORT"?"LONG":"SHORT");
    const side=existing.side||suggested;
    specs.push({
      side,
      riskText:existing.riskText||((existing.risk_values||[]).join(", "))||"0.03, 0.15, 0.30",
      riskMode:existing.riskMode||existing.risk_mode||"ABSOLUTE"
    });
    prev=side;
  }
  pc.stageSpecs=specs;
  state.pressureCascade=pc;
  if(!state.pressureCascadePresets)state.pressureCascadePresets={};
  saveState();

  const stackTfs=["1m","2m","10m","15m","1h","4h"];
  const presetNames=Object.keys(state.pressureCascadePresets||{}).sort();
  const timeUnit=pc.timeUnit||"Hours";
  const rawWindow=timeUnit==="Minutes"?(+pc.windowMinutesControl||240):(+pc.windowHoursControl||4);
  const rawHalf=timeUnit==="Minutes"?(+pc.halfMinutesControl||60):(+pc.halfHoursControl||1);
  const windowMin=timeUnit==="Minutes"?15:1;
  const windowMax=timeUnit==="Minutes"?1440:72;
  const windowValue=Math.max(windowMin,Math.min(windowMax,rawWindow));
  const halfValue=Math.max(timeUnit==="Minutes"?5:.25,Math.min(windowValue,rawHalf));
  const windowStep=timeUnit==="Minutes"?15:1;
  const halfMin=timeUnit==="Minutes"?5:.25;
  const halfStep=timeUnit==="Minutes"?5:.25;
  const halfMax=Math.max(halfMin,windowValue);
  const auto=pc.autoResult;
  const autoRows=auto&&auto.stage_explanations?(auto.stage_explanations||[]).map(x=>{
    const ref=(x.references||[])[0];
    return `<tr><td>${x.stage}</td><td>${esc(x.side)}</td><td>${x.target_third_pct}%</td><td>${(x.risk_values||[]).map(v=>money(v,3)).join(", ")}</td><td>${num(x.side_incentive_score,0)}/100</td><td>${num(x.target_risk_ladder_pct,0)}%</td><td>${ref?`${esc(ref.candle)} ${money(ref.reference_price,2)}`:"—"}</td><td>${ref?esc(ref.stall_bias||""):"—"}</td><td>${ref?`${num(ref.age_minutes,0)}m`:"—"}</td></tr>`;
  }).join(""):"";
  const norm=auto&&auto.risk_normalization||null;
  const normText=norm&&norm.enabled?`<div class="small"><b>XAU volatility normalization:</b> ${esc(auto.calibration_timeframe||pc.predictionTf||"5m")} ATR ${money(norm.atr||0,3)} · target ${num(100*(norm.atr_fraction||((pc.atrPct??33)/100)),0)}% ATR · ladder ×${num(norm.scale||1,2)}. Saved base risks are unchanged.</div>`:"";
  const autoSummary=auto?`<div class="card"><div class="kicker">Last 33% auto-fill</div>${stats([["Reward line",money(auto.major_reward_line,2)],["33% retrace",money(auto.retrace_33_price,2)],["Liquidity TF",auto.liquidity_timeframe||"—"],["Half-life",`${num(auto.time_half_life_minutes,0)}m`]])}<div class="small">${(auto.third_levels||[]).map(x=>`${x.pct}% corridor ${money(x.price,2)}`).join(" · ")}</div>${normText}${autoRows?`<details><summary>Stage incentive / risk references</summary><div class="details"><table><thead><tr><th>Stage</th><th>Side</th><th>Third</th><th>Risks</th><th>Incentive</th><th>Risk target</th><th>Candle ref</th><th>Stall</th><th>Age</th></tr></thead><tbody>${autoRows}</tbody></table></div></details>`:""}</div>`:"";

  el.innerHTML=
    `<h3>🔁 Stack Conversion Cascade</h3>`+
    notice(`<b>${esc(seed.kind)}</b> · anchor ${money(seed.price,2)}. Every forced buyer/seller keeps an active stop and 2R target until the modeled path crosses one.`)+
    `<div class="card"><div class="kicker">Presets</div><div class="grid">${selectField("pcPreset","Saved preset",["—",...presetNames],"—")}${field("pcPresetName","Save current as","", "text")}</div><div class="row"><button class="btn grow" id="pcLoadPreset">Load preset</button><button class="btn grow" id="pcSavePreset">Save preset</button><button class="btn grow" id="pcDeletePreset">Delete preset</button></div></div>`+
    `<div class="grid">${field("pcStages","Stages",count)}${field("pcTolerance","Merge tolerance ($)",pc.tolerance||0.01)}${selectField("pcPathMode","Path mode",["AUTO","DOWN","UP"],pc.pathMode||"AUTO")}${field("pcReversal","Reversal threshold %",pc.reversalThreshold||60)}</div>`+
    `<div class="card"><div class="kicker">Predictive stack-conversion controls</div><div class="grid">${selectField("pcPredictionTf","Prediction timeframe",["1m","5m","15m","30m"],pc.predictionTf||"5m")}${field("pcAtrPct","XAU ATR risk %",pc.atrPct??33)}${field("pcReserve","Continuation reserve %",pc.reservePct??35)}${field("pcMinCluster","Min reversal cluster %",pc.minClusterPct??10)}<div class="field"><label>Path confirmation</label><label class="tag"><input id="pcSequential" type="checkbox" ${pc.sequential!==false?"checked":""}> Require near-to-far conversion confirmation</label></div></div><div class="small">For XAUUSD, Standard 33% auto-fill scales the effective dollar-risk ladder to recent ATR on this timeframe. The continuation reserve stops a tiny counter-flow cluster from flipping the entire model while unresolved directional inventory remains active.</div><button class="btn grow" id="pcBacktestXau">Walk-forward XAUUSD · 1m / 5m / 15m / 30m</button><div id="pcBacktestOutput"></div></div>`+
    `<div class="card"><div class="kicker">Auto-fill risk assumptions</div><div class="grid">${selectField("pcAutoMode","Auto-fill",["Manual","Standard · 33% Liquidity"],pc.autoMode||"Manual")}${selectField("pcTimeUnit","Time consideration",["Minutes","Hours"],timeUnit)}${selectField("pcMaxAutoRisks","Max risks / stage",["1","2","3","4","5","6","7"],String(pc.maxAutoRisks||4))}</div>`+
      `<div class="field"><label>Liquidity time window · ${timeUnit.toLowerCase()} <b id="pcWindowLabel">${windowValue}</b></label><input id="pcWindow" type="range" min="${windowMin}" max="${windowMax}" step="${windowStep}" value="${windowValue}"></div>`+
      `<div class="field"><label>Time-weight half-life · ${timeUnit.toLowerCase()} <b id="pcHalfLabel">${halfValue}</b></label><input id="pcHalf" type="range" min="${halfMin}" max="${halfMax}" step="${halfStep}" value="${Math.min(halfValue,halfMax)}"></div>`+
      `<div class="small">Standard ladder: $0.03 · $0.05 · $0.075 · $0.15 · $0.30 · $0.60 · $0.75. Recent candles lose weight exponentially. V53 also weights LONG/SHORT incentive: near the 33% retrace, the rebound side gets more incentive and is biased toward the upper end of the allowed risk ladder; the opposite side is suppressed unless stop/TP volume creates a support/resistance stall. A DOWN/flush setup still prefers recent GREEN Open/Close references for SHORT risk; e.g. $10.33 risk reference over a $10.30 assumed stop/entry = $0.03 risk.</div>`+
      `<button class="btn primary grow" id="pcApplyAuto">Apply Standard 33% auto-fill</button><div id="pcAutoStatus"></div></div>`+
    autoSummary+
    `<div class="card"><div class="kicker">Timeframe stop conversions / stack falloff</div><div class="row wrap"><label class="tag"><input id="pcIncludeHits" type="checkbox" ${pc.includeHits!==false?"checked":""}> Convert stop hits</label><label class="tag"><input id="pcMinor" type="checkbox" ${pc.includeMinor!==false?"checked":""}> Minor 1m/2m</label><label class="tag"><input id="pcMajor" type="checkbox" ${pc.includeMajor!==false?"checked":""}> Major 10m/15m/1h/4h</label><label class="tag"><input id="pcRealtime" type="checkbox" ${pc.realtime?"checked":""}> Real-time falloff</label></div><div class="field"><label>Tracked timeframes</label><div class="row wrap">${stackTfs.map(tf=>`<label class="tag"><input class="pcTf" type="checkbox" value="${tf}" ${(pc.timeframes||stackTfs).includes(tf)?"checked":""}> ${tf}</label>`).join("")}</div></div><div class="grid">${field("pcRecentBars","Recent bars / TF",pc.recentBars||240)}${field("pcMinWeight","Min stop weight",pc.minWeight||30)}${selectField("pcStackRefresh","Live refresh",["5","10","30"],String(pc.refresh||10))}</div><button class="btn grow" id="pcAnalyzeStacks">Analyze timeframe stacks / falloff</button><div id="pcStackOutput"></div></div>`+
    specs.map((s,i)=>`<div class="card"><div class="kicker">Stage ${i+1}</div><div class="grid">${selectField(`pcSide_${i}`,`Side`,["SHORT","LONG"],s.side)}${field(`pcRisks_${i}`,`Risk values`,s.riskText,"text")}${selectField(`pcMode_${i}`,`Risk mode`,["ABSOLUTE","PERCENT"],s.riskMode)}</div></div>`).join("")+
    `<div class="row"><button class="btn primary grow" id="pcRun">Calculate cascade</button><button class="btn grow" id="pcClose">Close</button></div><div id="pcOutput"></div>`;

  const syncBasic=()=>{
    pc.stages=Math.max(1,Math.floor(+get("pcStages").value||6));
    pc.tolerance=+get("pcTolerance").value||.01;
    pc.pathMode=get("pcPathMode").value||"AUTO";
    pc.reversalThreshold=Math.max(5,Math.min(95,+get("pcReversal").value||60));
    pc.predictionTf=get("pcPredictionTf").value||"5m";
    pc.atrPct=Math.max(10,Math.min(100,+get("pcAtrPct").value||33));
    pc.reservePct=Math.max(0,Math.min(150,+get("pcReserve").value||0));
    pc.minClusterPct=Math.max(0,Math.min(100,+get("pcMinCluster").value||0));
    pc.sequential=get("pcSequential").checked;
    pc.autoMode=get("pcAutoMode").value||"Manual";
    pc.timeUnit=get("pcTimeUnit").value||"Hours";
    pc.maxAutoRisks=Math.max(1,Math.min(7,+get("pcMaxAutoRisks").value||4));
    const win=+get("pcWindow").value;
    const half=+get("pcHalf").value;
    if(pc.timeUnit==="Minutes"){
      pc.windowMinutesControl=win;pc.halfMinutesControl=half;
    }else{
      pc.windowHoursControl=win;pc.halfHoursControl=half;
    }
    pc.includeHits=get("pcIncludeHits").checked;
    pc.includeMinor=get("pcMinor").checked;
    pc.includeMajor=get("pcMajor").checked;
    pc.realtime=get("pcRealtime").checked;
    pc.timeframes=[...document.querySelectorAll(".pcTf:checked")].map(x=>x.value);
    pc.refresh=+get("pcStackRefresh").value||10;
    pc.recentBars=Math.max(60,Math.min(1200,+get("pcRecentBars").value||240));
    pc.minWeight=+get("pcMinWeight").value||0;
    const currentSpecs=[];
    for(let i=0;i<pc.stages;i++){
      const sideEl=get(`pcSide_${i}`),riskEl=get(`pcRisks_${i}`),modeEl=get(`pcMode_${i}`);
      if(!sideEl||!riskEl||!modeEl)break;
      currentSpecs.push({side:sideEl.value,riskText:riskEl.value,riskMode:modeEl.value});
    }
    if(currentSpecs.length)pc.stageSpecs=currentSpecs;
    state.pressureCascade=pc;saveState();
  };

  get("pcWindow").oninput=()=>{get("pcWindowLabel").textContent=get("pcWindow").value;get("pcHalf").max=get("pcWindow").value};
  get("pcHalf").oninput=()=>{get("pcHalfLabel").textContent=get("pcHalf").value};
  get("pcStages").onchange=()=>{syncBasic();renderPressureCascadeControls()};
  get("pcTimeUnit").onchange=()=>{
    const oldUnit=pc.timeUnit||"Hours";
    const win=+get("pcWindow").value,half=+get("pcHalf").value;
    if(oldUnit==="Minutes"){pc.windowMinutesControl=win;pc.halfMinutesControl=half}
    else{pc.windowHoursControl=win;pc.halfHoursControl=half}
    pc.timeUnit=get("pcTimeUnit").value||"Hours";
    state.pressureCascade=pc;saveState();renderPressureCascadeControls()
  };

  get("pcLoadPreset").onclick=()=>{
    const name=get("pcPreset").value;
    const preset=(state.pressureCascadePresets||{})[name];
    if(!preset)return;
    const liveSeed=pc.seed;
    state.pressureCascade=merge(clone(defaults.pressureCascade),clone(preset));
    state.pressureCascade.seed=liveSeed;
    state.pressureCascade.externalSeeds=[];
    state.pressureCascade.stackSnapshot=null;
    state.pressureCascade.autoResult=null;
    saveState();renderPressureCascadeControls();
  };
  get("pcSavePreset").onclick=()=>{
    syncBasic();
    const name=get("pcPresetName").value.trim();
    if(!name)return;
    const preset={
      stages:pc.stages,tolerance:pc.tolerance,stageSpecs:clone(pc.stageSpecs),
      includeHits:pc.includeHits,includeMinor:pc.includeMinor,includeMajor:pc.includeMajor,
      realtime:pc.realtime,timeframes:clone(pc.timeframes),refresh:pc.refresh,recentBars:pc.recentBars,
      minWeight:pc.minWeight,pathMode:pc.pathMode,reversalThreshold:pc.reversalThreshold,
      predictionTf:pc.predictionTf,atrPct:pc.atrPct,reservePct:pc.reservePct,minClusterPct:pc.minClusterPct,sequential:pc.sequential,
      autoMode:pc.autoMode,timeUnit:pc.timeUnit,windowMinutesControl:pc.windowMinutesControl,
      halfMinutesControl:pc.halfMinutesControl,windowHoursControl:pc.windowHoursControl,
      halfHoursControl:pc.halfHoursControl,maxAutoRisks:pc.maxAutoRisks
    };
    state.pressureCascadePresets[name]=preset;saveState();renderPressureCascadeControls();
  };
  get("pcDeletePreset").onclick=()=>{
    const name=get("pcPreset").value;
    if(name==="—")return;
    delete state.pressureCascadePresets[name];saveState();renderPressureCascadeControls();
  };

  get("pcApplyAuto").onclick=runPressureCascadeAutofill;
  get("pcBacktestXau").onclick=runXauCascadeBacktest;
  get("pcAnalyzeStacks").onclick=()=>runPressureStackTracker(true);
  get("pcRealtime").onchange=()=>{
    syncBasic();
    if(pressureStackTimer){clearInterval(pressureStackTimer);pressureStackTimer=null}
    if(pc.realtime){
      runPressureStackTracker(true);
      pressureStackTimer=setInterval(()=>{if(get("page-pressure").classList.contains("active"))runPressureStackTracker(true)},Math.max(5,+get("pcStackRefresh").value||10)*1000);
    }
  };
  get("pcRun").onclick=runPressureCascade;
  get("pcClose").onclick=()=>{
    if(pressureStackTimer){clearInterval(pressureStackTimer);pressureStackTimer=null}
    state.pressureCascade={...clone(defaults.pressureCascade)};
    saveState();renderPressureCascadeControls()
  };
  if(pc.realtime&&!pressureStackTimer){
    pressureStackTimer=setInterval(()=>{if(get("page-pressure").classList.contains("active"))runPressureStackTracker(true)},Math.max(5,+pc.refresh||10)*1000);
  }
}

async function runXauCascadeBacktest(){
  const pc=state.pressureCascade||defaults.pressureCascade,out=get("pcBacktestOutput"),btn=get("pcBacktestXau");
  if(!out)return;
  busy(btn,true,"Backtesting XAUUSD…");
  out.innerHTML=notice("Running chronological XAUUSD walk-forward validation. Parameters are selected before the final untouched test segment; hidden broker stop books are not assumed observable.");
  try{
    const r=await api("/api/pressure/cascade-backtest",{method:"POST",body:JSON.stringify({period:"7d",optimize:true,max_anchors_per_tf:700})});
    if(!r.available)throw new Error(r.reason||"XAUUSD backtest unavailable.");
    const b=r.baseline_test||{},t=r.tuned_test||{},order=["1m","5m","15m","30m"];
    const rows=order.filter(tf=>b[tf]||t[tf]).map(tf=>{
      const x=b[tf]||{},y=t[tf]||{};
      return `<tr><td>${tf}</td><td>${y.modeled_conversion_points||0}</td><td>${num(100*(x.level_touch_rate||0),1)}%</td><td>${num(100*(x.direction_accuracy||0),1)}%</td><td>${num(100*(y.level_touch_rate||0),1)}%</td><td>${num(100*(y.direction_accuracy||0),1)}%</td><td>${num(100*(y.full_path_rate||0),1)}%</td><td>${num(100*(y.reversal_precision_proxy||0),1)}%</td></tr>`;
    }).join("");
    const better=!!r.should_apply_tuned;
    const p=r.tuned_parameters||{};
    if(better){
      pc.reversalThreshold=Math.round(100*(+p.reversal_threshold||.60));
      pc.atrPct=Math.round(100*(+p.atr_fraction||.33));
      pc.reservePct=Math.round(100*(+p.continuation_reserve_factor||.35));
      pc.minClusterPct=Math.round(100*(+p.min_reversal_cluster_share||.10));
      pc.sequential=p.sequential_confirmation!==false;
      state.pressureCascade=pc;saveState();
      if(get("pcReversal"))get("pcReversal").value=pc.reversalThreshold;
      if(get("pcAtrPct"))get("pcAtrPct").value=pc.atrPct;
      if(get("pcReserve"))get("pcReserve").value=pc.reservePct;
      if(get("pcMinCluster"))get("pcMinCluster").value=pc.minClusterPct;
      if(get("pcSequential"))get("pcSequential").checked=pc.sequential;
    }
    out.innerHTML=stats([["Legacy test score",num(100*(r.baseline_score||0),1)+"%"],["Tuned test score",num(100*(r.tuned_score||0),1)+"%"],["Change",num(100*(r.score_improvement||0),1)+" pts"],["Rows",r.source_rows_1m||0]])+
      `<div class="card"><table><thead><tr><th>TF</th><th>Points</th><th>Legacy touch</th><th>Legacy dir</th><th>Tuned touch</th><th>Tuned dir</th><th>Full path</th><th>Tuned reversal</th></tr></thead><tbody>${rows}</tbody></table></div>`+
      (better?notice(`Untouched-test cross-timeframe gate passed. Applied threshold ${pc.reversalThreshold}%, XAU ATR spacing ${pc.atrPct}%, reserve ${pc.reservePct}%, min reversal cluster ${pc.minClusterPct}% and path-order confirmation. Save the profile if you want these settings permanent.`,"good"):notice("The tuned candidate did not pass the untouched-test cross-timeframe improvement gate, so your current controls were not changed.","warn"))+
      `<div class="small">${esc(r.split||"")} · ${esc(r.method_note||"")}</div>`;
  }catch(e){out.innerHTML=notice(esc(e.message),"error")}finally{busy(btn,false)}
}

async function runPressureCascadeAutofill(){
  const pc=state.pressureCascade||defaults.pressureCascade,seed=pc.seed;
  if(!seed||!get("pcAutoStatus"))return;
  pc.autoMode=get("pcAutoMode").value||"Manual";
  pc.timeUnit=get("pcTimeUnit").value||"Hours";
  pc.maxAutoRisks=Math.max(1,Math.min(7,+get("pcMaxAutoRisks").value||4));
  const win=+get("pcWindow").value,half=+get("pcHalf").value;
  if(pc.timeUnit==="Minutes"){pc.windowMinutesControl=win;pc.halfMinutesControl=half}
  else{pc.windowHoursControl=win;pc.halfHoursControl=half}
  pc.stages=Math.max(1,Math.floor(+get("pcStages").value||6));
  state.pressureCascade=pc;saveState();
  if(pc.autoMode!=="Standard · 33% Liquidity"){
    get("pcAutoStatus").innerHTML=notice("Choose Standard · 33% Liquidity first.","warn");return;
  }
  get("pcAutoStatus").innerHTML=notice("Scoring recent candle opens/closes, 33% structure, liquidity, weighted stops and time decay…");
  try{
    const pr=state.pressure||defaults.pressure;
    const r=await api("/api/pressure/cascade-autofill",{method:"POST",body:JSON.stringify({
      ticker:pr.ticker||"",anchor_price:+seed.price,anchor_kind:seed.kind,
      stage_count:pc.stages,time_window_value:win,time_window_unit:pc.timeUnit,
      time_half_life_value:half,max_risks_per_stage:pc.maxAutoRisks,
      manual_price:pr.manualPrice||0,price_mode:pr.priceMode||"Prefer live; manual fallback",
      bins:pr.bins||28,calibration_timeframe:pc.predictionTf||"5m",volatility_normalize_xau:true,xau_atr_fraction:(pc.atrPct??33)/100
    })});
    const a=r.analysis||{};
    if(!a.available)throw new Error(a.reason||"Auto-fill unavailable.");
    pc.stageSpecs=(a.stage_specs||[]).map(s=>({side:s.side,riskText:(s.risk_values||[]).join(", "),riskMode:"ABSOLUTE"}));
    pc.autoResult=a;
    state.pressureCascade=pc;saveState();
    renderPressureCascadeControls();
  }catch(e){get("pcAutoStatus").innerHTML=notice(esc(e.message),"error")}
}

async function runPressureStackTracker(autoCascade=false){
  const pc=state.pressureCascade||defaults.pressureCascade,seed=pc.seed;
  if(!seed||!get("pcStackOutput"))return;
  const tfs=[...document.querySelectorAll(".pcTf:checked")].map(x=>x.value);
  pc.includeHits=get("pcIncludeHits").checked;
  pc.includeMinor=get("pcMinor").checked;
  pc.includeMajor=get("pcMajor").checked;
  pc.realtime=get("pcRealtime").checked;
  pc.timeframes=tfs;
  pc.refresh=+get("pcStackRefresh").value||10;
  pc.recentBars=Math.max(60,Math.min(1200,+get("pcRecentBars").value||240));
  pc.minWeight=+get("pcMinWeight").value||0;
  pc.tolerance=+get("pcTolerance").value||0.01;
  state.pressureCascade=pc;saveState();
  const out=get("pcStackOutput");
  out.innerHTML=notice("Re-analyzing 1m / 2m / 10m / 15m / 1h / 4h stacks and weighted stops…");
  try{
    const prev=pc.realtime&&pc.stackSnapshot?pc.stackSnapshot:null;
    const r=await api("/api/pressure/stack-tracker",{method:"POST",body:JSON.stringify({
      ticker:(state.pressure||{}).ticker||"",
      timeframes:tfs,recent_bars:pc.recentBars,bins:(state.pressure||{}).bins||28,
      manual_price:(state.pressure||{}).manualPrice||0,price_mode:(state.pressure||{}).priceMode||"Prefer live; manual fallback",
      merge_tolerance:pc.tolerance,previous_snapshot:prev,previous_spot:prev?prev.spot:null
    })});
    const a=r.analysis||{};
    let seeds=(a.triggered_stop_seeds||[]).filter(s=>(+s.weight||0)>=pc.minWeight);
    seeds=seeds.filter(s=>(s.scope!=="MINOR"||pc.includeMinor)&&(s.scope!=="MAJOR"||pc.includeMajor));
    pc.externalSeeds=pc.includeHits?seeds:[];
    pc.stackSnapshot={spot:a.spot,aggregate_clusters:a.aggregate_clusters||[]};
    state.pressureCascade=pc;saveState();

    const stops=(a.weighted_stops||[]).map(s=>`<tr><td>${esc(s.timeframe)}</td><td>${esc(s.scope)}</td><td>${money(s.price,2)}</td><td>${esc(s.conversion_flow)}</td><td>${num(s.weighted_strength,1)}</td><td>${esc(s.status)}</td><td>${num(s.distance_pct,2)}%</td></tr>`).join("");
    const fall=(pc.realtime?a.live_stack_falloff:a.bar_stack_falloff||[]).slice(0,40).map(s=>`<tr><td>${esc(s.timeframe||(s.timeframes||[]).join(","))}</td><td>${money(s.price,2)}</td><td>${num(s.weighted_strength,1)}</td><td>${s.previous_strength==null?"—":num(s.previous_strength,1)}</td><td>${s.falloff_pct==null?"—":`${num(s.falloff_pct,1)}%`}</td><td>${esc(s.falloff_state||"")}</td></tr>`).join("");
    const clusters=(a.weighted_stop_clusters||[]).map(s=>`<tr><td>${money(s.price,2)}</td><td>${esc(s.effect)}</td><td>${num(s.weighted_strength,1)}</td><td>${num(s.buy_weight,1)}</td><td>${num(s.sell_weight,1)}</td><td>${(s.timeframes||[]).join(",")}</td><td>${s.hit?"HIT":"ACTIVE"}</td></tr>`).join("");
    out.innerHTML=stats([["Spot",money(a.spot,2)],["Stops",(a.weighted_stops||[]).length],["Stop clusters",(a.weighted_stop_clusters||[]).length],["New conversions",seeds.length]])+
      `<details open><summary>Weighted stops</summary><div class="details"><table><thead><tr><th>TF</th><th>Scope</th><th>Price</th><th>Flow</th><th>Weight</th><th>Status</th><th>Dist</th></tr></thead><tbody>${stops}</tbody></table></div></details>`+
      `<details><summary>Cross-timeframe stop clusters</summary><div class="details"><table><thead><tr><th>Price</th><th>Effect</th><th>Weight</th><th>Buy</th><th>Sell</th><th>TFs</th><th>Status</th></tr></thead><tbody>${clusters}</tbody></table></div></details>`+
      `<details><summary>Stack falloff / build</summary><div class="details"><table><thead><tr><th>TF</th><th>Price</th><th>Now</th><th>Prior</th><th>Falloff</th><th>State</th></tr></thead><tbody>${fall}</tbody></table></div></details>`+
      (seeds.length?notice(`${seeds.length} weighted stop conversion(s) will seed the next matching LONG/SHORT stage.`,"good"):"");
    if(autoCascade&&pc.includeHits&&seeds.length)await runPressureCascade();
  }catch(e){out.innerHTML=notice(esc(e.message),"error")}
}

async function runPressureCascade(){
  const pc=state.pressureCascade||defaults.pressureCascade,seed=pc.seed;
  if(!seed)return;
  const count=Math.max(1,Math.floor(+get("pcStages").value||6));
  const specs=[];
  for(let i=0;i<count;i++){
    specs.push({
      side:get(`pcSide_${i}`).value,
      risk_values:cascadeRiskValues(get(`pcRisks_${i}`).value),
      risk_mode:get(`pcMode_${i}`).value
    });
  }
  pc.stages=count;pc.tolerance=+get("pcTolerance").value||0.01;
  pc.pathMode=get("pcPathMode")?get("pcPathMode").value:(pc.pathMode||"AUTO");
  pc.reversalThreshold=Math.max(5,Math.min(95,+get("pcReversal").value||60));
  pc.predictionTf=get("pcPredictionTf")?get("pcPredictionTf").value:(pc.predictionTf||"5m");
  pc.atrPct=Math.max(10,Math.min(100,+((get("pcAtrPct")&&get("pcAtrPct").value)||pc.atrPct||33)));
  pc.reservePct=Math.max(0,Math.min(150,+((get("pcReserve")&&get("pcReserve").value)||pc.reservePct||0)));
  pc.minClusterPct=Math.max(0,Math.min(100,+((get("pcMinCluster")&&get("pcMinCluster").value)||pc.minClusterPct||0)));
  pc.sequential=get("pcSequential")?get("pcSequential").checked:pc.sequential!==false;
  pc.includeHits=get("pcIncludeHits")?get("pcIncludeHits").checked:pc.includeHits;
  pc.stageSpecs=specs.map(s=>({side:s.side,riskText:s.risk_values.join(", "),riskMode:s.risk_mode}));
  state.pressureCascade=pc;saveState();
  const out=get("pcOutput");out.innerHTML=notice("Calculating every 2R conversion branch…");
  try{
    const r=await api("/api/pressure/cascade",{method:"POST",body:JSON.stringify({
      anchor_price:+seed.price,anchor_kind:seed.kind,stages:specs,merge_tolerance:pc.tolerance,rr_multiple:2,
      external_seeds:pc.includeHits?(pc.externalSeeds||[]):[],
      path_mode:pc.pathMode||"AUTO",reversal_threshold:(pc.reversalThreshold||60)/100,
      continuation_reserve_factor:(pc.reservePct??35)/100,min_reversal_cluster_share:(pc.minClusterPct??10)/100,
      sequential_confirmation:pc.sequential!==false
    })});
    const stages=(r.stages||[]).map(s=>`<tr><td>${s.stage}</td><td>${esc(s.side)}</td><td>${esc(s.path_direction)}</td><td>${esc(s.next_direction)}</td><td>${s.entry_count}</td><td>${s.cohort_count}</td><td>${s.resolved_count}</td><td>${s.tp_hits}</td><td>${s.stop_hits}</td><td>${num(s.buy_conversion_weight,2)}</td><td>${num(s.sell_conversion_weight,2)}</td><td>${money(s.dominant_price,2)}</td><td>${s.reversal?"YES":"NO"}</td></tr>`).join("");
    const buy=(r.overall_buy_clusters||[]).sort((a,b)=>(+b.weighted_strength||0)-(+a.weighted_strength||0)).slice(0,20).map(c=>`<tr><td>${money(c.center,2)}</td><td>${c.stack_count}</td><td>${num(c.weighted_strength||c.stack_count,2)}</td><td>${(c.stages||[]).join(",")}</td></tr>`).join("");
    const sell=(r.overall_sell_clusters||[]).sort((a,b)=>(+b.weighted_strength||0)-(+a.weighted_strength||0)).slice(0,20).map(c=>`<tr><td>${money(c.center,2)}</td><td>${c.stack_count}</td><td>${num(c.weighted_strength||c.stack_count,2)}</td><td>${(c.stages||[]).join(",")}</td></tr>`).join("");
    const cohorts=(r.cohorts||[]).slice(0,500).map(c=>`<tr><td>${c.stage}</td><td>${esc(c.side)}</td><td>${money(c.entry,2)}</td><td>${num(c.risk_distance,4)}</td><td>${money(c.stop,2)}</td><td>${money(c.target_2r,2)}</td><td>${esc(c.resolution||"UNRESOLVED")}</td><td>${c.resolution_price==null?"—":money(c.resolution_price,2)}</td><td>${num(c.weight||1,2)}</td><td>${esc(c.entry_source||"")}</td></tr>`).join("");
    const open=(r.active_cohorts_end||[]).slice(0,300).map(c=>`<tr><td>${c.stage}</td><td>${esc(c.side)}</td><td>${money(c.entry,2)}</td><td>${money(c.stop,2)}</td><td>${money(c.target_2r,2)}</td><td>${num(c.weight,2)}</td><td>${esc(c.entry_source||"")}</td></tr>`).join("");
    const compression=r.compressed_paths?notice(`Large branch sets were weight-preserving compressed so all ${r.requested_stage_count||r.stage_count} requested stages could continue.`,"warn"):"";
    out.innerHTML=pressureCascadeCandleSvg(r)+compression+
      `<details><summary>Conversion-point graph</summary><div class="details">${pressureCascadeSvg(r)}</div></details>`+
      `<div class="card"><div class="kicker">Stage-by-stage path resolution</div><table><thead><tr><th>Stage</th><th>New side</th><th>Path</th><th>Next</th><th>Entries</th><th>New cohorts</th><th>Resolved</th><th>TP</th><th>Stops</th><th>BUY wt</th><th>SELL wt</th><th>Most stack</th><th>Reverse</th></tr></thead><tbody>${stages}</tbody></table></div>`+
      `<div class="grid"><div class="card"><div class="kicker">BUY conversion stacks</div><table><thead><tr><th>Price</th><th>Stack</th><th>Weighted</th><th>Stages</th></tr></thead><tbody>${buy}</tbody></table></div><div class="card"><div class="kicker">SELL conversion stacks</div><table><thead><tr><th>Price</th><th>Stack</th><th>Weighted</th><th>Stages</th></tr></thead><tbody>${sell}</tbody></table></div></div>`+
      `<details><summary>Still-active unresolved stops / 2R targets (${(r.active_cohorts_end||[]).length})</summary><div class="details"><table><thead><tr><th>Born</th><th>Side</th><th>Entry</th><th>Stop</th><th>2R</th><th>Weight</th><th>Source</th></tr></thead><tbody>${open}</tbody></table></div></details>`+
      `<details><summary>Generated equations / cohorts</summary><div class="details"><table><thead><tr><th>S</th><th>Side</th><th>Entry</th><th>Risk</th><th>Stop</th><th>2R TP</th><th>Resolution</th><th>Hit price</th><th>Weight</th><th>Source</th></tr></thead><tbody>${cohorts}</tbody></table></div></details>${notice(esc(r.method_note||""))}`;
  }catch(e){out.innerHTML=notice(esc(e.message),"error")}
}

function renderExitAutoResult(){
  const out=get("eAutoResult");
  if(!out)return;
  if(!exitSuite||!exitSuite.available){
    out.innerHTML=exitSuite?notice(esc(exitSuite.reason||"EXIT plan unavailable."),"error"):"";
    return;
  }
  const x=state.exit||defaults.exit;
  const scenario=x.scenario||"NO_BREAKOUT";
  const risk=x.risk||"MEDIUM";
  const plan=(((exitSuite.scenarios||{})[scenario]||{})[risk])||{};
  const s=plan.summary||{};
  const rows=(plan.rows||[]).map(r=>`<tr${r.is_66_line?' class="good-row"':''}><td>${num(r.range_position_pct,0)}%</td><td>${money(r.price,2)}</td><td>${num(r.sell_pct,1)}%</td><td>${num(r.shares,4)}</td><td>${money(r.proceeds,2)}</td><td>${r.is_66_line?"YES":""}</td><td>${esc(r.reference||"")}</td></tr>`).join("");
  const compare=Object.entries(((exitSuite.scenarios||{})[scenario]||{})).map(([rk,p])=>{
    const z=p.summary||{};
    return `<tr><td>${esc(rk)}</td><td>${money(z.range_low,2)}</td><td>${money(z.range_66,2)}</td><td>${money(z.range_high,2)}</td><td>${money(z.average_exit_price,2)}</td><td>${money(z.proceeds,2)}</td></tr>`;
  }).join("");
  const pnl=s.estimated_pnl==null?"—":`${money(s.estimated_pnl,2)} (${num(s.estimated_pnl_pct,2)}%)`;
  out.innerHTML=
    stats([
      ["Spot",money(exitSuite.spot,2)],
      ["Pressure",`${num(exitSuite.pressure_score,1)} · ${exitSuite.pressure_bias||""}`],
      ["Resistance",money((exitSuite.nearest_major_resistance||{}).price,2)],
      ["66% line",money(s.range_66,2)]
    ])+
    card(plan.risk_label||risk,money(s.average_exit_price,2),`Range ${money(s.range_low,2)}–${money(s.range_high,2)} · proceeds ${money(s.proceeds,2)} · P/L ${pnl}`,risk==="LOW"?"good":risk==="MEDIUM"?"warn":"")+
    notice(esc(plan.explanation||""))+
    `<div class="card"><div class="kicker">Sell schedule</div><table><thead><tr><th>Range %</th><th>Exit</th><th>Sell %</th><th>Shares</th><th>Proceeds</th><th>66%</th><th>Pressure reference</th></tr></thead><tbody>${rows}</tbody></table></div>`+
    `<details><summary>Compare Low / Medium / High</summary><div class="details"><table><thead><tr><th>Risk</th><th>Low</th><th>66%</th><th>High</th><th>Avg exit</th><th>Proceeds</th></tr></thead><tbody>${compare}</tbody></table></div></details>`+
    notice(esc(exitSuite.method_note||""));
}

async function analyzeExit(){
  const b=get("eAnalyze");
  busy(b,true,"Analyzing…");
  try{
    state.exit={
      ...(state.exit||defaults.exit),
      ticker:get("eTicker").value.trim().toUpperCase(),
      shares:+get("eShares").value,
      averageCost:+get("eAvg").value,
      interval:get("eInterval").value,
      sessions:+get("eSessions").value,
      bins:+get("eBins").value,
      priceMode:get("ePriceMode").value,
      manualPrice:+get("eManual").value,
      useGex:get("eGex").checked,
      scenario:get("eScenario").value,
      risk:get("eRisk").value,
    };
    saveState();
    const r=await api("/api/exit/auto",{method:"POST",body:JSON.stringify({
      ticker:state.exit.ticker,shares:state.exit.shares,average_cost:state.exit.averageCost,
      interval:state.exit.interval,lookback_sessions:state.exit.sessions,bins:state.exit.bins,
      manual_price:state.exit.manualPrice,price_mode:state.exit.priceMode,use_gex:state.exit.useGex
    })});
    exitSuite=r.exit_suite||{};
    renderExitAutoResult();
  }catch(e){
    get("eAutoResult").innerHTML=notice(esc(e.message),"error");
  }finally{
    busy(b,false);
  }
}

function renderExitManualResult(){
  const out=get("eManualResult");
  if(!out)return;
  const r=exitManualResult;
  if(!r){out.innerHTML="";return}
  if(!r.available){out.innerHTML=notice(esc(r.reason||"Manual plan unavailable."),"error");return}
  const rows=(r.rows||[]).map(x=>`<tr${x.is_66_line?' class="good-row"':''}><td>${esc(x.range_label||"")}</td><td>${num(x.range_position_pct,0)}%</td><td>${money(x.price,2)}</td><td>${num(x.sell_pct,1)}%</td><td>${num(x.shares,4)}</td><td>${x.is_66_line?"YES":""}</td></tr>`).join("");
  out.innerHTML=
    stats([
      ["Scheduled",num(r.shares_scheduled,4)],
      ["Unscheduled",num(r.shares_unscheduled,4)],
      ["Avg exit",money(r.average_exit_price,2)],
      ["Proceeds",money(r.proceeds,2)]
    ])+
    `<div class="card"><div class="kicker">Manual sell schedule</div><table><thead><tr><th>Range</th><th>Range %</th><th>Exit</th><th>Portfolio sell %</th><th>Shares</th><th>66%</th></tr></thead><tbody>${rows}</tbody></table></div>`+
    notice(esc(r.method_note||""));
}

async function calculateExitManual(){
  const x=state.exit||defaults.exit;
  const count=Math.max(1,Math.min(8,+get("eManualCount").value||2));
  const ranges=[];
  for(let i=0;i<count;i++){
    ranges.push({
      label:`Range ${i+1}`,
      low:+get(`eMlow_${i}`).value,
      high:+get(`eMhigh_${i}`).value,
      percent:+get(`eMpct_${i}`).value
    });
  }
  x.manualCount=count;
  x.normalize=get("eNormalize").checked;
  x.manualRanges=ranges.map(r=>({low:r.low,high:r.high,percent:r.percent}));
  state.exit=x;saveState();
  const out=get("eManualResult");out.innerHTML=notice("Calculating manual EXIT schedule…");
  try{
    exitManualResult=await api("/api/exit/manual",{method:"POST",body:JSON.stringify({
      shares:+get("eShares").value,
      average_cost:+get("eAvg").value,
      ranges,
      normalize_to_100:x.normalize
    })});
    renderExitManualResult();
  }catch(e){out.innerHTML=notice(esc(e.message),"error")}
}

function renderExit(){
  const x=state.exit||defaults.exit,el=get("page-exit");
  const view=((state.ui||{}).exit)||"Auto";
  const base=exitSuite&&exitSuite.available?+exitSuite.spot:(+x.manualPrice||+x.averageCost||1);
  const count=Math.max(1,Math.min(8,+x.manualCount||2));
  const ranges=[];
  for(let i=0;i<count;i++){
    const old=(x.manualRanges||[])[i]||{};
    ranges.push({
      low:+old.low>0?+old.low:base*(1+.02*i),
      high:+old.high>0?+old.high:base*(1+.03*(i+1)),
      percent:Number.isFinite(+old.percent)?+old.percent:(count===2?50:100/count)
    });
  }
  x.manualRanges=ranges;x.manualCount=count;state.exit=x;saveState();

  el.innerHTML=`
    <h2>🚪 EXIT Calculator</h2>
    ${notice("<b>How to read:</b> Analyze Volume Pressure → choose No Breakout or Breakout → choose Low / Medium / High exit risk → review the 66% heavy line → or use Manual Ranges.")}
    <details><summary>📘 EXIT Calculator guide</summary><div class="details small">
      <b>Low exit risk</b> sells more shares earlier. <b>High exit risk</b> leaves more shares for upper levels and can leave more unsold if price reverses.<br><br>
      <b>No Breakout</b> completes the exit at/before nearest meaningful resistance. <b>Breakout</b> can use later supply/stacks, 1.5R/2R, recent-high squeeze/TP structure and optional GEX.<br><br>
      <b>66% line</b> is always the single heaviest automatic sell allocation. This keeps the planned average sale in the upper-middle of the range without depending on the absolute top.<br><br>
      <b>Manual range</b> uses 15% at the low, 20% at 33%, <b>45% at 66%</b>, and 20% at the range high.
    </div></details>
    ${field("eTicker","Ticker",x.ticker,"text")}
    <div class="grid">${field("eShares","Shares to exit",x.shares)}${field("eAvg","Average cost (optional)",x.averageCost)}</div>
    ${selectField("eInterval","Pressure timeframe",["5m","15m","30m","1h"],x.interval||"15m")}
    <div class="grid">${field("eSessions","Recent sessions",x.sessions)}${field("eBins","Price bins",x.bins)}</div>
    ${selectField("ePriceMode","Current price source",["Prefer live; manual fallback","Live only","Manual only"],x.priceMode||"Prefer live; manual fallback")}
    ${field("eManual","Manual current price",x.manualPrice||0)}
    <div class="field"><label><input id="eGex" type="checkbox" ${x.useGex!==false?"checked":""}> Include GEX levels</label></div>

    ${subnav("exit",["Auto","Manual"],"Auto")}
    ${view==="Auto"?`<h3>Auto Volume-Pressure Exit</h3>
      <div class="grid">${selectField("eScenario","Scenario",["NO_BREAKOUT","BREAKOUT"],x.scenario||"NO_BREAKOUT")}${selectField("eRisk","Exit risk",["LOW","MEDIUM","HIGH"],x.risk||"MEDIUM")}</div>
      ${button("eAnalyze","Analyze EXIT plans")}<div id="eAutoResult"></div>`:`<h3>Manual Ranges</h3>
      <div class="grid">${field("eManualCount","Number of ranges",count)}<div class="field"><label><input id="eNormalize" type="checkbox" ${x.normalize!==false?"checked":""}> Normalize range % to exit 100%</label></div></div>
      <div id="eManualRanges">${ranges.map((r,i)=>`<div class="card"><div class="kicker">Range ${i+1}</div><div class="grid">${field(`eMlow_${i}`,"Low",r.low)}${field(`eMhigh_${i}`,"High",r.high)}${field(`eMpct_${i}`,"Shares %",r.percent)}</div><div class="small">15% at low · 20% at 33% · <b>45% at 66%</b> · 20% at high</div></div>`).join("")}</div>
      ${button("eManualCalc","Calculate manual EXIT")}<div id="eManualResult"></div>`}`;

  wireSubnav("exit",renderExit);
  if(get("eAnalyze")){
    get("eAnalyze").onclick=analyzeExit;
    get("eScenario").onchange=()=>{x.scenario=get("eScenario").value;state.exit=x;saveState();renderExitAutoResult()};
    get("eRisk").onchange=()=>{x.risk=get("eRisk").value;state.exit=x;saveState();renderExitAutoResult()};
    if(exitSuite)renderExitAutoResult();
  }
  if(get("eManualCount")){
    get("eManualCount").onchange=()=>{x.manualCount=Math.max(1,Math.min(8,+get("eManualCount").value||2));state.exit=x;saveState();renderExit()};
    get("eManualCalc").onclick=calculateExitManual;
    if(exitManualResult)renderExitManualResult();
  }
}

function renderPressure(){
  const x=state.pressure||defaults.pressure,el=get("page-pressure");
  const view=((state.ui||{}).pressure)||"Overview";
  if(view==="Cascade"){
    el.innerHTML=`<h2>🧱 Volume Pressure</h2>${subnav("pressure",["Overview","Cascade"],"Overview")}<h3>🔁 Stack Conversion Cascade</h3><div id="pCascadeResult"></div>`;
    wireSubnav("pressure",renderPressure);
    if(state.pressureCascade&&state.pressureCascade.seed)renderPressureCascadeControls();
    else get("pCascadeResult").innerHTML=notice("Run Pressure Overview and choose an upside/downside stack first, or load a saved cascade seed.","warn");
    return;
  }
  el.innerHTML=`
    <h2>🧱 Volume Pressure</h2>
    ${subnav("pressure",["Overview","Cascade"],"Overview")}
    ${notice("<b>How to read:</b> Bias/Pressure → POC → Demand/Supply strength → LONG/SHORT 2R plan → Stop/TP stacks → Recent-high positioning → Simulation/GEX.")}
    <details open><summary>📘 Detailed Volume Pressure guide</summary><div class="details small">
      <b>Pressure Score</b> — positive favors estimated buyer pressure; negative favors estimated seller pressure. Magnitude is strength, not probability.<br>
      <b>Confidence</b> — how consistently the model inputs agree.<br><br>
      <b>POC</b> — busiest recency-weighted estimated volume bin.<br>
      <b>Buy/Sell Balance</b> — inferred aggressive-flow balance from OHLCV, not true brokerage order flow.<br><br>
      <b>Demand</b> — high-volume area with stronger estimated buy pressure; possible support/incentive zone.<br>
      <b>Supply</b> — high-volume area with stronger estimated sell pressure; possible resistance/incentive zone.<br>
      <b>Volume Strength</b> — bin volume relative to the strongest bin.<br>
      <b>Zone Strength</b> — volume concentration plus directional imbalance.<br>
      <b>Fallback zone</b> — nearest usable volume node when no ideal peak-filter zone exists; use more caution.<br><br>
      <b>Entry Zone</b> — preferred demand zone for LONG or supply zone for SHORT.<br>
      <b>Stop</b> — structural invalidation with ATR buffer.<br>
      <b>1.5R / 2R</b> — mathematical reward targets from modeled risk.<br><br>
      <b>BUY / Squeeze</b> — short stops and/or short-cover TPs overlap, creating buy pressure.<br>
      <b>SELL / Flush</b> — long stops and/or long TPs overlap, creating sell pressure.<br>
      <b>Two-way / Stall</b> — opposing incentives overlap enough for chop/stalling.<br>
      <b>Stack Count</b> — number of separately inferred levels clustering near that price.<br><br>
      <b>Stack Conversion Cascade</b> — use as many stages as needed. Every forced participant keeps a live stop and 2R target. DOWN paths test LONG stops + SHORT TPs; UP paths test SHORT stops + LONG TPs. Unresolved levels survive into later stages. The highest-weight reachable conversion cluster is the modeled “most stack” level; strong counter-flow can reverse the next candle and creates the modeled wick.<br>
      <b>Timeframe stop conversion</b> — optional 1m/2m MINOR and 10m/15m/1h/4h MAJOR stop levels are re-analyzed. When hit, weighted long stops become SELL/SHORT seeds and weighted short stops become BUY/LONG seeds. Real-time falloff compares stack strength with the prior refresh; bar falloff compares with the prior completed bar.<br>
      <b>Standard 33% Auto-Fill</b> — chooses only sensible values from $0.03 / $0.05 / $0.075 / $0.15 / $0.30 / $0.60 / $0.75 using recent candle Open/Close references, heavy time decay, relative liquidity and weighted stop/TP pressure. The 33% retrace from a completed impulse sits near the 66% corridor line. After a DOWN impulse, approaching it raises LONG incentive and reduces SHORT incentive; after an UP impulse the logic mirrors. Stronger side incentive pushes selection toward the upper end of the fixed ladder. A support/resistance stall can restore the opposite side if nearby stop-loss / TP conversion volume is concentrated there.<br>
      <b>Saved presets</b> — save/load stage risks, path/reversal controls, timeframe-stop controls and auto-fill time settings in browser state.<br><br>
      <b>Recent High Buyers</b> — inferred entry, stops and 1.5R/2R profit levels for buyers near the high.<br>
      <b>Recent High Shorts</b> — inferred short entry, squeeze stop and cover levels near the high.<br><br>
      <b>Simulation</b> — scenario path from the pressure map, not a forecast.<br>
      <b>GEX</b> — modifies volatility assumptions; it does not choose direction by itself.<br><br>
      <b>Bullish read:</b> positive pressure + strong nearby demand + weaker/distant supply + buy/squeeze stack above.<br>
      <b>Bearish read:</b> negative pressure + strong nearby supply + weaker/distant demand + sell/flush stack below.<br><br>
      Actual hidden stops, trader identity and true aggressor-side volume are not visible in Yahoo OHLCV. These are inferred incentive zones.
    </div></details>
    ${notice("Estimated aggressive-buy/sell volume by price + likely stop/TP stacks + naive GEX. These are inferred zones, not actual hidden orders.")}
    ${field("pTicker","Ticker",x.ticker,"text")}
    ${selectField("pInterval","Volume timeframe",["5m","15m","30m","1h"],x.interval||"15m")}
    <div class="grid">
      ${field("pSessions","Recent sessions",x.sessions)}
      ${field("pBins","Price bins",x.bins)}
    </div>
    ${selectField("pPriceMode","Current price source",["Prefer live; manual fallback","Live only","Manual only"],x.priceMode||"Prefer live; manual fallback")}
    ${field("pManual","Manual current price",x.manualPrice||0)}
    <div class="field"><label><input id="pGex" type="checkbox" ${x.useGex!==false?"checked":""}> Include GEX overlay</label></div>
    ${button("pAnalyze","Analyze pressure")}
    <div id="pResult"></div>`;
  wireSubnav("pressure",renderPressure);
  get("pAnalyze").onclick=analyzePressure;
}
async function analyzePressure(){
  const b=get("pAnalyze");busy(b,true,"Analyzing…");
  try{
    state.pressure={
      ticker:get("pTicker").value.trim().toUpperCase(),interval:get("pInterval").value,
      sessions:+get("pSessions").value,bins:+get("pBins").value,
      priceMode:get("pPriceMode").value,manualPrice:+get("pManual").value,useGex:get("pGex").checked
    };saveState();
    const result=await api("/api/pressure/analyze",{method:"POST",body:JSON.stringify({
      ticker:state.pressure.ticker,interval:state.pressure.interval,lookback_sessions:state.pressure.sessions,
      bins:state.pressure.bins,manual_price:state.pressure.manualPrice,price_mode:state.pressure.priceMode,use_gex:state.pressure.useGex
    })});
    const r=result.analysis||{},pi=result.price_info||{},gx=result.gex||null;
    if(!r.available){get("pResult").innerHTML=notice(esc(r.reason||"Pressure analysis unavailable"),"error");return}
    const tone=r.bias==="LONG"?"good":r.bias==="SHORT"?"bad":"warn";
    const simple=r.simple_result||{},lp=r.long_plan||{},sp=r.short_plan||{},sim=r.simulation||{},hp=r.recent_high_positioning||{};
    const clusters=(r.pressure_clusters||[]).map(c=>`<tr><td>${money(c.price,2)}</td><td>${num(c.distance_pct,2)}%</td><td>${esc(c.effect)}</td><td>${c.stack_count}</td></tr>`).join("");
    get("pResult").innerHTML=
      card(`${r.ticker} · ${r.bias}`,`Pressure ${num(r.pressure_score,0)}/100`,`Price ${money(r.spot,2)} · ${esc(pi.source||"analysis")} · confidence ${num(r.confidence,0)}%`,tone)+
      stats([["Entry",simple.entry==null?"WAIT":money(simple.entry,2)],["Stop",simple.stop==null?"—":money(simple.stop,2)],["1.5R",simple.target_1_5r==null?"—":money(simple.target_1_5r,2)],["2R",simple.target_2r==null?"—":money(simple.target_2r,2)]])+
      stats([["Upside stack",simple.likely_upside_squeeze_or_selloff==null?"—":money(simple.likely_upside_squeeze_or_selloff,2)],["Downside stack",simple.likely_downside_flush_or_cover==null?"—":money(simple.likely_downside_flush_or_cover,2)]])+
      (gx&&gx.available?bounceWallBlock(gx):"")+
      `<div class="row">${simple.likely_upside_squeeze_or_selloff==null?"":`<button class="btn grow" id="pUpCascade">↗ Upside cascade</button>`}${simple.likely_downside_flush_or_cover==null?"":`<button class="btn grow" id="pDownCascade">↘ Downside cascade</button>`}</div><div id="pCascadeResult"></div>`+
      `<h3>LONG</h3>`+card(lp.status||"LONG",`Entry ${money(lp.entry_zone_low,2)} – ${money(lp.entry_zone_high,2)}`,`Stop ${money(lp.stop,2)} · 1.5R ${money(lp.target_1_5r,2)} · 2R ${money(lp.target_2r,2)}`)+
      `<h3>SHORT</h3>`+card(sp.status||"SHORT",`Entry ${money(sp.entry_zone_low,2)} – ${money(sp.entry_zone_high,2)}`,`Stop ${money(sp.stop,2)} · 1.5R ${money(sp.target_1_5r,2)} · 2R ${money(sp.target_2r,2)}`)+
      `<h3>Pressure simulation</h3>`+card("Scenario",`${money(sim.pressure_estimate_price,2)} (${num(sim.pressure_estimate_change_pct,2)}%)`,`Range ${money(sim.range_low,2)} – ${money(sim.range_high,2)} · ${esc(sim.gex_note||"")}`)+
      `<details><summary>Likely stop / TP stacks</summary><div class="details"><table><thead><tr><th>Price</th><th>Dist</th><th>Effect</th><th>Stack</th></tr></thead><tbody>${clusters}</tbody></table></div></details>`+
      `<details><summary>Recent high positioning</summary><div class="details small">High buyers: entry ${money(hp.estimated_high_buyers_entry,2)} · stop ${money(hp.estimated_high_buyers_stop,2)}<br>High shorts: entry ${money(hp.estimated_high_shorts_entry,2)} · stop/squeeze ${money(hp.estimated_high_shorts_stop,2)}<br><br>Estimated from OHLCV; actual trader identities/stops are not visible.</div></details>`;
    if(get("pUpCascade"))get("pUpCascade").onclick=()=>{state.pressureCascade={...state.pressureCascade,seed:{price:+simple.likely_upside_squeeze_or_selloff,kind:"UPSIDE SQUEEZE / SELL-OFF STACK",defaultFirstSide:"LONG"},stageSpecs:[],externalSeeds:[],stackSnapshot:null};state.ui=state.ui||{};state.ui.pressure="Cascade";saveState();renderPressure()};
    if(get("pDownCascade"))get("pDownCascade").onclick=()=>{state.pressureCascade={...state.pressureCascade,seed:{price:+simple.likely_downside_flush_or_cover,kind:"DOWNSIDE FLUSH / SHORT-COVER STACK",defaultFirstSide:"SHORT"},stageSpecs:[],externalSeeds:[],stackSnapshot:null};state.ui=state.ui||{};state.ui.pressure="Cascade";saveState();renderPressure()};
    // Cascade rendering is isolated behind its own subsection button.
  }catch(e){get("pResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
}


function browserCascadeSpecs(preset){
  const rows=(preset&&((preset.stageSpecs)||(preset.stage_specs)))||[];
  return rows.map(row=>({
    side:String(row.side||"SHORT").toUpperCase(),
    risk_values:Array.isArray(row.risk_values)?row.risk_values.map(Number).filter(x=>Number.isFinite(x)&&x>0):cascadeRiskValues(row.riskText||row.risk_values||""),
    risk_mode:String(row.riskMode||row.risk_mode||"ABSOLUTE").toUpperCase()==="PERCENT"?"PERCENT":"ABSOLUTE"
  })).filter(row=>(row.side==="LONG"||row.side==="SHORT")&&row.risk_values.length);
}

function bounceCascadeBlock(r,name,low,high,autoResult,ticker){
  const stages=r.stages||[];
  const breach=stages.find(x=>Number.isFinite(+x.dominant_price)&&(+x.dominant_price<low||+x.dominant_price>high));
  const rows=stages.map(x=>`<tr><td>${x.stage}</td><td>${esc(x.side)}</td><td>${esc(x.path_direction)}</td><td>${esc(x.next_direction)}</td><td>${x.tp_hits??0}</td><td>${x.stop_hits??0}</td><td>${num(x.buy_conversion_weight,2)}</td><td>${num(x.sell_conversion_weight,2)}</td><td>${money(x.dominant_price,2)}</td><td>${x.reversal?"YES":"NO"}</td></tr>`).join("");
  const auto=autoResult&&autoResult.available?notice(`Standard 33% risks refreshed on <b>${esc(ticker||"")}</b> · reward ${money(autoResult.major_reward_line,2)} · 33% retrace ${money(autoResult.retrace_33_price,2)}.`,"good"):"";
  const rangeNote=breach?notice(`Selected range breaks at <b>Stage ${breach.stage}</b>: most-stack price <b>${money(breach.dominant_price,2)}</b> moved outside ${money(low,2)} – ${money(high,2)}.`,"warn"):notice("All modeled most-stack stage destinations stayed inside the selected range.","good");
  return `<h3>🔁 Volume Pressure Cascade · ${esc(name||"Saved profile")}</h3>`+
    auto+rangeNote+pressureCascadeCandleSvg(r)+
    `<details><summary>Conversion-point graph</summary><div class="details">${pressureCascadeSvg(r)}</div></details>`+
    `<div class="card"><div class="kicker">Shared Volume Pressure cascade stages</div><table><thead><tr><th>S</th><th>Side</th><th>Path</th><th>Next</th><th>TP</th><th>Stops</th><th>BUY wt</th><th>SELL wt</th><th>Most stack</th><th>Rev</th></tr></thead><tbody>${rows}</tbody></table></div>`+
    notice("This is the same stop/2R conversion, path, weighting and reversal engine used by Volume Pressure. The Bounce Ladder high/low act as invalidating range boundaries.");
}

function bounceWallBlock(gx){
  if(!gx)return "";
  if(!gx.available)return notice(`Options reference unavailable: ${esc(gx.reason||"No usable chain returned")}`,"warn");
  const ref=gx.reference_only?` · ${esc(gx.reference_symbol||"Reference")} reference only`:"";
  const basis=gx.basis==null?"":` · basis ${money(gx.basis,2)}`;
  const warning=gx.reference_only?(gx.reference_quality==="fallback"?
    notice("XAUUSD options context is using the GLD fallback proxy because a usable GC options chain was not returned. Levels are translated to XAUUSD-equivalent prices.","warn"):
    notice(`XAUUSD options context uses ${esc(gx.reference_market||"GC options reference")}${basis}. These are reference levels, not native spot-XAUUSD options.`,"good")):"";
  return `<h3>🧱 Options walls</h3>${stats([
    ["Call wall",gx.call_wall==null?"—":money(gx.call_wall,2)],
    ["Put wall",gx.put_wall==null?"—":money(gx.put_wall,2)],
    ["Zero gamma",gx.zero_gamma_spot==null?"—":money(gx.zero_gamma_spot,2)],
    ["Gamma magnet",gx.gamma_magnet==null?"—":money(gx.gamma_magnet,2)]
  ])}<div class="small">${esc(gx.reference_market||"Native listed options")}${ref}</div>${warning}`;
}

function bounceScenarioBlock(title,sc){
  if(!sc||!sc.available)return `<h3>${esc(title)}</h3>${notice(esc((sc&&sc.reason)||"Scenario unavailable"),"warn")}`;
  const rev=sc.reversal||{};
  const rows=(sc.steps||[]).map(x=>`<tr><td>${esc(x.step??"")}</td><td>${esc(x.event||"")}</td><td>${money(x.price,4)}</td><td>${x.breach_open==null?"—":money(x.breach_open,4)}</td><td>${x.risk_from_breach_open==null?"—":money(x.risk_from_breach_open,4)}</td><td>${x.target_2r==null?"—":money(x.target_2r,4)}</td><td>${x.next_major_stop==null?"—":money(x.next_major_stop,4)}</td><td>${x.reversal?"YES":""}</td></tr>`).join("");
  return `<h3>${esc(title)}</h3>`+
    stats([["Major stops",String(sc.major_stop_count||0)],["Breached",String(sc.major_stops_breached||0)],["Steps",String(sc.steps_before_reversal||0)],["Reversal",rev.price==null?"—":money(rev.price,4)]])+
    `<div class="card"><table><thead><tr><th>Step</th><th>Event</th><th>Price</th><th>Breach open</th><th>Risk</th><th>2R</th><th>Next stop</th><th>Rev</th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function renderBounceMarketResult(payload){
  const r=(payload&&payload.analysis)||{};
  if(!r.available)return notice(esc(r.reason||"Market stack unavailable"),"error");
  const bottom=r.bottom_stack||{},top=r.top_stack||{};
  let html=card(`${r.ticker} · ${r.timeframe}`,`${money(r.range_low,4)} – ${money(r.range_high,4)}`,`Anchor ${money(r.anchor,4)} · ${esc(r.preset_name||"")} · guide ${esc(r.guide_resolution||"1m")}`,"good");
  html+=stats([["Green volume",`${num(100*(r.green_volume_share||0),0)}%`],["Red volume",`${num(100*(r.red_volume_share||0),0)}%`],["ATR",money(r.analysis_atr,4)],["Guide",r.guide_resolution||"1m"]]);
  if(bottom.available)html+=card("Bottom stack",money(bottom.conversion_price,4),`LONG stop → SHORT · breach open ${money(bottom.breach_open,4)} · SHORT 2R → LONG ${money(bottom.reconvert_price,4)}`,"good");
  if(top.available)html+=card("Top stack",money(top.conversion_price,4),`SHORT stop → LONG · breach open ${money(top.breach_open,4)} · LONG 2R → SHORT ${money(top.reconvert_price,4)}`,"bad");
  html+=bounceWallBlock(payload.gex||null);
  html+=bounceScenarioBlock("⬇️ Fall-Off",r.fall_off||{});
  html+=bounceScenarioBlock("⬆️ Squeeze",r.squeeze||{});
  const risks=(r.incentive_risk_table||[]).map(x=>`<tr><td>${esc(x.scenario||"")}</td><td>${esc(x.stage||"")}</td><td>${esc(x.side||"")}</td><td>${esc((x.risk_values||[]).map(v=>Number(v).toFixed(4)).join(", "))}</td><td>${num(x.side_incentive_score,1)}</td><td>${num(x.target_risk_ladder_pct,1)}%</td></tr>`).join("");
  html+=`<details><summary>Incentive risk ladder</summary><div class="details"><table><thead><tr><th>Scenario</th><th>S</th><th>Side</th><th>Risks</th><th>Incentive</th><th>Risk target</th></tr></thead><tbody>${risks}</tbody></table><div class="small">${esc(r.method_note||"")}</div></div></details>`;
  return html;
}

function renderBounce(){
  const x=state.bounce||defaults.bounce,el=get("page-bounce");
  const view=((state.ui||{}).bounce)||"Market Stack";
  const names=Object.keys(state.pressureCascadePresets||{}).sort();
  const selected=names.includes(x.cascadeProfile)?x.cascadeProfile:"—";
  const presetNames=["Balanced · Volume + Incentive","Micro · Fast Stop Chain","Heavy Volume · Major Stacks","Fall-Off · Long Stop Hunt","Squeeze · Short Stop Hunt","Wide · 15m / 30m Structure"];
  const profile=(state.pressureCascadePresets||{})[selected]||null;
  const standard=profile&&String(profile.autoMode||profile.autofill_mode||"Manual")==="Standard · 33% Liquidity";
  el.innerHTML=`
    <h2>↕️ Bounce Ladder</h2>
    ${subnav("bounce",["Market Stack","Saved Cascade","Classic","Rules"],"Market Stack")}
    <div class="subpanel ${view==="Market Stack"?"active":""}">
      ${notice("Pick any range. The market-stack model uses 1m green/red candle opens, heavy volume weighting and Cascade incentive logic. After a stop converts, the breaking candle open becomes the new risk reference and exact 2R controls reconversion. XAUUSD uses 5-second Dukascopy guide bars when available.")}
      <div class="grid">${field("bTicker","Ticker",x.ticker||x.cascadeTicker||"XAUUSD","text")}${selectField("bTf","Analysis timeframe",["1m","5m","15m","30m"],x.timeframe||"5m")}</div>
      <div class="grid">${field("bLow","Range low",x.low)}${field("bHigh","Range high",x.high)}</div>
      ${field("bStart","Starting point / anchor",x.start)}
      ${selectField("bPreset","Bounce stack preset",presetNames,x.preset||presetNames[0])}
      ${selectField("bMarketProfile","Optional saved Cascade profile",["—",...names],selected)}
      <div class="field"><label class="tag"><input id="bOptions" type="checkbox" ${x.showOptions!==false?"checked":""}> Show options wall reference</label></div>
      ${button("bMarketAnalyze","Analyze fall-off + squeeze")}
      <div id="bMarketResult">${bounceMarketHtml||notice("Choose a range and run Market Stack.","warn")}</div>
    </div>
    <div class="subpanel ${view==="Saved Cascade"?"active":""}">
      ${notice("Run the raw saved Volume Pressure Cascade path inside the selected Bounce range.")}
      <div class="grid">${field("bSCascadeTicker","Cascade data ticker",x.cascadeTicker||x.ticker||"XAUUSD","text")}${selectField("bSCascadeProfile","Saved Cascade profile",["—",...names],selected)}</div>
      <div class="grid">${field("bSLow","Range low",x.low)}${field("bSHigh","Range high",x.high)}</div>${field("bSStart","Anchor",x.start)}
      <div class="field"><label class="tag"><input id="bRefreshStandard" type="checkbox" ${x.refreshStandard&&standard?"checked":""} ${standard?"":"disabled"}> Refresh saved Standard 33% liquidity risks before build</label></div>
      ${!names.length?notice("No saved cascade profiles yet. Save one in Volume Pressure → Cascade first.","warn"):""}
      ${button("bSavedAnalyze","Build saved-cascade path")}
      <div id="bSavedResult">${bounceSavedHtml||""}</div>
    </div>
    <div class="subpanel ${view==="Classic"?"active":""}">
      <div class="grid">${field("bCLow","Range low",x.low)}${field("bCHigh","Range high",x.high)}</div>${field("bCStart","Starting point",x.start)}
      ${selectField("bDirection","Context / first move",["Auto from starting point","After big rise → first move down","After big fall → first move up"],x.direction||"Auto from starting point")}
      ${button("bClassicAnalyze","Build classic ladder")}
      <div id="bClassicResult">${bounceClassicHtml||""}</div>
    </div>
    <div class="subpanel ${view==="Rules"?"active":""}">
      ${notice("GREEN 1m opens seed LONG stacks; RED opens seed SHORT stacks. Volume is weighted heavily. On stop conversion, the candle that actually breaks the line owns the new risk. Fall-off reverses when converted SHORT 2R is reached before the next major LONG stop, or after the final major LONG stop. On a squeeze, LONG TP below the next SHORT stop is absorbed/no reversal; after the final SHORT stop, the new LONG 2R is the top reversal. Bottom/Top Stack show the outer stop conversion and exact reconversion.")}
      ${notice("Options walls on XAUUSD are explicitly reference-only: GC futures options are preferred and translated by the live spot/futures basis; GLD is a clearly-labelled fallback if GC options are unavailable.","warn")}
    </div>`;
  wireSubnav("bounce",renderBounce);
  if(get("bMarketAnalyze"))get("bMarketAnalyze").onclick=analyzeBounceMarket;
  if(get("bSavedAnalyze"))get("bSavedAnalyze").onclick=analyzeBounceSaved;
  if(get("bClassicAnalyze"))get("bClassicAnalyze").onclick=analyzeBounceClassic;
}

async function analyzeBounceMarket(){
  const b=get("bMarketAnalyze");busy(b,true,"Analyzing…");
  try{
    const name=get("bMarketProfile").value;
    state.bounce={...state.bounce,ticker:get("bTicker").value.trim().toUpperCase(),timeframe:get("bTf").value,low:+get("bLow").value,high:+get("bHigh").value,start:+get("bStart").value,preset:get("bPreset").value,cascadeProfile:name==="—"?"":name,showOptions:get("bOptions").checked};saveState();
    const profile=name==="—"?null:(state.pressureCascadePresets||{})[name]||null;
    const payload=await api("/api/bounce/market-stack",{method:"POST",body:JSON.stringify({ticker:state.bounce.ticker,low:state.bounce.low,high:state.bounce.high,start:state.bounce.start,analysis_timeframe:state.bounce.timeframe,preset_name:state.bounce.preset,cascade_profile:profile,bins:(state.pressure||{}).bins||28,use_gex:state.bounce.showOptions!==false})});
    bounceMarketHtml=renderBounceMarketResult(payload);renderBounce();
  }catch(e){bounceMarketHtml=notice(esc(e.message),"error");renderBounce()}finally{busy(b,false)}
}

async function analyzeBounceClassic(){
  const b=get("bClassicAnalyze");busy(b,true,"Building…");
  try{
    state.bounce={...state.bounce,low:+get("bCLow").value,high:+get("bCHigh").value,start:+get("bCStart").value,direction:get("bDirection").value};saveState();
    const r=await api("/api/bounce/analyze",{method:"POST",body:JSON.stringify({low:state.bounce.low,high:state.bounce.high,start:state.bounce.start,first_direction:state.bounce.direction,exhaustion_pct:1})});
    if(!r.available)throw new Error(r.reason||"Bounce model unavailable");
    const block=(m,label)=>card(`${label} · ${m.start_status||"WAIT"}`,`${m.theoretical_bounces} theoretical target legs`,`${m.theoretical_cycles} complete cycles · contraction ${num(100*m.contraction_factor,1)}%`)+stats([["Long buy ≤",money(m.long_entry_threshold,2)],["Short ≥",money(m.short_entry_threshold,2)],["Long stop",money(m.long_stop,2)],["Short stop",money(m.short_stop,2)]])+bounceChart(m,`${label} theoretical bounce path`);
    bounceClassicHtml=card("Classic selected range",`${money(r.low,2)} – ${money(r.high,2)}`,`Starting point ${money(r.start,2)} · ${num(r.start_location_pct,1)}% up range`,"good")+block(r.rr_1_5,"1.5R")+block(r.rr_2_0,"2R");renderBounce();
  }catch(e){bounceClassicHtml=notice(esc(e.message),"error");renderBounce()}finally{busy(b,false)}
}

async function analyzeBounceSaved(){
  const b=get("bSavedAnalyze");busy(b,true,"Building…");
  try{
    const name=get("bSCascadeProfile").value,preset=(state.pressureCascadePresets||{})[name];
    if(!preset)throw new Error("Choose a saved Volume Pressure cascade profile.");
    const low=+get("bSLow").value,high=+get("bSHigh").value,start=+get("bSStart").value,ticker=get("bSCascadeTicker").value.trim().toUpperCase();
    state.bounce={...state.bounce,low,high,start,cascadeProfile:name,cascadeTicker:ticker,refreshStandard:!!(get("bRefreshStandard")&&get("bRefreshStandard").checked)};saveState();
    let specs=browserCascadeSpecs(preset),auto=null;
    if(state.bounce.refreshStandard&&String(preset.autoMode||preset.autofill_mode||"Manual")==="Standard · 33% Liquidity"){
      const unit=preset.timeUnit||preset.time_unit||"Hours";
      const win=unit==="Minutes"?(+preset.windowMinutesControl||+preset.time_window_minutes_control||240):(+preset.windowHoursControl||+preset.time_window_hours_control||4);
      const half=unit==="Minutes"?(+preset.halfMinutesControl||+preset.time_half_minutes_control||60):(+preset.halfHoursControl||+preset.time_half_hours_control||1);
      const ar=await api("/api/pressure/cascade-autofill",{method:"POST",body:JSON.stringify({ticker,anchor_price:start,anchor_kind:"BOUNCE LADDER · SAVED PROFILE",stage_count:+preset.stages||+preset.stage_count||specs.length||6,time_window_value:win,time_window_unit:unit,time_half_life_value:half,max_risks_per_stage:+preset.maxAutoRisks||+preset.max_autofill_risks||4,manual_price:(state.pressure||{}).manualPrice||0,price_mode:(state.pressure||{}).priceMode||"Prefer live; manual fallback",bins:(state.pressure||{}).bins||28,calibration_timeframe:preset.predictionTf||preset.prediction_timeframe||"5m",volatility_normalize_xau:true,xau_atr_fraction:(+preset.atrPct||100*(+preset.xau_atr_fraction||.33))/100})});
      auto=ar.analysis||null;if(auto&&auto.available)specs=(auto.stage_specs||[]).map(x=>({side:x.side,risk_values:x.risk_values||[],risk_mode:x.risk_mode||"ABSOLUTE"}));
    }
    if(!specs.length)throw new Error("The selected profile has no usable stage risk values.");
    let pathMode=String(preset.pathMode||preset.path_mode_label||"AUTO").toUpperCase();if(pathMode.includes("DOWN"))pathMode="DOWN";else if(pathMode.includes("UP"))pathMode="UP";else pathMode="AUTO";
    const reversal=(+preset.reversalThreshold||+preset.reversal_pct||60)/100,tolerance=+preset.tolerance||+preset.merge_tolerance||Math.max(.01,start*.0001);
    const cr=await api("/api/pressure/cascade",{method:"POST",body:JSON.stringify({anchor_price:start,anchor_kind:"BOUNCE LADDER · SAVED VOLUME PRESSURE CASCADE",stages:specs,merge_tolerance:tolerance,rr_multiple:2,external_seeds:[],path_mode:pathMode,reversal_threshold:Math.max(.05,Math.min(.95,reversal)),continuation_reserve_factor:(+preset.reservePct||+(preset.continuation_reserve_pct)||35)/100,min_reversal_cluster_share:(+preset.minClusterPct||+(preset.min_reversal_cluster_pct)||10)/100,sequential_confirmation:preset.sequential!==false&&preset.sequential_confirmation!==false})});
    bounceSavedHtml=bounceCascadeBlock(cr,name,low,high,auto,ticker);renderBounce();
  }catch(e){bounceSavedHtml=notice(esc(e.message),"error");renderBounce()}finally{busy(b,false)}
}

function renderSabio(){
  const s=state.sabio,el=get("page-sabio");
  const view=((state.ui||{}).sabio)||"Build Plan";
  el.innerHTML=`
    <h2>🏦 Sabio Planner</h2>
    ${subnav("sabio",["Build Plan","Saved Plans"],"Build Plan")}
    <div class="subpanel ${view==="Build Plan"?"active":""}">${notice("Your browser sends inputs to the server for calculation. Saved plans stay on this device. Verify actual Sabio symbol/contract availability before trading.")}
    ${field("sTicker","Sabio ticker","ORCL","text")}
    ${field("sYahoo","Yahoo data ticker","ORCL","text")}
    ${selectField("sClass","Asset class",["Stocks","ETFs","Forex","Crypto","Indices","Commodities"],"Stocks")}
    ${selectField("sPriceMode","Current price source",["Prefer live; manual fallback","Live only","Manual only"],s.priceMode||"Prefer live; manual fallback")}
    ${field("sManualPrice","Manual current price",s.manualPrice||0)}
    <details open><summary>Account / risk</summary>
      <div class="grid">
        ${field("sInitial","Initial",s.initial)}${field("sPrev","Previous close balance",s.prev)}
        ${field("sHwm","Closed-balance HWM",s.hwm)}${field("sEquity","Current equity",s.equity)}
        ${field("sRR","Desired R:R",s.desiredRR)}${field("sLev","Leverage cap",s.leverage)}
      </div>
    </details>
    ${button("sabioAnalyze","Build structured plan")}
    <div id="sabioResult"></div></div>
    <div class="subpanel ${view==="Saved Plans"?"active":""}"><h3>Saved on this device</h3><div id="sabioSaved"></div></div>`;
  wireSubnav("sabio",renderSabio);
  get("sabioAnalyze").onclick=analyzeSabio;
  drawSabioSaved();
}
async function analyzeSabio(){
  const b=get("sabioAnalyze");busy(b,true,"Analyzing…");
  try{
    Object.assign(state.sabio,{
      initial:+get("sInitial").value,prev:+get("sPrev").value,hwm:+get("sHwm").value,equity:+get("sEquity").value,
      balance:+get("sEquity").value,desiredRR:+get("sRR").value,leverage:+get("sLev").value,
      priceMode:get("sPriceMode").value,manualPrice:+get("sManualPrice").value
    });saveState();
    const req={
      sabio_symbol:get("sTicker").value.trim().toUpperCase(),yahoo_symbol:get("sYahoo").value.trim().toUpperCase(),
      asset_class:get("sClass").value,initial_balance:state.sabio.initial,previous_day_closed_balance:state.sabio.prev,
      closed_balance_hwm:state.sabio.hwm,current_balance:state.sabio.equity,current_equity:state.sabio.equity,
      daily_loss_pct:5,trailing_drawdown_pct:6,desired_rr:state.sabio.desiredRR,leverage_cap:state.sabio.leverage,
      risk_buffer_per_trade_pct:state.sabio.riskBufferPct,margin_use_pct:state.sabio.marginPct,
      price_mode:state.sabio.priceMode,manual_price:state.sabio.manualPrice
    };
    const result=await api("/api/sabio/analyze",{method:"POST",body:JSON.stringify(req)});
    const p=result.plan,l=result.limits;
    state.sabioPlans[p.sabio_symbol]=p;saveState();
    const lp=p.long_plan||{}, sp=p.short_plan||{};
    const sideCard=(label,x)=>card(label,`${x.plan_status||""} · ${num(x.score,0)}/100 · ${num(x.rr,2)}R`,`Entry ${money(x.entry,2)} · Stop ${money(x.stop,2)} · T1 ${money(x.target1,2)} · Units ${x.proxy_units||0}`,x.plan_status==="ENTRY READY"?"good":((x.plan_status||"").includes("WAIT")||(x.plan_status||"").includes("WATCH"))?"warn":"bad")+
      stats([["Entry",money(x.entry,2)],["Stop",money(x.stop,2)],["T1",money(x.target1,2)],["T2",money(x.target2,2)],["Units",x.proxy_units||0],["Risk",money(x.risk_at_stop)]]);
    get("sabioResult").innerHTML=
      card(`${p.sabio_symbol} · Preferred ${p.preferred_direction||p.direction}`,p.recommendation||"",`Price ${money(p.price,2)} · ${(result.price_info&&result.price_info.source)||p.current_price_source||"market data"} · Long ${num(p.long_score,0)}/100 · Short ${num(p.short_score,0)}/100 · DD left ${money(l.usable_risk_buffer)}`,p.preferred_direction&&p.preferred_direction!=="NEUTRAL"?"good":"warn")+
      sideCard("🟢 LONG",lp)+sideCard("🔴 SHORT",sp)+
      `<details><summary>Shared technical context</summary><div class="details small">RSI ${num(p.rsi14,1)} · ADX ${num(p.adx,1)} · MACD ${num(p.macd,4)} · Hist ${num(p.macd_hist,4)}<br>Long: ${esc(lp.entry_note||"")}<br>Short: ${esc(sp.entry_note||"")}</div></details>`;
    drawSabioSaved();
  }catch(e){get("sabioResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
}
function drawSabioSaved(){
  const el=get("sabioSaved");if(!el)return;
  const plans=Object.values(state.sabioPlans||{});
  el.innerHTML=plans.length?plans.map(p=>card(p.sabio_symbol,`Preferred ${p.preferred_direction||p.direction}`,`Long ${num(p.long_score,0)}/100 · Short ${num(p.short_score,0)}/100`,p.preferred_direction&&p.preferred_direction!=="NEUTRAL"?"good":"warn")).join(""):notice("No saved plans yet.");
}

async function ensureDefaultMacd(){
  if(!state.macdProfiles.Default){
    try{state.macdProfiles.Default=await api("/api/macd/default-profile");saveState()}catch{}
  }
}
function liveMacdSvg(r){
  const rows=(r.chart_rows||[]), series=(r.selected_timeframes||[]).filter(tf=>rows.some(x=>Number.isFinite(+x[tf])));
  if(!rows.length||!series.length)return notice("Waiting for enough MACD bars to draw the overlay.","warn");
  const W=700,H=360,P=38;
  const values=[];
  rows.forEach(row=>series.forEach(tf=>{const v=+row[tf];if(Number.isFinite(v))values.push(v)}));
  if(!values.length)return notice("MACD lines are warming up.","warn");
  const maxAbs=Math.max(...values.map(v=>Math.abs(v)),0.05)*1.12;
  const x=i=>P+(W-2*P)*(rows.length<=1?0:i/(rows.length-1));
  const y=v=>H-P-(H-2*P)*((v+maxAbs)/(2*maxAbs));
  const palette=["#61dafb","#ff9f43","#5f8cff","#2ecc71","#e056fd","#f6e58d","#ff6b81","#7bed9f","#70a1ff","#ffa502","#c56cf0","#18dcff","#ff4757"];
  const lines=series.map((tf,si)=>{
    const pts=rows.map((row,i)=>{const v=+row[tf];return Number.isFinite(v)?`${x(i).toFixed(1)},${y(v).toFixed(1)}`:null}).filter(Boolean);
    if(pts.length<2)return "";
    return `<polyline fill="none" stroke="${palette[si%palette.length]}" stroke-width="2.2" points="${pts.join(" ")}"><title>${esc(tf)}</title></polyline>`;
  }).join("");
  const legend=series.map((tf,si)=>`<span class="tag"><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${palette[si%palette.length]};margin-right:4px"></span>${esc(tf)}</span>`).join("");
  return `<div class="card"><div class="kicker">${esc(r.ticker)} · ${esc(r.basis)} MACD overlay</div><svg class="bounce-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Live MACD overlay"><line x1="${P}" y1="${y(0)}" x2="${W-P}" y2="${y(0)}" class="bounce-axis"/>${lines}<text x="${P}" y="${H-8}" class="bounce-label">older bars</text><text x="${W-P-55}" y="${H-8}" class="bounce-label">now →</text></svg><div class="row wrap">${legend}</div></div>`;
}

async function renderMacd(){
  await ensureDefaultMacd();
  const names=Object.keys(state.macdProfiles);
  const active=state.activeMacdProfile&&state.macdProfiles[state.activeMacdProfile]?state.activeMacdProfile:(names[0]||"Default");
  const el=get("page-macd");
  const lm=state.liveMacd||defaults.liveMacd;
  const view=((state.ui||{}).macd)||"Live";
  if(view!=="Live"&&liveMacdTimer){clearInterval(liveMacdTimer);liveMacdTimer=null;}
  const liveTfs=["5s","10s","30s","1m","2m","3m","5m","10m","15m","30m","1h","4h","1D"];
  el.innerHTML=`
    <h2>〽️ MACD Lab</h2>
    ${subnav("macd",["Live","Profile Test","Historical","Saved"],"Live")}
    <div class="subpanel ${view==="Live"?"active":""}"><h3>📡 Live multi-timeframe MACD overlay</h3>
    ${notice("All selected MACD lines appear on one graph. ATR-normalized is recommended. Equities use Tiingo IEX for 5s/10s/30s. XAUUSD uses free Dukascopy spot ticks/candles and never aliases to GC=F. GC=F is separately supported through Yahoo/yfinance, including observed Yahoo futures quotes for sub-minute collection.")}
    ${field("lmTicker","Overlay ticker",lm.ticker||"ORCL","text")}
    ${selectField("lmBasis","Basis",["ATR normalized","% of price","Raw"],lm.basis||"ATR normalized")}
    <div class="field"><label>Overlay timeframes</label><div class="row wrap">${liveTfs.map(tf=>`<label class="tag"><input type="checkbox" class="lmTf" value="${tf}" ${(lm.timeframes||[]).includes(tf)?"checked":""}> ${tf}</label>`).join("")}</div></div>
    <div class="grid">${field("lmFast","Fast EMA",lm.fast||12)}${field("lmSlow","Slow EMA",lm.slow||26)}${field("lmSignal","Signal EMA",lm.signal||9)}${field("lmPoints","Bars shown",lm.points||60)}</div>
    ${selectField("lmRefresh","Refresh",["5","10","30"],String(lm.refresh||5))}
    ${button("lmStart","Start / refresh live overlay")}
    <div id="lmResult"></div>
    </div><div class="subpanel ${view==="Profile Test"?"active":""}"><h3>Saved / scanner MACD profiles</h3>
    ${selectField("mProfile","Saved profile",names,active)}
    ${field("mTicker","Ticker","ORCL","text")}
    ${button("mTest","Test profile now")}
    <div id="mTestResult"></div>
    </div><div class="subpanel ${view==="Historical"?"active":""}"><h3>Historical pattern capture</h3>
    ${field("mDate","Date",new Date().toISOString().slice(0,10),"date")}
    ${field("mTime","Time ET","10:30","time")}
    ${field("mTol","Capture tolerance %",15)}
    <div class="field"><label>Timeframes</label><div class="row wrap">
      ${["15m","30m","1h","4h","1D"].map(tf=>`<label class="tag"><input type="checkbox" class="mTf" value="${tf}" ${["30m","1h","4h","1D"].includes(tf)?"checked":""}> ${tf}</label>`).join("")}
    </div></div>
    ${button("mReplay","Replay historical pattern")}
    <div id="mReplayResult"></div>
    <div id="mCaptureActions"></div>
    </div><div class="subpanel ${view==="Saved"?"active":""}"><h3>Saved profiles on this device</h3>
    <div id="mProfiles"></div></div>`;
  wireSubnav("macd",renderMacd);
  get("mProfile").onchange=()=>{state.activeMacdProfile=get("mProfile").value;saveState()};
  get("lmStart").onclick=()=>{
    runLiveMacd();
    if(liveMacdTimer)clearInterval(liveMacdTimer);
    liveMacdTimer=setInterval(()=>{if(get("page-macd").classList.contains("active"))runLiveMacd();},Math.max(5,+get("lmRefresh").value||5)*1000);
  };
  get("mTest").onclick=testMacd;
  get("mReplay").onclick=replayMacd;
  drawProfiles();
}
async function runLiveMacd(){
  const el=get("lmResult");if(!el)return;
  const tfs=[...document.querySelectorAll(".lmTf:checked")].map(x=>x.value);
  state.liveMacd={
    ticker:get("lmTicker").value.trim().toUpperCase(),
    basis:get("lmBasis").value,
    timeframes:tfs,
    fast:+get("lmFast").value||12,
    slow:+get("lmSlow").value||26,
    signal:+get("lmSignal").value||9,
    points:+get("lmPoints").value||60,
    refresh:+get("lmRefresh").value||5
  };saveState();
  try{
    const r=await api("/api/macd/live-overlay",{method:"POST",body:JSON.stringify(state.liveMacd)});
    const statusRows=(r.statuses||[]).map(x=>`<tr><td>${esc(x.timeframe)}</td><td>${x.available?num(x.macd,4):esc(x.note||"warming")}</td><td>${x.available?num(x.signal,4):"—"}</td><td>${x.available?num(x.hist,4):"—"}</td><td>${esc(x.direction||"—")}</td><td>${x.bars||0}</td><td>${num(x.progress_pct||0,0)}%</td></tr>`).join("");
    const stream=r.stream||{};
    el.innerHTML=liveMacdSvg(r)+stats([["Price",money(r.latest_price,2)],["Ticks",Number(r.tick_count||0).toLocaleString()],["Stream",stream.status||"—"],["MACD",`${r.fast}/${r.slow}/${r.signal_length}`]])+`<div class="card"><table><thead><tr><th>TF</th><th>MACD</th><th>Signal</th><th>Hist</th><th>Dir</th><th>Bars</th><th>Warm</th></tr></thead><tbody>${statusRows}</tbody></table></div>`+notice(esc(r.note||""));
  }catch(e){el.innerHTML=notice(esc(e.message),"error")}
}

async function testMacd(){
  const b=get("mTest");busy(b,true,"Testing…");
  try{
    const name=get("mProfile").value,profile=state.macdProfiles[name];
    state.activeMacdProfile=name;saveState();
    const r=await api("/api/macd/test",{method:"POST",body:JSON.stringify({ticker:get("mTicker").value.trim().toUpperCase(),profile})});
    get("mTestResult").innerHTML=card(r.ticker,r.matched?"MATCH":"NO MATCH",`Fit ${num(r.fit_pct,1)}% · ${r.matched_count||0}/${r.required_matches||0} TF`,r.matched?"good":"warn");
  }catch(e){get("mTestResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
}
async function replayMacd(){
  const b=get("mReplay");busy(b,true,"Replaying…");
  try{
    const profile=state.macdProfiles[get("mProfile").value];
    const tfs=[...document.querySelectorAll(".mTf:checked")].map(x=>x.value);
    const ts=`${get("mDate").value}T${get("mTime").value}:00-04:00`;
    const replay=await api("/api/macd/replay",{method:"POST",body:JSON.stringify({
      ticker:get("mTicker").value.trim().toUpperCase(),target_timestamp:ts,profile,timeframes:tfs,chart_bars:60
    })});
    state.lastMacdReplay=replay;saveState();
    get("mReplayResult").innerHTML=card(replay.ticker,`${replay.available_count}/${replay.requested_count} timeframes available`,replay.requested_timestamp,"good");
    get("mCaptureActions").innerHTML=`${button("mCapture","🎯 Capture this into a scan profile")}`;
    get("mCapture").onclick=captureMacd;
  }catch(e){get("mReplayResult").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
}
async function captureMacd(){
  const b=get("mCapture");busy(b,true,"Capturing…");
  try{
    const base=state.macdProfiles[get("mProfile").value];
    const profile=await api("/api/macd/capture",{method:"POST",body:JSON.stringify({
      replay:state.lastMacdReplay,base_profile:base,tolerance_pct:+get("mTol").value,require_mode:"All enabled"
    })});
    state.capturedMacdProfile=profile;saveState();
    get("mCaptureActions").innerHTML=`
      ${notice("Captured. Save it as a named profile below.","success")}
      ${field("mNewName","Profile name",`${state.lastMacdReplay.ticker} captured`,"text")}
      ${button("mSaveProfile","Save captured profile","good")}`;
    get("mSaveProfile").onclick=saveCapturedProfile;
  }catch(e){get("mCaptureActions").innerHTML=notice(esc(e.message),"error")}finally{busy(b,false)}
}
function saveCapturedProfile(){
  const name=get("mNewName").value.trim();
  if(!name||!state.capturedMacdProfile)return;
  state.macdProfiles[name]=state.capturedMacdProfile;state.activeMacdProfile=name;saveState();
  get("mCaptureActions").innerHTML=notice(`Saved <b>${esc(name)}</b> on this device.`,"success");drawProfiles();
}
function drawProfiles(){
  const el=get("mProfiles");if(!el)return;
  const names=Object.keys(state.macdProfiles||{});
  el.innerHTML=names.length?names.map(n=>card(n,n===state.activeMacdProfile?"Active":"Saved","Tap the selector above to use this profile")).join(""):notice("No profiles saved.");
}

function renderSettings(){
  const el=get("page-settings");
  const view=((state.ui||{}).settings)||"App";
  let body="";
  if(view==="App"){
    body=`
      ${notice("<b>No PC is required once this app is deployed.</b><br>Market calculations run on the hosted server. Personal account/risk/Sabio/MACD settings in this build are stored in this browser/PWA's local storage.")}
      <div class="card">
        <div class="kicker">Install</div><div class="main">Add to Home Screen</div>
        <div class="sub">Android/Chrome: use Install app. iPhone/Safari: Share → Add to Home Screen. Once installed it opens like an app.</div>
      </div>`;
  }else if(view==="Backup"){
    body=`
      <h3>Backup / transfer your private settings</h3>
      ${button("exportSettings","Export settings JSON")}
      <div class="field"><label>Import settings JSON</label><input id="importFile" type="file" accept=".json,application/json"></div>
      ${button("resetSettings","Reset device settings","danger")}`;
  }else{
    body=`<h3>Server</h3><div id="serverInfo">${card("API","Checking…","")}</div>`;
  }
  el.innerHTML=`<h2>⚙️ App / Privacy</h2>${subnav("settings",["App","Backup","Server"],"App")}${body}`;
  wireSubnav("settings",renderSettings);
  if(view==="Backup"){
    get("exportSettings").onclick=()=>{
      const blob=new Blob([JSON.stringify(state,null,2)],{type:"application/json"});
      const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download="swing-score-mobile-settings.json";a.click();URL.revokeObjectURL(a.href);
    };
    get("importFile").onchange=async e=>{
      const f=e.target.files[0];if(!f)return;
      try{const incoming=JSON.parse(await f.text());if(!incoming||typeof incoming!=="object"||!incoming.account||!incoming.position)throw new Error();if(!confirm("Replace this device’s current settings and saved research with this backup?"))return;if(saveState(merge(defaults,incoming)))location.reload()}catch{alert("Invalid settings file.")}
    };
    get("resetSettings").onclick=()=>{if(confirm("Reset all settings saved on this device?")){if(saveState(clone(defaults)))location.reload()}};
  }
  if(view==="Server"){
    api("/api/health").then(h=>get("serverInfo").innerHTML=card("Hosted API",h.ok?"Online":"Offline",`Version ${h.version}`,"good")).catch(e=>get("serverInfo").innerHTML=notice(esc(e.message),"error"));
  }
}

function renderPage(name){
  if(Hosted.pages.includes(name))Hosted.render(name);
  else if(name==="home")renderHome();
  else if(name==="discover")renderDiscover();
  else if(name==="analyze")renderAnalyze();
  else if(name==="plan")renderPlan();
  else if(name==="learn")renderLearn();
  else if(name==="system")renderSystem();
  else if(name==="health")renderHealth();
  else if(name==="momentum")renderMomentum();
  else if(name==="risk")renderRisk();
  else if(name==="timeframes")renderTimeframes();
  else if(name==="gex")renderGex();
  else if(name==="candle")renderCandleVolume();
  else if(name==="pressure")renderPressure();
  else if(name==="exit")renderExit();
  else if(name==="bounce")renderBounce();
  else if(name==="inverse")renderInverse();
  else if(name==="sabio")renderSabio();
  else if(name==="macd")renderMacd();
  else renderSettings();
}

Hosted.start();
if(navigator.onLine)health();else Hosted.health(null);
window.addEventListener("online",health);
setInterval(()=>{if(!document.hidden && navigator.onLine)health()},60000);

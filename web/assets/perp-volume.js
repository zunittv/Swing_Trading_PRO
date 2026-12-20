/* Opt-in direct exchange reader. No wallet, account, orders or trade addresses. */
(() => {
"use strict";
const url="https://api.hyperliquid.xyz/info", socketURL="wss://api.hyperliquid.xyz/ws";
const n=(v,d=2)=>v==null||!Number.isFinite(v)?"—":v.toLocaleString("en-US",{maximumFractionDigits:d});
const units=v=>v==null?"—":n(v,v<10?6:v<1000?3:2);
const stamp=t=>new Date(t).toLocaleTimeString([], {hour12:false,hour:"2-digit",minute:"2-digit",second:"2-digit"});
const toList=x=>Array.isArray(x)?x:[x];
const $=(el,sel)=>el.querySelector(sel);
const positive=x=>x!=null&&x!==""&&Number.isFinite(+x)&&+x>0;
const validCoin=x=>typeof x==="string"&&/^[a-zA-Z0-9._:-]{1,55}$/.test(x);
let names=null,namesAt=0;
function eligible(raw){
  const listings=new Set();
  if(Array.isArray(raw))for(const item of raw){
    const meta=Array.isArray(item)?item[0]:item;
    if(!Array.isArray(meta?.universe))continue;
    for(const m of meta.universe)if(!m?.isDelisted&&validCoin(m?.name))listings.add(m.name);
  }
  if(!listings.size)throw Error("Directory unavailable");
  return [...listings].sort((a,b)=>Number(b.startsWith("xyz:"))-Number(a.startsWith("xyz:"))||a.localeCompare(b));
}
function match(list,symbol){
  const s=String(symbol||"").trim().toUpperCase();
  if(!s)return "";
  const exact=x=>list.find(k=>k.toUpperCase()===x.toUpperCase())||"";
  if(s.startsWith("HL:"))return exact(s.slice(3));
  if(s.includes(":"))return exact(s);
  if(/-(USD|USDC|USDT)$/.test(s))return exact(s.split("-")[0]);
  if(s==="DEMO")return exact("xyz:SOXL");
  if(s==="XAUUSD")return exact("xyz:GOLD");
  return exact("xyz:"+s)||(s==="SOFI"?exact("para:SOFI"):"");
}
async function info(body,signal){
  const abort=new AbortController(),cancel=()=>abort.abort(),timer=setTimeout(cancel,12000);
  signal.addEventListener("abort",cancel,{once:true});
  try{
    const r=await fetch(url,{method:"POST",credentials:"omit",redirect:"error",referrerPolicy:"no-referrer",
      headers:{"Content-Type":"application/json"},body:JSON.stringify(body),signal:abort.signal});
    if(!r.ok)throw Error("Market unavailable");
    return await r.json();
  }finally{clearTimeout(timer);signal.removeEventListener("abort",cancel)}
}
class Flow {
  constructor(coin,minutes,start){
    this.coin=coin;this.step=minutes*60000;this.interval=minutes+"m";
    this.bars=new Map();this.clearTrades(start);
  }
  clearTrades(start){this.started=start;this.tape=new Map();this.capped=false;this.lastTrade=0}
  candle(data,now){
    const floor=now-now%this.step;
    for(const r of toList(data)){
      if(!r||r.s!==this.coin||r.i!==this.interval||!Number.isSafeInteger(r.t)||r.t%this.step||
         r.t>floor||r.t<floor-15*this.step||!Number.isSafeInteger(r.n)||r.n<0||
         !Number.isFinite(+r.v)||r.v==null||r.v===""||+r.v<0||!positive(r.c))continue;
      const prev=this.bars.get(r.t);
      // Each update replaces the candle, even when a snapshot races the stream.
      if(prev&&(r.n<prev.count||+r.v<prev.volume))continue;
      this.bars.set(r.t,{volume:+r.v,count:r.n,price:+r.c});
    }
    for(const t of this.bars.keys())if(t<floor-15*this.step)this.bars.delete(t);
  }
  trades(data,now){
    for(const r of toList(data)){
      if(!r||r.coin!==this.coin||!["A","B"].includes(r.side)||!Number.isSafeInteger(r.time)||
         !Number.isSafeInteger(r.tid)||r.tid<0||!positive(r.sz)||r.time<Math.max(now-60000,this.started)||
         r.time>now+2000)continue;
      const id=r.time+"/"+r.tid;
      if(this.tape.has(id))continue;
      this.tape.set(id,{time:r.time,qty:+r.sz,buy:r.side==="B"});
      this.lastTrade=Math.max(this.lastTrade,r.time);
      if(this.tape.size>30000){this.capped=true;this.tape.delete(this.tape.keys().next().value)}
    }
  }
  view(now){
    const floor=now-now%this.step;
    const bars=Array.from({length:14},(_,i)=>this.bars.get(floor-(13-i)*this.step)||null);
    const prev=bars.at(-2),prior=bars.slice(0,12);
    const avg=prior.every(Boolean)?prior.reduce((t,b)=>t+b.volume,0)/12:null;
    let buy=0,sell=0;
    for(const [id,row] of this.tape){
      if(row.time<=now-60000)this.tape.delete(id);
      else if(row.buy)buy+=row.qty;
      else sell+=row.qty;
    }
    return {floor,bars,current:bars.at(-1),prev,relative:avg>0&&prev?prev.volume/avg:null,buy,sell,
      pct:buy+sell>0&&!this.capped?100*buy/(buy+sell):null,
      observed:Math.max(0,Math.min(60,Math.floor((now-this.started)/1000)))};
  }
}
if(typeof module!=="undefined"&&module.exports){module.exports={Flow,eligible,match};return}
function connect(panel,coin,minutes){
  const controller=new AbortController();
  const flow=new Flow(coin,minutes,Date.now());
  let socket,stopped=false,live=false,lastMsg=0,attempt=0,retry,tick,lastPing=0,refreshing=false;
  let lastFetch=0,lastGood=0,barAck=false,tradeAck=false;
  const field=key=>$(panel,'[data-hv="'+key+'"]');
  const put=(key,v)=>{const e=field(key);if(e.textContent!==v)e.textContent=v};
  const graf=field("bars");
  graf.replaceChildren(...Array.from({length:14},()=>document.createElement("i")));
  function render(){
    if(stopped)return;
    const now=Date.now(),s=flow.view(now),ready=live&&barAck&&now-lastMsg<45000;
    const fallback=!ready&&lastGood&&now-lastGood<=26000;
    const usable=ready||fallback;
    const state=ready?"Streaming":fallback?"Snapshot":refreshing?"Connecting…":"Disconnected";
    put("state",state);field("state").className=ready?"hv-stream":"hv-pause";
    put("volume",usable?units(s.current?.volume):"—");
    put("count",usable?n(s.current?.count,0):"—");
    put("ratio",usable&&s.relative!=null?n(s.relative)+"×":"—");
    put("prior",usable?"Last closed "+units(s.prev?.volume)+" · "+stamp(s.floor)+" local":"Last closed —");
    put("interval",minutes+"m so far");
    const max=Math.max(...s.bars.map(b=>b?.volume||0),0.000001);
    for(let i=0;i<14;i++){
      const bar=usable?s.bars[i]:null,node=graf.children[i];
      node.style.height=(bar?Math.max(2,bar.volume/max*100):2)+"%";
      node.className=bar?i===13?"current":"":"missing";
      node.title=stamp(s.floor+(i-13)*flow.step)+" · "+(bar?units(bar.volume)+" base units":"No candle");
    }
    const active=ready&&tradeAck&&!flow.capped;
    put("window",active?"Observed "+s.observed+"s":flow.capped?"Flow incomplete":"Flow unavailable");
    const split=active&&s.pct!==null;
    put("buy",split?"Buy "+n(s.pct,1)+"%":"Buy —");
    put("sell",split?"Sell "+n(100-s.pct,1)+"%":"Sell —");
    field("meter").hidden=!split;
    field("meter").value=split?s.pct:0;
    put("qty",split?units(s.buy)+" bought · "+units(s.sell)+" sold":"");
    put("last",!usable?"Reconnecting. Live totals are hidden.":!ready?"Snapshot "+stamp(lastGood)+" · Reconnecting":
      !s.current?"Waiting for the first reported trade in this bar.":flow.lastTrade?
      "Last trade "+stamp(flow.lastTrade)+" local":"Waiting for new trades.");
  }
  async function fetchBars(){
    if(refreshing||stopped)return;
    const now=lastFetch=Date.now();refreshing=true;render();
    try{
      const rows=await info({type:"candleSnapshot",req:{coin,interval:flow.interval,startTime:now-flow.step*15,endTime:now}},controller.signal);
      if(stopped||!Array.isArray(rows)||!rows.length||!rows.some(r=>r.s===coin&&r.i===flow.interval))return;
      flow.candle(rows,Date.now());lastGood=Date.now();
    }catch{}finally{refreshing=false;render()}
  }
  function reconnect(){
    if(stopped||retry)return;
    live=barAck=tradeAck=false;flow.clearTrades(Date.now());render();
    retry=setTimeout(()=>{retry=null;open()},Math.min(30000,3000*2**Math.min(4,attempt++))+Math.random()*500);
  }
  function open(){
    if(stopped)return;
    lastMsg=Date.now();lastPing=lastMsg;
    let ws;
    try{ws=socket=new WebSocket(socketURL)}catch{reconnect();return}
    function send(x){try{ws.send(JSON.stringify(x))}catch{ws.close()}}
    ws.onopen=()=>{
      if(stopped||ws!==socket)return;
      live=true;lastMsg=Date.now();flow.clearTrades(lastMsg);
      send({method:"subscribe",subscription:{type:"candle",coin,interval:flow.interval}});
      send({method:"subscribe",subscription:{type:"trades",coin}});
      if(attempt)fetchBars();
    };
    ws.onmessage=e=>{
      if(stopped||ws!==socket)return;
      let msg;try{msg=JSON.parse(e.data)}catch{return}
      const now=lastMsg=Date.now();
      if(msg.channel==="subscriptionResponse"&&msg.data?.method==="subscribe"){
        const sub=msg.data.subscription;
        if(sub?.coin===coin){
          if(sub.type==="candle"&&sub.interval===flow.interval)barAck=true;
          if(sub.type==="trades")tradeAck=true;
        }
      }else if(msg.channel==="candle"){flow.candle(msg.data,now)}
      else if(msg.channel==="trades"){flow.trades(msg.data,now)}
      else if(msg.channel==="error"){ws.close();return}
      if(barAck&&tradeAck)attempt=0;
    };
    ws.onclose=()=>{if(socket===ws)reconnect()};
    ws.onerror=()=>ws.close();
  }
  fetchBars();open();
  tick=setInterval(()=>{
    const now=Date.now();
    if(socket?.readyState===1&&now-lastPing>20000){
      lastPing=now;try{socket.send('{"method":"ping"}')}catch{socket.close()}
    }
    if(now-lastMsg>45000&&socket&&socket.readyState<2){
      const prior=socket;socket=null;prior.close();reconnect();
    }
    if(now-lastFetch>(live&&barAck?60000:12000))fetchBars();
    render();
  },500);
  return ()=>{stopped=true;clearTimeout(retry);clearInterval(tick);controller.abort();socket?.close()};
}
class Panel{
  constructor(root){
    this.root=root;this.active=true;this.symbol="DEMO";this.manual="";this.minutes=1;this.run=0;
    this.root.innerHTML='<details class="hv"><summary><strong>Hyperliquid volume</strong><span class="hv-type">PERP</span><span data-hv="tag">Open</span></summary>'+
      '<section><div class="hv-picker"><select aria-label="Perpetual contract" data-hv="coin"></select><div role="group" aria-label="Volume interval">'+
      [1,5,15].map(v=>'<button type="button" data-hv-period="'+v+'" aria-pressed="'+(v===1)+'">'+v+'m</button>').join("")+'</div></div>'+
      '<div class="hv-match" data-hv="match"></div><div class="hv-strip"><b data-hv="name"></b><span data-hv="state" role="status"></span></div>'+
      '<div data-hv="data" hidden><div class="hv-metrics"><span><small data-hv="interval">1m so far</small><b data-hv="volume"></b></span>'+
      '<span><small>Trades</small><b data-hv="count"></b></span><span><small>Last / avg</small><b data-hv="ratio"></b></span></div>'+
      '<div data-hv="bars" class="hv-bars" role="img" aria-label="Last thirteen closed volume bars followed by the current partial bar"></div>'+
      '<div class="hv-strip hv-note"><span data-hv="prior"></span><span>Base units</span></div>'+
      '<div class="hv-strip hv-flow"><b data-hv="buy"></b><span data-hv="window"></span><b data-hv="sell"></b></div>'+
      '<progress data-hv="meter" hidden max="100" aria-label="Buy-initiated share of observed volume"></progress>'+
      '<div data-hv="qty" class="hv-note"></div><div data-hv="last" class="hv-note"></div></div>'+
      '<p>Perpetual volume only. Stock volume and scores stay separate.</p>'+
      '<details class="hv-info"><summary>How to read this</summary><p>The bright bar is still forming. Last / avg compares the last completed bar with the previous 12 closed bars. Missing data shows a dash. Bars are in the contract’s base units.</p>'+
      '<p>Buy and sell show initiating trades by size observed since connection, up to 60 seconds. This does not identify long or short inventory. A reconnect restarts the observation window.</p>'+
      '<p>Your device connects to Hyperliquid for the selected contract while this panel is open. No account or wallet is used. Data may lag. Times are local.</p></details>'+
      '<button data-hv="retry" type="button" hidden>Retry connection</button></section></details>';
    this.box=$(root,".hv");
    this.get=k=>$(root,'[data-hv="'+k+'"]');
    this.box.ontoggle=()=>this.refresh();
    this.get("coin").addEventListener("change",e=>{this.manual=e.target.value;this.refresh()});
    this.get("retry").onclick=()=>{namesAt=0;this.refresh()};
    root.querySelectorAll("[data-hv-period]").forEach(b=>b.onclick=()=>{
      if(this.minutes===+b.dataset.hvPeriod)return;
      this.minutes=+b.dataset.hvPeriod;
      root.querySelectorAll("[data-hv-period]").forEach(a=>a.setAttribute("aria-pressed",String(a===b)));
      this.refresh();
    });
    this.controller=new AbortController();
    const events={signal:this.controller.signal};
    document.addEventListener("visibilitychange",()=>this.refresh(),events);
    for(const event of ["online","offline","pageshow"])window.addEventListener(event,()=>this.refresh(),events);
    window.addEventListener("pagehide",()=>this.stop(),events);
  }
  follow(ticker,active=true){
    if(this.symbol===ticker&&active===this.active)return;
    if(this.symbol!==ticker)this.manual="";
    this.symbol=ticker;
    this.active=active;
    this.refresh();
  }
  stop(){
    this.run++;clearTimeout(this.timer);this.lookup?.abort();this.end?.();this.end=null;
  }
  destroy(){
    this.stop();this.controller.abort();this.box.ontoggle=null;this.active=false;this.root.replaceChildren();
  }
  refresh(){
    this.stop();
    this.get("data").hidden=true;this.get("retry").hidden=true;
    this.get("name").textContent=this.get("match").textContent="";
    this.get("state").textContent="";this.get("tag").textContent="Open";
    this.get("coin").replaceChildren(new Option("Select contract",""));
    if(!this.active||!this.box.open||document.hidden)return;
    this.get("tag").textContent="Close";
    if(!navigator.onLine){this.get("state").textContent="Offline · Paused";return}
    this.get("state").textContent="Looking up markets…";
    const ticket=this.run;
    this.timer=setTimeout(()=>this.load(ticket),350);
  }
  async load(ticket){
    if(ticket!==this.run)return;
    this.lookup=new AbortController();
    try{
      if(!names||Date.now()-namesAt>600000){
        const results=await info({type:"allPerpMetas"},this.lookup.signal);
        if(ticket!==this.run)return;
        names=eligible(results);namesAt=Date.now();
      }
      const suggestion=match(names,this.symbol);
      const coin=this.manual&&names.includes(this.manual)?this.manual:suggestion;
      const options=this.get("coin");
      options.replaceChildren(new Option("Choose a contract",""),...names.map(s=>new Option(s,s)));
      options.value=coin;
      if(!coin){this.get("state").textContent="No matching contract. Choose one above.";return}
      this.get("name").textContent=coin;
      this.get("match").textContent=this.symbol==="DEMO"?"Real market · Separate from the synthetic chart":coin!==suggestion?"Manual selection · Independent of the Desk ticker":"";
      this.get("data").hidden=false;
      this.end=connect(this.root,coin,this.minutes);
    }catch{
      if(ticket!==this.run)return;
      this.get("state").textContent="Contract directory unavailable.";
      this.get("retry").hidden=false;
    }
  }
}
window.PerpVolume=Panel;
})();

"use strict";
const $=id=>document.getElementById(id);
const preview=document.body.hasAttribute("data-preview");
const escapeHTML=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const price=v=>Number(v).toFixed(2), usd=v=>"$"+price(v);
const pct=v=>(v>0?"+":"")+price(v)+"%";
const clock=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",hourCycle:"h23",hour:"2-digit",minute:"2-digit"});
const day=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",month:"short",day:"numeric"});
const dateText=v=>day.format(new Date(v));
const timeText=v=>clock.format(new Date(v));
const tone=n=>n>=0?"good":"bad";
const meter=(n,color,label)=>`<meter class="tone${color}" min="0" max="100" value="${Number(n)}" aria-label="${escapeHTML(label)}"></meter>`;
const minmax=(v,a,b)=>Math.max(a,Math.min(v,b));
const candles=()=>period===2?research.bars:research.bars.slice(-(research.sessions?.at(-1)||78));
let period=1,selected=new Set(),research,account,marketTicker,rr=1.5,geometry,index,request=0;
let currentEmail="",pending=false;
function showMessage(s=""){
  $("flash").textContent=s;
  $("flash").hidden=!s;
}
async function api(path,body,raw=false){
  if(preview&&!path.startsWith("/samples/"))throw Error("This preview uses sample data only.");
  const req={cache:"no-store",credentials:"same-origin",redirect:"error"};
  if(body!==undefined){
    req.method="POST";
    req.headers={"Content-Type":raw?"text/csv":"application/json","X-Swing":"1"};
    req.body=raw?body:JSON.stringify(body);
  }
  let res,data;
  try{res=await fetch(path,req);data=await res.json()}
  catch{throw Error("Could not reach the service. Check your connection and try again.")}
  if(!res.ok){
    if(body!==undefined&&(res.status===401||res.status===403))loadAccount().catch(()=>{});
    throw Error(typeof data.detail==="string"?data.detail:"Check your input and try again.");
  }
  return data;
}
function showReadout(i,guide){
  if(!geometry)return;
  const {bars,x,y,top,bottom}=geometry;
  index=minmax(i,0,bars.length-1);
  const b=bars[index],x1=x(index),y1=y(b.close);
  const s=`${dateText(b.time)} · ${timeText(b.time)} ET`;
  $("readout").innerHTML=`<span>${s}</span>`+[["O",b.open],["H",b.high],["L",b.low],["C",b.close]].map(([name,v])=>`<span><i>${name}</i>${price(v)}</span>`).join("")+`<span><i>V</i>${b.volume.toLocaleString("en-US",{notation:"compact",maximumFractionDigits:1})}</span>`;
  $("plot").setAttribute("aria-valuenow",index+1);
  $("plot").setAttribute("aria-valuetext",$("readout").innerText.replace(/\n/g," "));
  $("cursor").innerHTML=guide?`<path d="M${x1} ${top}V${bottom}" stroke="#b1cadb" stroke-dasharray="4 3"/><circle cx="${x1}" cy="${y1}" fill="#112333" r="4" stroke="#fff" stroke-width="2"/>`:"";
}
function plot(){
  if(!research||$("work").hidden)return;
  const bars=candles(),list=research.plays.filter(r=>selected.has(r.id)),box=$("plot");
  const width=Math.floor(box.clientWidth);
  if(width<150)return;
  const height=width<470?271:width<630?307:339;
  const top=23,bottom=height-61;
  const values=[research.price].concat(bars.flatMap(b=>[b.high,b.low])).concat(list.flatMap(p=>[p.entry,p.stop,p.target]));
  const hi=Math.max(...values),lo=Math.min(...values),margin=Math.max((hi-lo)*.075,.01);
  const left=2,right=width-Math.ceil(price(hi+margin).length*(width<470?6.8:7.6))-16;
  const lane=Math.min(width<470?24:41,(right-left)*.44/Math.max(1,list.length));
  const split=right-lane*list.length,step=(split-left-3)/bars.length;
  const x=i=>left+step*(i+.5),y=p=>bottom-(bottom-top)*(p-lo+margin)/(hi-lo+margin*2);
  const bar=(x1,y1,w,h,c,opacity=1)=>`<rect x="${x1}" y="${y1}" width="${w}" height="${Math.max(.9,h)}" fill="${c}" opacity="${opacity}"/>`;
  const line=(x1,y1,x2,y2,c,w=1,dash="")=>`<path d="M${x1},${y1} L${x2},${y2}" stroke="${c}" stroke-width="${w}" stroke-dasharray="${dash||"none"}"/>`;
  const text=(x1,y1,s,c="#93a9c0",anchor="start")=>`<text x="${x1}" y="${y1}" fill="${c}" text-anchor="${anchor}">${escapeHTML(s)}</text>`;
  const mint="#60dfb6",coral="#fa8b82",blue="#93d6ff",spot=y(research.price);
  let svg=`<svg viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" aria-hidden="true">`;
  if(list.length)svg+=bar(split,top,right-split,bottom-top,"#14202d");
  for(let i=0;i<=5;i++){
    const value=hi+margin-(hi-lo+2*margin)*i/5,sy=y(value);
    svg+=line(0,sy,right,sy,"#223343");
    if(Math.abs(sy-spot)>19)svg+=text(width-4,sy+4,price(value),"#94a9bd","end");
  }
  const maxVol=Math.max(1,...bars.map(b=>b.volume));
  const cols=Math.min(bars.length,Math.max(2,Math.min(6,Math.floor((split-left)/69))));
  for(let i=0;i<cols;i++){
    const j=cols===1?0:Math.round(i*(bars.length-1)/(cols-1)),cx=x(j);
    svg+=line(cx,top,cx,bottom,"#1d2c39",1,"3 4");
    svg+=text(cx,height-5,timeText(bars[j].time),"#99aec2",i===0?"start":i===cols-1?"end":"middle");
  }
  if(period===2){
    const splitAt=research.sessions?.[0]||78,center=x(splitAt)-step/2;
    svg+=line(center,top-5,center,height-22,"#66829b",1,"3 3");
    svg+=text(1,14,dateText(bars[0].time))+text(Math.min(center+6,split-50),14,dateText(bars[splitAt].time));
  }
  for(const r of list)svg+=line(0,y(r.entry),split,y(r.entry),r.side==="Long"?"#2e645a":"#83484b",1,"3 5");
  bars.forEach((b,i)=>{
    const cx=x(i),c=b.close>=b.open?mint:coral;
    const bw=Math.min(16,Math.max(.7,step*.65)),vh=b.volume/maxVol*30;
    svg+=line(cx,y(b.high),cx,y(b.low),c,Math.min(1.3,bw))+
      bar(cx-bw/2,y(Math.max(b.open,b.close)),bw,Math.abs(y(b.open)-y(b.close)),c)+
      bar(cx-bw/2,height-23-vh,bw,vh,c,.36);
  });
  if(list.length)svg+=line(split,top,split,bottom,"#3b5165");
  svg+=line(0,spot,right,spot,blue,1,"4 5");
  list.forEach((r,i)=>{
    const cx=split+lane*(i+.5),e=y(r.entry),a=y(r.target),b=y(r.stop),w=lane*.65;
    const col=r.side==="Long"?mint:coral;
    svg+=text(cx,14,r.id,col,"middle");
    svg+=bar(cx-w/2,Math.min(e,a),w,Math.abs(a-e),mint,.20)+bar(cx-w/2,Math.min(e,b),w,Math.abs(b-e),coral,.21);
    for(const [yy,c] of [[a,mint],[b,coral],[e,"#e4f3ff"]])svg+=line(cx-w/2,yy,cx+w/2,yy,c,1.9);
    svg+=`<circle cx="${cx}" cy="${e}" r="2.8" fill="#fff"/>`;
  });
  svg+=bar(right+3,spot-10,width-right-3,20,"#85ccff")+text(width-4,spot+4,price(research.price),"#0b1b2c","end");
  box.innerHTML=svg+'<g id="cursor"></g></svg>';
  box.setAttribute("aria-valuemax",bars.length);
  geometry={bars,x,y,left,top,bottom,split,step};
  showReadout(bars.length-1,false);
}
function pointer(e){
  if(!geometry)return;
  const {left,split,step,bars}=geometry;
  const px=e.clientX-$("plot").getBoundingClientRect().left;
  if(bars.length===1||px>split){showReadout(bars.length-1,false);return}
  showReadout(Math.floor((px-left)/step),true);
}
$("plot").onpointerdown=pointer;
$("plot").onpointermove=pointer;
$("plot").onpointerleave=e=>{if(e.pointerType==="mouse"&&geometry)showReadout(geometry.bars.length-1,false)};
$("plot").onkeydown=e=>{
  const j={ArrowLeft:index-1,ArrowDown:index-1,ArrowRight:index+1,ArrowUp:index+1,Home:0,End:1000}[e.key];
  if(j!==undefined){e.preventDefault();showReadout(j,true)}
};
let frame;
new ResizeObserver(()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(plot)}).observe($("plot"));
function rows(){
  if(!$("table").open)return;
  $("bars").innerHTML=candles().reverse().map(b=>`<tr><td>${dateText(b.time)} ${timeText(b.time)}</td>${[b.open,b.high,b.low,b.close].map(v=>`<td>${price(v)}</td>`).join("")}<td>${b.volume.toLocaleString("en-US")}</td></tr>`).join("");
}
$("table").ontoggle=rows;
function showPlays(){
  const plays=[...research.plays].sort((a,b)=>a.id.localeCompare(b.id));
  const big=plays.some(p=>price(p.entry).length>=7);
  $("choices").innerHTML=plays.map(r=>`<button class="play ${r.side==="Long"?"long":"short"}${big?" large":""}" data-play="${escapeHTML(r.id)}"
    aria-label="${escapeHTML(r.name)} ${escapeHTML(r.side)}, entry ${price(r.entry)}, stop ${price(r.stop)}, target ${price(r.target)}, reward risk ${price(r.rr)}"
    title="${escapeHTML(r.name)} · ${escapeHTML(r.side)}">
    <strong>${escapeHTML(r.id)}</strong><span>${price(r.entry)}</span><span>${price(r.stop)}</span><span>${price(r.target)}</span>
    <span class="${r.eligible?"good":"ratio"}">${price(r.rr)}</span></button>`).join("");
  $("play-info").innerHTML=plays.map(r=>`<p><strong>${escapeHTML(r.id)} · ${escapeHTML(r.name)}</strong> · ${escapeHTML(r.side)} · ${price(r.rr)}R</p>`).join("");
  $("eligible").textContent=`${plays.filter(r=>r.eligible).length} of ${plays.length} meet ${rr}R. Apply to select the matches.`;
  refreshPlays();
}
function refreshPlays(){
  for(const b of $("choices").children)b.setAttribute("aria-pressed",selected.has(b.dataset.play));
  $("all").textContent=selected.size===research.plays.length?"Clear all":"Show all";
  plot();
  if(research)SwingWorkspace.selection();
}
function pickPeriod(v){
  period=v;
  for(const b of $("period").children)b.setAttribute("aria-pressed",+b.dataset.period===period);
  plot();rows();
}
function context(){
  const {scores:s,timeframes:frames,atr}=research;
  $("scores").innerHTML=`<h2>Market structure · ${escapeHTML(s.bias)}</h2>`+
    [["Long",s.long],["Short",s.short],["Alignment",s.alignment]].map(([k,v],i)=>`<div class="score">${k}<strong>${+v}<small>/100</small></strong>${meter(v,i,k)}</div>`).join("")+
    `<p class="hint">15-minute average true range · ${usd(atr)}</p>`;
  $("frames").innerHTML=frames.map(f=>`<div class="frame"><b>${escapeHTML(f.label)}</b>${meter(f.score,2,f.label+" long score")}<b>${+f.score}</b>
    <span class="${f.trend==="Up"?"good":f.trend==="Down"?"bad":""}">${escapeHTML(f.trend)}</span>
    <small>RSI ${Number(f.rsi).toFixed(1)}</small></div>`).join("");
}
const events=["Whipsaw","Pin","Upper rejection","Lower reclaim","Upside hold","Downside hold"];
function setOpen(i){
  const ladder=research.opening.ladder;
  i=minmax(i,0,ladder.length-1);
  const [op,pin,upper,lower,...scores]=ladder[i],gap=100*(op/(research.opening_close||research.price)-1);
  $("op-slider").value=i;
  $("op-slider").setAttribute("aria-valuetext",usd(op));
  $("open-price").value=price(op);
  $("gap").textContent=pct(gap)+" vs close";
  $("gap").className=tone(gap);
  $("levels").innerHTML=[["Reclaim",lower],["Pin",pin],["Reject",upper]].map(([label,v])=>`<span>${label}<b>${usd(v)}</b></span>`).join("");
  $("outcomes").innerHTML=events.map((e,j)=>`<div class="outcome"><span>${e}</span>${meter(scores[j],[3,4,1,0,2,1][j],e)}<b>${+scores[j]}</b></div>`).join("");
}
function chooseOpen(v){
  const o=research.opening;
  setOpen(Math.round((v-o.min)/o.step));
}
$("op-slider").oninput=e=>setOpen(+e.target.value);
$("open-price").onchange=e=>chooseOpen(+e.target.value||research.price);
$("open-price").onkeydown=e=>{if(e.key==="Enter")e.target.blur()};
function render(data,ticker=null,minimum=1.5,apply=false,auto=false){
  const prev=+$("open-price").value;
  research=data;marketTicker=ticker;rr=minimum;

  const {symbol,price:v,asof,change_pct:change,opening:o,synthetic}=data;
  $("loading").hidden=true;$("work").hidden=false;
  $("symbol").textContent=symbol;
  $("asof").textContent=dateText(asof)+", "+new Date(asof).getUTCFullYear();
  $("source").textContent=synthetic?"Synthetic data":"US stocks & ETFs";
  $("feed-status").hidden=synthetic;
  $("model-ref").textContent="";
  if(!synthetic){
    $("feed-label").textContent=data.market_status;
    $("feed-label").className=data.market_status==="Delayed"?"lag":"";
    $("stamp").textContent=data.quote_interval+"m close "+dateText(data.quote_time)+" "+timeText(data.quote_time)+" ET · Chart through "+dateText(asof)+" "+timeText(asof)+" ET";
    $("model-ref").textContent="Based on the "+dateText(data.opening_ref)+" close of "+usd(data.opening_close)+" and current trend scores.";
    const td=data.provider==="twelvedata";
    $("attribution").innerHTML=td?'Data provided by <a href="https://twelvedata.com/" rel="noopener noreferrer" target="_blank">Twelve Data</a>':'Data provided by <a href="https://finazon.io/" rel="noopener noreferrer" target="_blank">Finazon</a>';
  }
  $("mode").textContent=synthetic?"INTERACTIVE PREVIEW":"MEMBER DESK";
  $("sample").hidden=synthetic;
  $("price").textContent=usd(v);
  $("change").textContent=pct(change);
  $("change").className=tone(change);
  $("change").title="Change from prior session close";
  if(!auto){
    $("rr").value=rr;
    selected=new Set(data.plays.filter(p=>p.eligible).map(p=>p.id));
  }
  showPlays();pickPeriod(apply?period:1);context();
  $("op-slider").max=o.ladder.length-1;
  $("low").textContent=usd(o.min);$("high").textContent=usd(o.max);
  $("open-price").min=o.min;$("open-price").max=o.max;
  $("support").textContent=`${o.samples} historical opens · ${preview?1.5:rr}R model. Scenarios can overlap. Scores are not probabilities.`;
  chooseOpen(apply&&prev>=o.min&&prev<=o.max?prev:o.price);
  $("notes").innerHTML=`<p>Long and short scores combine trend and pressure across four timeframes. The 15-minute score carries half of the weight. Alignment measures how strongly the trend directions agree. Timeframe bars show long support.</p>
    <p>The slider snaps to the nearest tested price. Opening levels reference the previous high, low and close. The model blends historical outcomes for similar gaps with the broader sample and adjusts for the current setup.</p>
    <h3>Historical opens</h3>
    <p>Each count shows occurrences out of graded sessions across all gaps. The first three sessions establish a baseline. These counts stay fixed when you move the slider.</p>
    <ul class="counts">${["whipsaw","pin","rejection","reclaim","upside","downside"].map((key,i)=>{
      const [hits,total]=o.history[key];
      return `<li>${events[i]}<b>${+hits} / ${+total}</b></li>`;
    }).join("")}</ul>
    <p>Thresholds use a typical first-half-hour range, currently ${usd(o.range)}. A whipsaw crosses 32% of that range on both sides of the open in different bars. Ambiguous same-bar crossings are skipped. A pin ends with two closes within 16% of the range around the pin level. Holds require two closes beyond the 32% threshold on one side.</p>
    <p>Rejection and reclaim require a touch of the upper or lower level followed by a move back of at least 18% of the range by minute 15.</p>`+
    data.notes.map(n=>`<p>${escapeHTML(n)}</p>`).join("");
  SwingWorkspace.onData();
}
function finderError(message=""){
  $("finder-error").textContent=message;
  $("finder-error").hidden=!message;
}
function finderMode(){
  const enabled=account?.active&&account?.ticker_access;
  $("run").textContent=enabled?"Analyze":account?.configured?"Sign in":"Open chart";
  $("finder-info").textContent=enabled
    ?"Refreshes every minute while visible. US regular hours only. Coverage and delays vary by provider."
    :account?.configured?(account?.active?"Ticker service unavailable. Contact support.":"Sign in to access member research. DEMO uses synthetic prices.")
    :"Open a chart on TradingView in another tab. Prices may be delayed. Sample plays here stay on DEMO.";
  if(account?.configured)$("offer").textContent=account.ticker_access
    ?"Compare up to ten setups in Planner and test opening scenarios for supported US stocks and ETFs. Analysis uses regular-session data. Coverage and delays vary."
    :"Ticker analysis is currently unavailable. You can still explore the sample using fictional prices.";
  if(account?.active)$("run").textContent=enabled?"Analyze":"Account";
  else if(account?.signed_in)$("run").textContent="Account";
}
function finder(show){
  if(modal.open)modal.close();
  $("finder").hidden=!show;
  $("lookup").setAttribute("aria-expanded",String(show));
  if(show){finderMode();$("finder").scrollIntoView({block:"nearest"}); $("ticker").focus()}
}
let freshening=false;
async function analyze(ticker,symbol,minimum,apply=false,auto=false){
  const token=++request;
  const qs=new URLSearchParams({rr:minimum});
  if(ticker)qs.set("symbol",ticker);
  const result=preview&&apply?research:await api(preview?"/samples/1.5.json":(ticker?"/api/market?":"/api/demo?")+qs,ticker?{}:undefined);
  if(token!==request)return;
  if(preview)result.plays.forEach(r=>r.eligible=r.rr>=minimum);
  if(ticker&&(result.symbol!==ticker||result.synthetic))throw Error("Could not match this symbol.");
  render(result,ticker,minimum,apply,auto);showMessage();finderError();
}
$("ticker-form").onsubmit=async e=>{
  e.preventDefault();
  const sym=$("ticker").value.trim().toUpperCase();
  $("ticker").value=sym;
  if(!/^[A-Z][A-Z0-9]{0,6}([.-][A-Z])?$/.test(sym)){
    finderError("Use a US ticker, for example SOXL or NVDA.");return;
  }
  finderError();
  if(!account?.configured){
    window.open("https://www.tradingview.com/chart/?symbol="+encodeURIComponent(sym),"_blank","noopener,noreferrer");
    return;
  }
  if(!account?.active||!account?.ticker_access){accountView();return}
  $("run").disabled=true;$("run").textContent="Loading…";
  try{await analyze(sym,sym,rr)}
  catch(err){finderError(sym+" · "+err.message+" The chart below still shows "+(research?.symbol||"the sample")+".")}
  finally{$("run").disabled=false;finderMode()}
};
async function refresh(){
  if(!marketTicker||!account?.active||document.hidden||SwingWorkspace.busy()||pending||freshening||modal.open||$("run").disabled||$("risk").querySelector("button").disabled)return;
  const symbol=marketTicker;
  freshening=true;
  try{
    await analyze(symbol,symbol,rr,true,true);
  }catch(err){
    if(marketTicker===symbol){
      $("feed-label").textContent="Refresh failed · Last snapshot";
      $("feed-label").className="lag";showMessage(err.message);
    }
  }finally{freshening=false}
}
setInterval(refresh,60000);
document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh()});
async function demo(){
  try{await analyze(null,"DEMO",1.5)}
  catch(e){$("loading").hidden=false;$("loading").innerHTML=`${escapeHTML(e.message)} <button data-act="sample">Retry sample</button>`}
}
$("risk").onsubmit=async e=>{
  e.preventDefault();
  const button=e.target.querySelector("button");
  button.disabled=true;
  try{await analyze(marketTicker,research.symbol,+$("rr").value,true)}
  catch(err){$("eligible").textContent=err.message;$("rr").value=rr}
  finally{button.disabled=false}
};

// All account and access decisions come from the server, including after Checkout.
const modal=$("modal");
function openModal(title,body){
  $("modal-title").textContent=title;
  $("modal-body").innerHTML=body;
  $("modal-error").hidden=true;
  if(!modal.open)modal.showModal();
  const first=modal.querySelector("input[autocomplete],input[type=radio]:checked")||modal.querySelector("#modal-body button");
  if(first)first.focus();
}
function modalError(message){
  $("modal-error").hidden=false;
  $("modal-error").textContent=message;
}
const rates={monthly:429,yearly:4299};
let selectedPlan="monthly";
function rateText(plan,a){
  return usd(rates[plan]/100)+" "+a.currency+" per "+(plan==="yearly"?"year":"month");
}
function canSell(a){
  return a.configured&&a.sales_open===true&&a.amount===rates.monthly&&canDisplay(a);
}
function planChoices(){
  const options=$("plan-options").cloneNode(true);
  options.removeAttribute("id");
  options.hidden=false;
  for(const input of options.querySelectorAll("input")){
    input.name="plan";
    input.toggleAttribute("checked",input.value===selectedPlan);
  }
  return options.outerHTML;
}
function agreement(){
  const consent=$("agreement");
  if(!consent)return;
  $("accept").checked=false;
  consent.textContent=(account.test_mode?"I agree to test a subscription for ":"I agree to the terms and recurring charges of ")+
    rateText(selectedPlan,account)+(account.test_mode?". No real payment will be taken.":" plus applicable taxes until I cancel in Account.");
}
document.addEventListener("change",e=>{
  const input=e.target;
  if(!input.matches(".plan-options input[type=radio]")||!Object.hasOwn(rates,input.value))return;
  selectedPlan=input.value;
  for(const radio of document.querySelectorAll(".plan-options input"))radio.checked=radio.value===selectedPlan;
  agreement();
});
async function loadAccount(){
  const a=await api(preview?"/samples/account.json":"/api/account");
  if(preview){
    a.configured=false;a.active=false;a.signed_in=false;
  }
  account=a;finderMode();
  document.querySelectorAll(".currency").forEach(el=>el.textContent=a.currency==="USD"?"USD":"CAD");
  $("account").querySelector("span").textContent=a.signed_in?"Account":a.configured?"Sign in":"Preview";
  $("join").textContent=a.signed_in?"Open account":!a.configured?"View membership":canSell(a)?"Get started":"Sign in";
  $("plan-options").hidden=!!a.active||a.configured&&!canSell(a);
  $("member-summary").hidden=!a.active;
  $("member-summary").textContent=a.active&&Object.hasOwn(rates,a.plan)&&canDisplay(a)
    ?(a.plan==="yearly"?"Yearly":"Monthly")+" · "+rateText(a.plan,a):"Membership active";
  const state=a.active?(a.status==="canceling"?"Cancellation scheduled":"Membership active")
    :!a.configured?"Preview only · Billing is off":!canSell(a)?"New subscriptions paused":"Renews automatically · Cancel in Account";
  $("billing-state").textContent=(a.test_mode?"Test mode · No live billing · ":"")+state;
  if((!a.active||!a.ticker_access)&&marketTicker){
    request++;marketTicker=null;research=null;
    $("work").hidden=true;$("loading").hidden=false;
    await demo();
  }
  SwingWorkspace.onAccount();
  return a;
}
function canDisplay(a){
  return ["CAD","USD"].includes(a.currency)&&a.plans?.monthly===rates.monthly&&a.plans?.yearly===rates.yearly;
}
function accountView(){
  const a=account;
  if(!a){
    openModal("Account unavailable",'<p>We could not verify access. The interactive sample is still available.</p><button data-act="retry-account">Try again</button>');return;
  }
  const test=a.test_mode?'<p class="good">Test mode · Use test details only. No live billing.</p>':"";
  const legal='<p>Review the <a href="/terms" target="_blank" rel="noopener">terms</a> and <a href="/privacy" target="_blank" rel="noopener">privacy notice</a>.</p>';
  if(!a.configured){
    openModal("Membership preview",`<p>Compare the proposed prices. Sign-in and payments are off.</p>${planChoices()}
       <p>Explore six plays and test opening prices on a fictional stock. The ticker finder opens a separate TradingView chart. In-app stock analysis is unavailable in this preview.</p>
       <button data-act="explore" class="accent">Explore the sample</button>`);
    return;
  }
  const paused='<p>New subscriptions are paused. Existing members can still manage billing.</p>';
  if(!a.signed_in){
    if(a.login_method==="google"){
      openModal("Access Swing Score Pro",test+(canSell(a)?planChoices():paused)+
        '<p>Use Gmail or a Google Workspace account. Signing in is free.</p><button type="button" class="accent" data-act="google">Continue with Google</button>'+legal);
      return;
    }
    openModal("Access Swing Score Pro",test+(canSell(a)?planChoices():paused)+`<p>Sign in with a one-time code. Verifying your email is free.</p>
       <form id="email-form"><label>Email address<input type="email" name="email" autocomplete="email" maxlength="254" required></label>
       <button class="accent" type="submit">Email my code</button></form>${legal}`);
    return;
  }
  const buy=["none","canceled","incomplete_expired"].includes(a.status);
  const portal=a.can_manage?'<button data-act="portal">Manage billing &amp; cancellation</button>':"";
  const status=a.active?(a.status==="canceling"?"Cancellation scheduled":"Membership active"):a.status==="past_due"?"Payment past due":"Membership inactive";
  let content;
  if(a.active){
    const current=Object.hasOwn(rates,a.plan)&&canDisplay(a)?`<p>${rateText(a.plan,a)}</p>`:"";
    const until=a.paid_until>0?`<p>${a.status==="canceling"?"Access ends":"Current period ends"} ${new Date(a.paid_until*1000).toLocaleString()} local time.</p>`:"";
    content=current+until+(a.ticker_access?'<button data-act="lookup" class="accent">Find ticker</button>':'<p>Ticker analysis is temporarily unavailable. Please contact support.</p>');
  }else if(buy){
    content=canSell(a)?`<form id="checkout-form">${planChoices()}${legal}
      <label class="confirm"><input type="checkbox" id="accept" required><span id="agreement" aria-live="polite"></span></label>
      <button type="submit" class="accent">Continue to Stripe</button></form>`:paused;
  }else{
    content='<p>Check your billing status before continuing. New payments may take a moment to appear.</p><button data-act="retry-account">Refresh access</button>';
  }
  openModal("Your account",test+`<p>${escapeHTML(a.email)}<br><b>${status}</b></p>${content}${portal}<button class="text" data-act="logout">Sign out</button>`);
  agreement();
}
async function redirect(target,plan){
  const query=target==="checkout"?"?plan="+encodeURIComponent(plan):"";
  const {url}=await api("/api/"+target+query,{});
  const dest=new URL(url);
  const host=target==="portal"?"billing.stripe.com":"checkout.stripe.com";
  if(dest.origin!=="https://"+host||dest.username||dest.password)throw Error("Unable to open Stripe securely.");
  location.assign(dest.href);
}
async function processAction(fn,button){
  if(pending)return;
  pending=true;
  if(button)button.disabled=true;
  $("modal-error").hidden=true;
  try{await fn()}
  catch(err){if(modal.open)modalError(err.message);else showMessage(err.message)}
  finally{pending=false;if(button)button.disabled=false}
}
modal.onsubmit=e=>{
  e.preventDefault();
  const form=e.target;
  processAction(async()=>{
    const values=new FormData(form);
    if(form.id==="email-form"){
      const email=values.get("email").trim();
      await api("/api/auth/request",{email});
      currentEmail=email;
      openModal("Enter your code",`<p>Check ${escapeHTML(email)}. Enter the six-digit code in this browser within 10 minutes.</p>
        <form id="code-form"><label>Verification code<input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]{6}" required></label>
        <button type="submit" class="accent">Verify code</button></form><button class="text" data-act="account">Use another email</button>`);
    }else if(form.id==="code-form"){
      await api("/api/auth/verify",{email:currentEmail,code:values.get("code")});
      currentEmail="";await loadAccount();accountView();
    }else if(form.id==="checkout-form"){
      const plan=values.get("plan");
      if(!canSell(account)||!Object.hasOwn(rates,plan)||plan!==selectedPlan||!$("accept").checked)
        throw Error("Review the price and confirm your chosen billing period.");
      const options=form.querySelector("fieldset");
      options.disabled=true;
      try{await redirect("checkout",plan)}finally{options.disabled=false}
    }
  },e.submitter);
};
document.addEventListener("click",e=>{
  const b=e.target.closest("button");
  if(!b)return;
  const {act,play,period:days}=b.dataset;
  if(b.dataset.ticker){$("ticker").value=b.dataset.ticker;finderError();$("ticker").focus();return}
  if(act==="lookup"){finder(b.id!=="lookup"||$("finder").hidden);return}
  if(days){pickPeriod(+days);return}
  if(play){
    if(selected.has(play))selected.delete(play);else selected.add(play);
    refreshPlays();return;
  }
  if(!act)return;
  if(act==="close"){modal.close();return}
  if(act==="all"){
    selected=selected.size===research.plays.length?new Set():new Set(research.plays.map(r=>r.id));
    refreshPlays();return;
  }
  if(act==="reset-open"){chooseOpen(research.opening_close||research.price);return}
  if(act==="explore"){SwingWorkspace.open("desk");modal.close();$("desk").scrollIntoView();return}
  if(act==="sample"){demo();return}
  processAction(async()=>{
    if(act==="account"||act==="retry-account"){
      if(!account||act==="retry-account"||account.configured){
        try{await loadAccount()}catch{account=null}
      }
      accountView();
    }else if(act==="google"){
      const response=await api("/api/auth/google",{});
      const target=new URL(response.url);
      if(target.origin!=="https://accounts.google.com"||target.username||target.password)throw Error("Google sign-in is unavailable.");
      location.assign(target.href);
    }else if(act==="portal"){
      await redirect("portal");
    }else if(act==="logout"){
      await api("/api/auth/logout",{});
      location.replace("/");
    }
  },b);
});
async function init(){
  const billing=new URLSearchParams(location.search).get("billing");
  const login=new URLSearchParams(location.search).get("login");
  if((billing||login)&&!preview)history.replaceState(null,"","/");
  await Promise.all([demo(),loadAccount().catch(()=>{account=null})]);
  if(account?.active&&account?.ticker_access){$("finder").hidden=false;$("lookup").setAttribute("aria-expanded","true")}
  if(login&&account?.configured){
    if(login==="success"&&account.signed_in)accountView();
    else showMessage(({cancel:"Sign-in cancelled.",unsupported:"Choose a Gmail or verified Google Workspace account.",conflict:"This email and account could not be matched. Contact support."})[login]||"Google sign-in did not complete. Try again.");
  }
  if(!billing||!account?.configured)return;
  if(billing==="cancel")showMessage("Checkout closed. Open Account to check membership.");
  if(billing==="portal")accountView();
  if(billing==="success"){
    if(!account.signed_in){showMessage("Sign in to verify your membership.");return}
    showMessage("Waiting for payment confirmation…");
    for(let i=0;i<5&&!account.active;i++){
      await new Promise(resolve=>setTimeout(resolve,5000));
      try{await loadAccount()}catch{break}
    }
    showMessage(!account?.active?"Access is still pending. Refresh your account in a moment."
      :account.ticker_access?"Membership active. Find a ticker to start your research.":"Membership active. Ticker analysis is currently unavailable.");
  }
}
init();

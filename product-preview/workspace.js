/* Shared navigation. One active workspace and one underlying market snapshot. */
(() => {
"use strict";
const get=id=>document.getElementById(id);
const views={
  desk:["main-desk","context","opening","methods"],
  planner:["planner"],pressure:["pressure-lab"],paper:["paper-lab"],
  opening:["opening","opening-review","methods"],library:["member-library"],scan:["scanner"]
};
const tabs=[...get("tool-switch").querySelectorAll("button")];
let current="desk",ready=false,serial=0,scanUser="",scanning=false;
const dataset=()=>account?.active&&account?.ticker_access===true;
function lookup(symbol){
  if(symbol==="DEMO"){open("desk");demo();return}
  if(!/^[A-Z][A-Z0-9]{0,6}([.-][A-Z])?$/.test(symbol))return;
  if(!account?.configured){window.open("https://www.tradingview.com/chart/?symbol="+encodeURIComponent(symbol),"_blank","noopener,noreferrer");return}
  if(!dataset()){accountView();return}
  if(get("run").disabled){showMessage("A ticker request is already in progress.");return}
  open("desk");get("finder").hidden=false;get("lookup").setAttribute("aria-expanded","true");
  get("ticker").value=symbol;get("ticker-form").requestSubmit();get("finder").scrollIntoView({block:"nearest"});
}
function selection(){
  if(!ready||!research)return;
  window.SwingLibrary.mount(get("member-library"),{research,account,selected,lookup});
}
function setScan(){
  const key=dataset()?account.email:"practice";
  if(scanUser===key)return;
  scanUser=key;serial++;scanning=false;
  const root=get("scanner");
  root.className="panel";
  root.innerHTML='<div class="line spread"><h2>Setup scanner</h2><span class="cap" id="scan-kind"></span></div><p id="scan-note"></p><form id="scan-form"><label for="scan-symbols">Tickers</label><input id="scan-symbols" maxlength="90" autocomplete="off" placeholder="SOXL, NVDA, ORCL"><button type="submit" class="accent">Scan</button><button type="button" id="scan-list">Use watchlist</button></form><p role="status" id="scan-state"></p><div id="scan-results"></div><p id="scan-footer"></p>';
  get("scan-kind").textContent=dataset()?"MEMBER":"SIMULATED";
  get("scan-note").textContent=dataset()?"Compare up to six US symbols in sequence. Ranked by the number of setups meeting your Desk reward/risk filter, then by timeframe alignment.":"Practice comparing the six setups on DEMO. A subscription with a connected feed can compare up to six stocks or ETFs at once.";
  get("scan-form").hidden=!dataset();
  get("scan-footer").textContent=dataset()?"Each row is a separate snapshot and may be delayed. Select a ticker for a fresh Desk review. Scans run on demand only.":"The model scores describe historical conditions. They are not probabilities of profit.";
  get("scan-form").onsubmit=scan;
  get("scan-list").onclick=async()=>{
    const token=serial;
    try{
      const a=await api("/api/library");
      if(token!==serial)return;
      if(!a.watch?.length){get("scan-state").textContent="Add tickers in Watchlist first.";return}
      get("scan-symbols").value=a.watch.slice(0,6).join(", ");
      get("scan-state").textContent="Loaded "+Math.min(6,a.watch.length)+" tickers. Edit or tap Scan.";
    }catch(e){if(token===serial)get("scan-state").textContent=e.message}
  };
}
function results(items,practice=false){
  const list=get("scan-results");list.replaceChildren();
  for(const row of items){
    const line=document.createElement("div");line.className="sr";
    const button=document.createElement("button");
    button.type="button";button.textContent=row.name;
    button.onclick=()=>{if(practice){open("desk");selected=new Set([row.name]);refreshPlays()}else lookup(row.name)};
    line.appendChild(button);
    for(const value of row.values){
      const s=document.createElement("span");s.textContent=value;line.appendChild(s);
    }
    list.appendChild(line);
  }
}
function practice(){
  if(dataset()||!research?.synthetic)return;
  const ranked=[...research.plays].sort((a,b)=>b.rr-a.rr);
  get("scan-state").textContent=ranked.filter(p=>p.rr>=rr).length+" of "+ranked.length+" setups meet "+rr+"R. Select one to inspect it on the chart.";
  results(ranked.map(p=>({name:p.id,values:[p.side+" · "+p.name,usd(p.entry)+" entry",p.rr.toFixed(2)+"R",p.rr>=rr?"Meets filter":"Below filter"]})),true);
}
async function scan(e){
  e.preventDefault();
  if(!dataset()||scanning)return;
  const names=[...new Set(get("scan-symbols").value.toUpperCase().split(/[\s,]+/).filter(Boolean))];
  const state=get("scan-state"),form=get("scan-form");
  if(!names.length||names.length>6||names.some(v=>!/^([A-Z][A-Z0-9]{0,6})([.-][A-Z])?$/.test(v)||v==="DEMO")){
    state.textContent="Type one to six different US tickers, separated by commas.";return;
  }
  const token=++serial,limit=rr,items=[],errors=[];
  scanning=true;for(const el of form.elements)el.disabled=true;
  results([]);
  try{
    for(const name of names){
      if(document.hidden||current!=="scan")break;
      state.textContent="Checking "+name+"…";
      try{
        const data=await api("/api/market?"+new URLSearchParams({symbol:name,rr:limit}),{});
        if(token!==serial)return;
        if(data.synthetic||data.symbol!==name)throw Error("Symbol unavailable.");
        const pass=data.plays.filter(p=>p.rr>=limit).length,score=data.scores.alignment;
        items.push({name,pass,score,values:[data.scores.bias+" · "+score+"% alignment",usd(data.price),pass+" of 6 at "+limit+"R",data.market_status+" · "+dateText(data.quote_time)+" "+timeText(data.quote_time)+" ET · "+(data.provider==="twelvedata"?"Twelve Data":"Finazon")]});
        results(items.sort((a,b)=>b.pass-a.pass||b.score-a.score));
      }catch(err){
        if(token!==serial)return;
        errors.push(name+" · "+err.message);
        if(/limit|too many|subscription|sign in/i.test(err.message))break;
      }
    }
    state.textContent=items.length+" of "+names.length+" reviewed. "+errors.join(" ");
  }finally{
    if(token===serial){scanning=false;for(const el of form.elements)el.disabled=false}
  }
}
function open(name,user=true){
  if(!Object.hasOwn(views,name))name="desk";
  const changed=current!==name;
  current=name;
  for(const id of new Set(Object.values(views).flat()))get(id).hidden=!views[name].includes(id);
  for(const b of tabs)b.setAttribute("aria-pressed",String(b.dataset.tool===name));
  get("focus-line").hidden=name==="desk";
  if(user){
    const hash="#"+name;
    if(location.hash!==hash)history.replaceState(null,"",location.pathname+location.search+hash);
    get("tool-switch").scrollIntoView({block:"nearest",behavior:"instant"});
  }
  if(ready){
    if(name==="desk")plot();
    if(name==="scan")practice();
    if(name==="library")selection();
    if(name==="planner"&&user)window.SwingPlanner.mount(get("planner"),research,rr);
    if(name!=="desk"&&(changed||user))for(const id of views[name]){
      const box=get(id).querySelector(":scope > details:first-child");
      if(box&&id!=="opening")box.open=true;
    }
  }
}
function onData(){
  const initial=!ready;ready=true;
  get("focus-symbol").textContent=research.symbol;
  get("focus-price").textContent=usd(research.price);
  get("focus-asof").textContent=research.synthetic?"Simulated session":research.market_status+" · "+dateText(research.asof)+" "+timeText(research.asof)+" ET · "+(research.provider==="twelvedata"?"Twelve Data":"Finazon");
  selection();setScan();practice();
  window.SwingPlanner.mount(get("planner"),research,rr);
  window.SwingPressure.mount(get("pressure-lab"),research);
  window.SwingPaper.mount(get("paper-lab"),research);
  window.SwingReview.mount(get("opening-review"),research,account);
  open(initial?location.hash.slice(1):current,false);
}
function onAccount(){
  if(!ready)return;
  setScan();practice();selection();window.SwingReview.mount(get("opening-review"),research,account);
}
tabs.forEach(b=>b.onclick=()=>open(b.dataset.tool));
get("back-to-desk").onclick=()=>open("desk");
document.querySelectorAll('a[href="#desk"],a[href="#opening"]').forEach(a=>a.addEventListener("click",e=>{
  e.preventDefault();open(a.hash.slice(1));get("tool-switch").scrollIntoView({block:"start"});
}));
window.addEventListener("hashchange",()=>{const id=location.hash.slice(1);if(Object.hasOwn(views,id))open(id,false)});
window.SwingWorkspace={open,selection,onData,onAccount,busy:()=>scanning};
})();

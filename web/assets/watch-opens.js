/* No watchlist or model settings are sent before an explicit device subscription. */
const WatchOpens=(()=>{
  const base="/api/opening/cloud", link="swing-open-watch-v1";
  const $=id=>document.getElementById(id),root=()=>$("page-cloud");
  const active=()=>root()?.classList.contains("active");
  const readLink=()=>{try{return JSON.parse(localStorage.getItem(link))}catch{return null}};
  const watch=()=>state.hosted.watch;
  const inputs=()=>({rr:+state.hosted.plan.rr,side:0,unwind:10,span:10,dte:21,iv:35});
  const snapshot=()=>JSON.stringify([watch(),+state.hosted.plan.rr]);
  const time=t=>t?new Date(t).toLocaleString("en-US",{timeZone:"America/New_York",month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})+" ET":"Waiting";
  const btn=(key,label,cls="")=>`<button type="button" class="${cls}" data-cloud="${esc(key)}">${esc(label)}</button>`;
  let data,day="",requestId=0,pushing=false,failure="";
  const statusText=()=>failure||(!readLink()?"Schedule & results":readLink()?.snapshot===snapshot()?"Synced":"Sync pending");
  function signal(){
    if($("cloudHint"))$("cloudHint").textContent=statusText();
    if($("cloudNotice"))$("cloudNotice").textContent=failure;
  }
  function remember(config,stamp){
    if(config.enabled)localStorage.setItem(link,JSON.stringify({revision:config.revision,snapshot:stamp}));
    else localStorage.removeItem(link);
  }
  async function call(path,body=null,extra={}){
    const headers={"X-Swing-Opens":"1",...extra};
    if(body)headers["Content-Type"]="application/json";
    const res=await fetch(base+path,{method:body?"POST":"GET",headers,body:body?JSON.stringify(body):undefined,
      credentials:"same-origin",cache:"no-store",redirect:"error",keepalive:path==="/subscribe"});
    const json=await res.json();
    if(!res.ok)throw new Error(typeof json.detail==="string"?json.detail:"Check the watchlist and retry.");
    return json;
  }
  async function submit(config){
    const stamp=snapshot();
    const res=await call("/subscribe",config);
    remember(res.config,stamp);
    failure="";
    return res.config;
  }
  async function changed(){
    const device=readLink();
    if(!device||device.snapshot===snapshot()||pushing)return;
    if(!navigator.onLine){failure="Offline · sync pending";signal();return}
    pushing=true;
    try{
      await submit({watch:watch(),inputs:inputs(),enabled:true,revision:device.revision});
    }catch{failure="Sync pending · open Watchlist opens"}
    finally{pushing=false;signal()}
    if(!failure&&readLink()?.snapshot!==snapshot())changed();
  }
  function schedule(){
    return `<details class="op-fold"><summary>How the schedule works</summary>
      <p>8:30 ET · Start saving both available maps for each US stock or ETF. A completed map stays fixed. Failed feeds retry until 9:30.</p>
      <p>9:30 ET · Check the reported open. 9:45 · Test rejection and reclaim. 10:00 · Test whipsaw, pin and both holds. Delayed bars can move results later. Market holidays are skipped.</p>
      <p>Desk reward/risk · 10% exits · ±10% minimum range · long calls and puts · 21 days and 35% IV for inference. Exploratory slider edits stay local.</p>
      <p>Free storage keeps up to 45 days of results and about 30 hours of full maps. A cache reset can erase both. Opening this page copies final scores to Saved opens on this phone. Pausing stops new forecasts and result checks. Resuming can complete checks for the previous day.</p>
    </details>`;
  }
  function prompt(configured){
    return `<div class="panel"><b>${configured?"Unlock your private journal":"Cloud setup required"}</b>
      ${configured?`<form id="opUnlock"><p>On Render, open <b>swing-trading-pro → Environment</b>. Reveal and copy <b>OPENING_OWNER_KEY</b>, then paste it here. Keep this key private.</p><p>After unlocking, tap <b>Enable watchlist opens</b> to sync this device’s watchlist.</p>
        <label>Journal key<input type="password" name="owner" autocomplete="current-password" minlength="32" required></label>
        <button class="primary full stack" type="submit">Unlock</button></form>`:
        `<p>The server needs journal storage and an owner key. Your current phone journal still works. No watchlist has been sent from this screen.</p>
        ${btn("refresh","Check setup")}`}
      </div>${schedule()}`;
  }
  function results(r){
    const first=r.rows[0]?.actual;
    const detail=r.rows.map(x=>Opening.card(x,true,r.available)).join("");
    return `<details class="op-fold cloud-row"><summary><b>${esc(r.symbol)}</b>
      <span>${first?.op?"$"+Number(first.op).toFixed(2)+" · ":""}${esc(r.status)}</span></summary>
      <p>${r.frozen?"Frozen "+esc(time(r.frozen)):""}${r.checked?" · Checked "+esc(time(r.checked)):""}</p>
      ${r.note?`<p>${esc(r.note)}</p>`:""}${detail}</details>`;
  }
  function display(){
    const c=data.config,local=readLink(),following=c.enabled&&local?.revision===c.revision;
    const synchronized=following&&local.snapshot===snapshot();
    const n=data.results.filter(r=>r.frozen).length;
    const completed=data.results.filter(r=>r.status==="graded").length;
    const choices=data.dates.map(d=>`<option ${data.day===d?"selected":""}>${esc(d)}</option>`).join("");
    const changedList=JSON.stringify(c.watch)!==JSON.stringify(watch())||c.inputs.rr!==inputs().rr;
    const activeLabel=c.enabled?"Enabled":c.revision?"Paused":"Ready to connect";
    const lag=data.last_tick?(Date.parse(data.server_time)-Date.parse(data.last_tick))/1000:Infinity;
    return `<div class="panel">
      <div class="between"><b class="${c.enabled?"up":"warn"}">${activeLabel}</b><small>${c.watch.length} on Render</small></div>
      <p>${c.enabled?"Next open · "+esc(data.target)+" at 9:30 ET":"Enable to copy this phone’s watchlist and Desk reward/risk to Render. New edits will sync automatically."}</p>
      ${c.enabled?`<p>${esc(c.watch.join(" · ")||"Watchlist empty")} · ${c.inputs.rr}R</p>`:""}
      ${data.skipped.length?`<p class="warn">No US stock bell · ${esc(data.skipped.join(", "))}</p>`:""}
      ${data.worker_error||lag>240?'<p class="warn">Worker heartbeat delayed. Check the hosting setup.</p>':`<small>Worker checked in · ${esc(time(data.last_tick))}</small>`}
      ${!synchronized?`<p>On this phone · ${esc(watch().join(", ")||"Empty")} · ${inputs().rr}R</p>
      ${btn("enable",c.enabled?(changedList?"Replace cloud list with this phone":"Sync from this phone"):"Enable watchlist opens","primary full stack")}`:'<p class="up">Automatic watchlist sync is on</p>'}
      ${c.enabled?btn("pause","Pause monitoring"):""} ${btn("logout","Lock device")}
    </div>
    <p>Free schedule · Runs can be late or missed. A storage reset can erase cloud data. Open this page to copy completed scores to this device.</p>
    <small id="cloudCopy"></small>
    ${schedule()}
    ${data.dates.length?`<div class="between"><h3>Opening results</h3><label>Session<select id="cloudDate">${choices}</select></label></div>
      <p>${n} frozen · ${completed} graded · ${data.results.filter(r=>r.status==="missed").length} missed</p>
      ${data.results.map(results).join("")}`:
      `<p>${c.enabled?"Waiting for the first eligible opening. Check again from "+esc(time(data.start))+".":"Saved sessions will appear here."}</p>`}`;
  }
  async function load(quiet=false){
    if(!active())return;
    const seq=++requestId;
    const out=$("cloudBody");
    if(!quiet)out.innerHTML='<p role="status">Checking Render…</p>';
    try{
      const st=await call("/status");
      if(seq!==requestId||!active())return;
      if(!st.paired){
        data=null;
        out.innerHTML=prompt(st.configured);
        if($("opUnlock"))$("opUnlock").onsubmit=async e=>{
          e.preventDefault();
          const field=e.target.elements.owner,key=field.value.trim();
          field.value="";
          try{await call("/pair",{},{"X-Swing-Owner":key});failure="";signal();await load()}
          catch(err){$("cloudNotice").textContent=err.message}
        };
        return;
      }
      const report=await call("/report"+(day?"?day="+encodeURIComponent(day):""));
      if(seq!==requestId||!active())return;
      data=report;
      const opened=new Set([...out.querySelectorAll(".cloud-row[open] summary b")].map(x=>x.textContent));
      out.innerHTML=display();
      out.querySelectorAll(".cloud-row").forEach(row=>row.open=opened.has(row.querySelector("b").textContent));
      if($("cloudDate"))$("cloudDate").onchange=e=>{day=e.target.value;load()};
      signal();
      try{
        if(report.dates.length){
          const archive=await call("/archive");
          await Opening.archive(archive.results);
          if($("cloudCopy"))$("cloudCopy").textContent=archive.results.length+" completed maps saved on this device.";
        }
      }catch{if($("cloudCopy"))$("cloudCopy").textContent="Could not copy scores to device. Check local storage."}
    }catch{if(seq===requestId)out.textContent="Could not reach the cloud journal. Check your connection and refresh."}
  }
  function render(){
    day="";
    root().innerHTML=`<div class="between"><h2>Watchlist opens</h2>${btn("refresh","Refresh")}</div>
      <p id="cloudNotice" role="status" class="warn"></p><div id="cloudBody"></div>
      <button type="button" class="full stack" data-bell="saved">On-device journal</button>`;
    load();
  }
  document.addEventListener("click",async e=>{
    const b=e.target.closest("[data-cloud]");
    if(!b)return;
    const key=b.dataset.cloud;
    if(key==="show"){showPage("cloud");return}
    if(key==="refresh"){load();return}
    if(!data||pushing)return;
    const c=data.config;
    b.disabled=true;
    try{
      if(key==="logout"){
        await call("/logout",{});
        localStorage.removeItem(link);
        failure="";
      }else if(key==="enable"||key==="pause"){
        const on=key==="enable";
        await submit({enabled:on,revision:c.revision,watch:on?watch():c.watch,inputs:on?inputs():c.inputs});
      }else if(key==="map"){
        const saved=await call("/map/"+data.day+"/"+encodeURIComponent(b.dataset.symbol));
        const plan=saved.plans.find(p=>p.id===b.dataset.id);
        if(!plan)throw new Error("Map unavailable.");
        if(active())Opening.fromCloud(plan,+b.dataset.open);
        return;
      }
      await load();
    }catch(err){failure=err.message;signal()}
    finally{b.disabled=false}
  });
  window.addEventListener("online",changed);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)changed()});
  setInterval(()=>{if(!document.hidden&&active()&&data&&!root().querySelector("select:focus"))load(true)},60000);
  async function reconnect(){
    if(!readLink()||!navigator.onLine)return;
    try{
      const res=await call("/report");
      if(res.config.revision===0&&readLink()&&!pushing){
        // Restore a cleared free cache only from a previously opted-in phone.
        await submit({watch:watch(),inputs:inputs(),enabled:true,revision:0});
      }else if(res.config.revision!==readLink()?.revision){
        failure="Review sync";signal();
      }else await changed();
    }catch{failure="Review sync";signal()}
  }
  return {render,changed,statusText,reconnect};
})();

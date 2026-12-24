/* Opening Lab. Requests contain only public symbols and model settings. */
const Opening=(()=>{
  const $=id=>document.getElementById(id);
  const root=()=>$("page-opening");
  const active=()=>root()?.classList.contains("active");
  const USD=v=>v==null?"—":"$"+Number(v).toFixed(2);
  const fmt=(v,n=2)=>v==null?"—":Number(v).toLocaleString("en-US",{maximumFractionDigits:n});
  const timeET=v=>new Date(v).toLocaleString("en-US",{month:"short",day:"numeric",hour:"numeric",minute:"2-digit",timeZone:"America/New_York"})+" ET";
  const inferred="Inferred model";
  const labels=["Whipsaw","Pin","Upper rejection","Lower reclaim","Upside hold","Downside hold"];
  const colors=["#d2aeff","#ffc875","#ff889b","#5ce0c5","#77c6ff","#ff9d76"];
  const sides=["Long calls + long puts","Short calls + long puts","Long calls + short puts","Short calls + short puts"];
  const action=(value,text,cls="")=>`<button type="button" class="${cls}" data-opening="${esc(value)}">${esc(text)}</button>`;
  const tabs=(items,selected,kind)=>`<div class="op-tabs">${items.map(([key,title])=>`<button type="button" data-opening="${kind}-${esc(key)}" aria-pressed="${selected===key}">${esc(title)}</button>`).join("")}</div>`;
  const options=arr=>arr.map((s,i)=>`<option value="${i}">${esc(s)}</option>`).join("");
  const fold=(title,body,open=false)=>`<details class="op-fold" ${open?"open":""}><summary>${esc(title)}</summary>${body}</details>`;
  const stamp=()=>new Date().toISOString();
  let next, symbol, page, token=0, data, selected, cents, filtered, db, reviewing=false;
  let clock=0, bell=0, settings={side:0,span:10,unwind:10,dte:21,iv:35};
  function database(){
    if(!db)db=new Promise((resolve,reject)=>{
      const req=indexedDB.open("swing-opening-v1",1);
      req.onupgradeneeded=()=>["index","maps"].forEach(k=>req.result.createObjectStore(k));
      req.onsuccess=()=>resolve(req.result);
      req.onerror=()=>reject(req.error);
    });
    return db;
  }
  async function read(store,key){
    const obj=(await database()).transaction(store).objectStore(store);
    return new Promise((resolve,reject)=>{
      const q=key?obj.get(key):obj.getAll();
      q.onsuccess=()=>resolve(q.result);
      q.onerror=()=>reject(q.error);
    });
  }
  async function write(fn){
    const tx=(await database()).transaction(["index","maps"],"readwrite");
    return new Promise((resolve,reject)=>{
      tx.oncomplete=resolve;
      tx.onabort=()=>reject(tx.error);
      fn(tx.objectStore("index"),tx.objectStore("maps"));
    });
  }
  async function freeze(plans,serverTime,cutoff){
    const usable=plans.filter(p=>p.eligible);
    if(!usable.length)return "Preview only. Analyze again after the regular close and before the next bell.";
    await write((index,maps)=>usable.forEach(p=>{
      const request=index.get(p.id);
      request.onsuccess=()=>{
        if(request.result||performance.now()+serverTime>=cutoff)return;
        const {id,symbol,day,name,details,rr,unwind,span,version}=p;
        maps.add(p,id);
        index.add({id,symbol,day,name,details,rr,unwind,span,version,
          created:new Date(serverTime+performance.now()).toISOString()},id);
      };
    }));
    if(performance.now()+serverTime>=cutoff)return "The opening bell has passed. Check Saved opens.";
    return "Saved on this device · "+usable.map(p=>p.name).join(" + ");
  }
  function rowAt(p,x){
    const g=p.grid;
    if(x<g[0][0]||x>g.at(-1)[0])return null;
    let a=0,b=g.length;
    while(b-a>1){const i=(a+b)>>1;if(g[i][0]<=x)a=i;else b=i}
    return g[a];
  }
  // Mirrors opening_lab.history.outcomes. Missing or ambiguous outcomes stay ungraded.
  function grade(p,session){
    if(session.split)return {reason:"Split in price history. Excluded.",done:true};
    if(session.conflict)return {reason:"Opening trades disagree. Check again later."};
    const bars=session.bars, op=session.open;
    if(!op||!bars.length)return {reason:"Waiting for the official daily open and first completed bar."};
    const row=rowAt(p,Math.floor(op*100+.5000001));
    if(!row)return {op,reason:"Opening price outside the frozen range.",done:true};
    const [,scores,pin,high,low]=row,[swing,band,back]=p.distances;
    const hit=Array(6).fill(null);
    if(bars.length>=3){
      hit[2]=bars.slice(0,3).some(b=>b[1]>=high)&&bars[2][3]<=+(high-back).toFixed(4);
      hit[3]=bars.slice(0,3).some(b=>b[2]<=low)&&bars[2][3]>=+(low+back).toFixed(4);
    }
    if(bars.length>=6){
      const top=+(op+swing).toFixed(5),bottom=+(op-swing).toFixed(5);
      const up=bars.map(b=>b[1]>=top),dn=bars.map(b=>b[2]<=bottom),last=bars.slice(4,6);
      hit[0]=up.some((v,i)=>v&&dn.some((w,j)=>w&&i!==j))?true:up.some(Boolean)&&dn.some(Boolean)?null:false;
      hit[1]=last.every(b=>Math.abs(b[3]-pin)<=band+1e-8);
      hit[4]=last.every(b=>b[3]>=top);
      hit[5]=last.every(b=>b[3]<=bottom);
    }
    return {op,scores,hit,pin,high,low,bars:bars.length,done:bars.length===6};
  }
  function savedCard(r,cloud=false,available=true){
    const a=r.actual||{}, d=r.details;
    return `<article class="panel"><div class="between"><b>${esc(r.symbol)} · ${esc(r.day)}</b><span class="op-tag">${esc(r.name)}</span></div>
    <p>${esc(timeET(r.created))} · ${r.rr}R · ${r.unwind}% exits · ±${r.span}%<br>${esc(d.side)}${d.hv_pct?" · "+d.hv_pct+"% volatility estimate":""}${d.iv?" · "+d.dte+" days · "+d.iv+"% IV":""}</p>
    ${a.op?`<b>Opened ${USD(a.op)}</b>`:""}
    ${a.hit?`<p>${a.bars*5} min covered · Pin ${USD(a.pin)} · High ${USD(a.high)} · Low ${USD(a.low)}</p>
      ${labels.map((name,i)=>`<div class="op-verdict"><span>${name}</span><b>${a.scores[i]}/100</b>
        <span>${a.hit[i]==null?(a.done?"Unclear":"Pending"):a.hit[i]?"Yes":"No"}</span></div>`).join("")}`:
      `<p>${esc(a.reason||"Waiting for the regular open.")}</p>`}
    ${r.cloudArchive?"<small>Render · archived scores</small>":cloud?(available?`<button type="button" class="full" data-cloud="map" data-symbol="${esc(r.symbol)}" data-id="${esc(r.id)}" data-open="${a.op||0}">Explore frozen map</button>`:"<small>Full map archived · scores retained</small>"):action("restore-"+r.id,"Explore saved map","full")}</article>`;
  }
  function journal(rows){
    const taken=new Set(), history={};
    for(const r of rows){
      const key=r.symbol+r.day+r.name;
      if(taken.has(key))continue;
      taken.add(key);
      if(!r.actual?.done||!r.actual.hit)continue;
      const bucket=history[r.name]??=labels.map(()=>[0,0,0]);
      r.actual.hit.forEach((v,i)=>{
        if(v===null)return;
        bucket[i][0]+=+v;bucket[i][1]++;bucket[i][2]+=r.actual.scores[i];
      });
    }
    const tally=Object.entries(history).map(([name,stats])=>Charts.values(["Event","Occurred","Graded","Avg score"],
      stats.map(([hits,n,total],i)=>[labels[i],hits,n,n?fmt(total/n,1):"—"]),name+" · results")).join("");
    return `<p>Saved before 9:30 ET. Includes synced Render outcomes. Outcomes show which events occurred. Totals use the latest map per stock, session and model. Checks resume when you reopen the app while recent bars are available.</p>
      <div class="between">${action("check","Check now")}<small id="opCheck" role="status"></small></div>${tally}
      ${rows.length?rows.map(r=>savedCard(r)).join(""):'<div class="panel">No maps saved yet. Analyze a US stock after the regular close and before its next opening bell.</div>'}`;
  }
  async function refreshJournal(check=false){
    if(reviewing){
      if(active()&&page==="saved"&&!$("opCheck"))$("opOut").textContent="Loading saved opens…";
      return;
    }
    reviewing=true;
    const show=()=>active()&&page==="saved"&&$("opOut");
    try{
      let rows=(await read("index")).sort((a,b)=>b.created.localeCompare(a.created));
      if(show())$("opOut").innerHTML=journal(rows);
      if(!navigator.onLine){
        if(show())$("opCheck").textContent="Offline · stored results";
        return;
      }
      if(!check)return;
      let failures=0;
      const pending=rows.filter(r=>!r.actual?.done&&Date.now()>=Date.parse(r.day+"T13:30:00Z")&&Date.now()-Date.parse(r.day)<95*86400000);
      for(const ticker of new Set(pending.map(r=>r.symbol))){
        if(show())$("opCheck").textContent="Checking "+ticker+"…";
        try{
          const result=await api("/api/opening/sessions?symbol="+encodeURIComponent(ticker));
          for(const r of pending.filter(x=>x.symbol===ticker)){
            const session=result.sessions[r.day];
            if(!session)continue;
            const actual=grade(await read("maps",r.id),session);
            if((actual.bars||0)<(r.actual?.bars||0)&&!actual.done)continue;
            r.actual=actual;
            await write(index=>index.put(r,r.id));
          }
        }catch{failures++}
      }
      if(show()){
        $("opOut").innerHTML=journal(rows);
        $("opCheck").textContent=failures?"Some feeds unavailable. Retry later.":"Checked "+timeET(stamp());
      }
    }catch{if(show())$("opOut").textContent="Device storage is unavailable. Enable site storage to access saved opens."}
    finally{reviewing=false}
  }
  function displayTimeLine(res){
    const h=res.holiday,holiday=h.next_holiday;
    const events=[];
    if(holiday)events.push([holiday.date,"Market closed",holiday.name]);
    if(res.earnings.length)events.push([res.earnings[0],"Earnings",symbol+" · estimated "+res.earnings.join(" – ")]);
    res.macro.filter(r=>r.date>=res.now.slice(0,10)).slice(0,8).forEach(r=>events.push([r.date,r.source,r.event+" · "+r.time_et+" ET"]));
    const articles=res.news.map(([when,title,source,url])=>{
      const text=/^https?:\/\//i.test(url)?`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(title)} ↗</a>`:esc(title);
      return `<article><small>${esc(timeET(when))} · ${esc(source)}</small>${text}</article>`;
    });
    const missing=[!res.earnings.length?"earnings":"",!res.macro.length?"macro":""].filter(Boolean).join(" or ");
    const max=Math.max(.01,...res.months.map(r=>Math.abs(r.avg_return_pct)));
    return `<h3>${esc(symbol)} · Upcoming events</h3><div class="panel op-events">
      ${events.sort((a,b)=>a[0].localeCompare(b[0])).map(([date,category,title])=>`<article><small>${esc(date)} · ${esc(category)}</small>${esc(title)}</article>`).join("")}
      <p>Holiday liquidity risk · ${fmt(h.liquidity_risk_score,0)}/100</p>${missing?`<p>No ${missing} date returned. Calendar coverage may be incomplete.</p>`:""}</div>
      <h3>Recent news</h3><div class="panel op-events">${articles.slice(0,4).join("")||"No timestamped stories returned."}
      ${articles.length>4?fold("More headlines · "+(articles.length-4),articles.slice(4).join("")):""}</div>
      <h3>Monthly returns · 5-year history</h3><div class="panel">${res.months.map(r=>{
        const v=r.avg_return_pct,width=Math.abs(v)*49/max;
        return `<div class="op-month"><span>${esc(r.month_name)}</span><i><em style="left:${v<0?50-width:50}%;width:${width}%;background:${v<0?"var(--red)":"var(--green)"}"></em></i>
          <b>${r.samples?fmt(v)+"%":"—"}</b></div>`;
      }).join("")||"Seasonality unavailable."}
      ${Charts.values(["Month","Samples","Mean %","Median %","Positive %"],res.months.map(r=>[r.month_name,r.samples,r.avg_return_pct,r.median_return_pct,r.positive_rate_pct]))}</div>`;
  }

  function risk(p,op){
    const s=p.reference.scale,levels=Object.keys(p.marks).map(Number).sort((a,b)=>a-b);
    const low=levels.filter(x=>x<=op-.12*s&&x>=op-1.5*s).at(-1);
    const high=levels.find(x=>x>=op+.12*s&&x<=op+1.5*s);
    const stop=Math.max(.01,+((low??op-.4*s)-.08*s).toFixed(2)),cap=+((high??op+.4*s)+.08*s).toFixed(2);
    const room=(target,exit)=>target?fmt(Math.abs(target-op)/Math.max(.01,Math.abs(op-exit)))+"R":"—";
    return `<div class="op-risk"><b>Stock</b><b>Stop</b><b>Level</b><b>Room</b>
      <span>Long</span><span>${USD(stop)}</span><span>${USD(high)}</span><span>${room(high,stop)}</span>
      <span>Short</span><span>${USD(cap)}</span><span>${USD(low)}</span><span>${room(low,cap)}</span></div>
      <p>Minimum ${p.rr}R · Nearest obstacle within 1.5 opening ranges. A dash means no nearby level.</p>`;
  }

  function pressure(p,row){
    const [price,,,,,move,release,amp]=row,op=price/100,prior=p.reference.close;
    const net=move+release,unit=p.name!==inferred?"shares":"index units";
    const flow=x=>Math.abs(x)<.00001?"Flat":(x>0?"Buy ":"Sell ")+fmt(Math.abs(x),p.name!==inferred?0:3);
    const crossed=p.strikes.filter(([k,call])=>call?prior<=k&&k<op:prior>=k&&k>op).map(x=>x[0]);
    const range=USD(crossed[0])+(crossed.at(-1)!==crossed[0]?" – "+USD(crossed.at(-1)):"");
    const description=crossed.length?`If customers close ${p.unwind}% of newly in-the-money ${op>prior?"calls":"puts"} at ${range}, the modeled exit adjustment is ${flow(release).toLowerCase()} (${unit}).`:
      "No strike crossed into the money. The exit assumption has no effect here.";
    return `<div class="panel op-hedge"><small>Modeled dealer hedge · ${unit}</small>
      <strong class="${net>0?"up":net<0?"down":""}">${flow(net)}</strong>
      <div class="between"><span>Gap · ${flow(move)}</span><span>Exits · ${flow(release)}</span></div>
      <p>${description} Remaining hedges could ${amp>.08?"amplify the move":amp<-.08?"dampen the move":"have little net effect"}.</p></div>`;
  }
  function curve(p){
    const grid=p.grid,lo=grid[0][0],hi=grid.at(-1)[0];
    const sample=grid.filter((r,i)=>i%Math.ceil(grid.length/110)===0||i===grid.length-1);
    const x=r=>8+304*(r-lo)/(hi-lo);
    const yMax=Math.max(.00001,...sample.map(r=>Math.abs(r[5]+r[6])));
    const y=r=>72-55*(r[5]+r[6])/yMax;
    return `<p>Net dealer adjustment by open · ${p.name!==inferred?"shares":"relative index"}. Above zero is buying. The gold line marks your open.</p>
      <svg viewBox="0 0 320 166" role="img" aria-label="Modeled net dealer adjustment by open price">
      <path stroke="#516980" d="M8 72H312" stroke-dasharray="4 3"/>
      <polyline points="${sample.map(r=>x(r[0])+","+y(r)).join(" ")}" fill="none" stroke="#84d0ff" stroke-width="2"/>
      <line id="opPointer" y1="7" y2="135" stroke="#ffd283" stroke-width="2"/>
      <g font-size="13" fill="#c3daf0"><text x="8" y="158">${USD(lo/100)}</text><text text-anchor="end" x="312" y="158">${USD(hi/100)}</text></g></svg>
      ${Charts.values(["Open","Gap","Exits","Net"],sample.map(r=>[USD(r[0]/100),fmt(r[5],3),fmt(r[6],3),fmt(r[5]+r[6],3)]),"Curve samples")}`;
  }
  function buildView(message,frozen=false){
    const p=data.plans[selected],d=p.details,g=p.grid,lo=g[0][0],hi=g.at(-1)[0];
    const about=p.name!==inferred?`${esc(d.side)} assumed for customers. Dealer exposure is modeled at 100% of covered open interest. ${p.count} listed option rows across ${d.expiries.length} expiries, fetched ${timeET(d.source)}.`:
      `Estimated mix · ${d.dte} days · ${d.iv}% IV. Inferred anchors can reuse listed levels. Agreement is not independent evidence.`;
    const windows=p.windows.map((list,i)=>`<div class="op-window"><b>${labels[i]}</b>${list.map(([a,b,target,score])=>
      action("jump-"+Math.floor((a+b)/2),USD(a/100)+(b!==a?" – "+USD(b/100):"")+(target?" → "+USD(target):"")+" · "+score)).join("")}</div>`).join("");
    const tests=p.tests.map(([h,n,loss,base],i)=>[labels[i],p.totals[i].join(" / "),n,n?fmt(loss/n,4):"—",n?fmt(base/n,4):"—"]);
    $("opOut").innerHTML=`<div class="between op-heading"><b>${esc(p.symbol)} · ${p.day}</b><span>9:30–10:00 ET</span></div>
      ${data.plans.length>1?tabs(data.plans.map((plan,i)=>[i,plan.name]),selected,"model"):`<b class="op-tag">${esc(p.name)}</b>`}
      <p id="opStatus" role="status" class="${frozen?"":"op-status"}">${esc(message)}</p>
      ${d.hv_pct?`<p class="op-source">OCC settlement open interest · Report date unknown. Estimated IV ${esc(d.hv_pct)}% from ${esc(d.returns)} daily returns through the reference close, applied across all strikes. Retrieved ${timeET(d.source)}.</p>`:
        p.name!==inferred?`<p class="op-source">Yahoo Finance · Listed IV · Open interest date unknown. Retrieved ${timeET(d.source)}.</p>`:""}
      ${Object.values(data.issues||{}).map(x=>`<p class="warn">${esc(x)}</p>`).join("")}
      <div class="panel op-slider"><div class="between"><label for="opPrice">Assumed open<br><b id="opGap"></b></label>
        <input id="opPrice" type="number" inputmode="decimal" step=".01" min="${lo/100}" max="${hi/100}"></div>
        <input id="opRange" type="range" aria-label="Assumed opening price in cents" min="${lo}" max="${hi}" step="1">
        <div class="between"><small>${USD(lo/100)}</small>${action("jump-"+Math.round(p.reference.close*100),"Close "+USD(p.reference.close))}<small>${USD(hi/100)}</small></div>
        <small id="opStep"></small>
      </div>
      <div id="opScores"></div><div id="opHedge"></div>
      ${fold("Opening ranges · tap to test",'<p>Strongest ranges for each scenario, within four points of its peak. Tap a range to test its midpoint. The arrow points to the modeled level.</p>'+windows)}
      ${fold("Dealer response curve",curve(p))}
      ${fold("Stock risk & reward",'<div id="opRoom"></div>'+Charts.values(["Level","Basis"],Object.entries(p.marks).sort((a,b)=>+a[0]- +b[0]).map(([v,k])=>[USD(v),k[1].join(" · ")]),"Stock and strike levels"))}
      ${fold("Backtest & model inputs",`<p>${about} These are stress scenarios. Actual dealer positions, exits and hedge timing are unknown.</p>
      <p>Yahoo regular stock bars · ${p.reference.day} close ${USD(p.reference.close)}. Median opening range ${USD(p.reference.scale)}. Price history alone tests similar gaps against the expanding baseline. A smaller Brier loss is better. These tests cannot verify historic dealer activity.</p>
      <div id="opEvidence"></div>
      ${Charts.values(["Event","Hits / total","Tests","Gap loss","Base loss"],tests,"Walk-forward test")}
      ${Charts.values(["Frame","Score / 12","RSI","ATR","Pressure"],data.coverage,"Timeframe inputs")}`)}
      <p>Research only · No orders are placed. Quotes may be delayed.</p>`;
    $("opRange").oninput=e=>update(+e.target.value);
    $("opPrice").onchange=e=>update(e.target.value?Math.round(+e.target.value*100):cents);
    $("opPrice").onkeydown=e=>{if(e.key==="Enter")e.target.blur()};
    update(cents);
  }
  function update(x){
    const p=data.plans[selected],g=p.grid,r=p.reference;
    cents=Math.max(g[0][0],Math.min(g.at(-1)[0],x));
    const row=rowAt(p,cents),open=cents/100,gap=(open-r.close)/r.close*100;
    const [price,scores,pin,upper,lower]=row,[swing,band,back]=p.distances;
    $("opRange").value=cents;
    $("opRange").setAttribute("aria-valuetext",USD(open));
    $("opPrice").value=open.toFixed(2);
    $("opGap").textContent=(gap>0?"+":"")+gap.toFixed(2)+"% from close";
    $("opStep").textContent=price!==cents?"Scored at "+USD(price/100)+" · grid step up to "+p.step+"¢":"";
    $("opPointer").setAttribute("x1",8+304*(cents-g[0][0])/(g.at(-1)[0]-g[0][0]));
    $("opPointer").setAttribute("x2",$("opPointer").getAttribute("x1"));
    const rules=[`Cross ${USD(open-swing)} and ${USD(open+swing)} in separate 5m bars by 10:00.`,
      `Close near ${USD(pin)} (±${USD(band)}) at 9:55 and 10:00.`,
      `Touch ${USD(upper)}, then close ≤ ${USD(upper-back)} at 9:45.`,
      `Touch ${USD(lower)}, then close ≥ ${USD(lower+back)} at 9:45.`,
      `Close ≥ ${USD(open+swing)} at 9:55 and 10:00.`,
      `Close ≤ ${USD(open-swing)} at 9:55 and 10:00.`];
    const other=data.plans.length>1?rowAt(data.plans[1-selected],cents):null;
    const prior=$("opScores").querySelector("details")?.open;
    $("opScores").innerHTML=`<div class="op-levels">${[["Reclaim",lower],["Pin",pin],["Reject",upper]].map(([key,v])=>`<div><small>${key}</small><b>${USD(v)}</b></div>`).join("")}</div>
    <div class="op-heading between"><b>Scenario scores</b><small>Support / 100</small></div>
    ${labels.map((label,i)=>`<div class="op-score"><span>${label}</span><i><em style="width:${scores[i]}%;background:${colors[i]}"></em></i><b>${scores[i]}</b></div>`).join("")}
    <p>Scores overlap and are not probabilities. All times Eastern.</p>
    ${fold("What would confirm each scenario?",rules.map((v,i)=>`<p><b>${labels[i]}</b><br>${v}</p>`).join(""),prior)}`;
    $("opHedge").innerHTML=pressure(p,row);
    $("opRoom").innerHTML=risk(p,price/100);
    const delta=(price/100-r.close)/r.scale;
    const cohort=p.samples[delta< -1?-2:delta<-.25?-1:delta<=.25?0:delta<=1?1:2];
    $("opEvidence").innerHTML=Charts.values(["Event","Gap hits","Cases","Used gap"],cohort.map((v,i)=>[labels[i],v[1],v[2],v[3]?"Yes":"No"]),"Similar openings")+
      (other?Charts.values(["Event",p.name,data.plans[1-selected].name],labels.map((s,i)=>[s,scores[i],other[1][i]]),"Compare both models"):"");
  }
  function readSettings(){
    if(!$("opForm"))return;
    const params=Object.fromEntries(new FormData($("opForm")));
    for(const k of Object.keys(settings))if(params[k])settings[k]=+params[k];
    symbol=params.symbol?.trim().toUpperCase()||symbol;
  }
  async function request(){
    const n=++token;
    readSettings();
    if(!/^[A-Z]{1,7}(-[A-Z])?$/.test(symbol)||symbol==="XAUUSD"){
      $("opOut").textContent="Enter a US stock or ETF such as SOXL. Perpetual prices cannot verify a US opening bell.";return;
    }
    if(!navigator.onLine){$("opOut").textContent="Offline. Saved opens are available on this device.";return}
    const isMap=page==="maps";
    $("opOut").innerHTML=`<p role="status">${isMap?"Checking prior closes, listed options and historical openings":"Checking the calendar and recent news"} for ${esc(symbol)}…</p>`;
    const started=performance.now();
    try{
      const params=new URLSearchParams({symbol,...(isMap?settings:{})});
      const res=await api("/api/opening/"+page+"?"+params);
      if(n!==token||!active())return;
      if(!isMap){$("opOut").innerHTML=displayTimeLine(res);return}
      data=res;selected=0;cents=Math.round(data.plans[0].reference.close*100);
      // Count network and calculation time against the pre-bell deadline.
      clock=Date.parse(data.now)-started;bell=Date.parse(data.bell);
      filtered=false;
      buildView("Checking local storage…");
      let message;
      try{message=await freeze(res.plans,clock,bell)}
      catch{message="Could not save. Check free space and site storage. This map is a preview."}
      if(n===token&&$("opStatus")){$("opStatus").textContent=message;refreshJournal(true)}
    }catch(e){
      if(n===token)$("opOut").textContent=e.message+" Try again or open Saved opens.";
    }
  }
  function mount(tab,auto=true){
    token++;page=tab;
    root().innerHTML=`<h2>Opening scenarios</h2>
      ${tabs([["maps","Scenarios"],["timing","Timing"],["saved","Saved opens"]],tab,"tab")}
      ${tab==="saved"?"":`<form id="opForm"><div class="row65">
      <input class="symbol flex" name="symbol" id="opSymbol" aria-label="US stock or ETF" value="${esc(symbol)}" maxlength="9" autocapitalize="characters" spellcheck="false" required>
      <button class="primary" type="submit">${tab==="maps"?"Analyze":"Refresh"}</button></div>
      ${tab==="maps"?fold("Model assumptions",`<label>Assumed customer positions · listed<select name="side">${options(sides)}</select></label>
        <div class="op-grid">
        <label>New ITM exits (%)<input name="unwind" type="number" min="0" max="100" required></label>
        <label>Map width (±%)<input name="span" type="number" min="5" max="40" required></label>
        <label>Inferred days<input name="dte" type="number" min="1" max="180" required></label>
        <label>Inferred IV (%)<input name="iv" type="number" min="1" max="500" step="any" required></label>
        <label>Minimum R<input name="rr" type="number" min=".5" max="10" step="any" required></label>
        <button type="submit">Recalculate</button></div><p>Analyze saves the full pre-open price range for each available model. Changing these inputs creates a separate map.</p>`):""}</form>`}
      <button class="full stack" data-cloud="show">Watchlist opens · Cloud journal</button>
      <div id="opOut"></div>`;
    if(tab==="saved"){refreshJournal(true);return}
    const form=$("opForm");
    if(tab==="maps")for(const [k,v] of Object.entries(settings))form.elements[k].value=v;
    form.onsubmit=e=>{e.preventDefault();request()};
    form.oninput=()=>{token++;$("opOut").textContent="Apply your changes to refresh the results."};
    if(auto)request();
  }
  function render(ticker,rr){
    symbol=(next?.symbol||ticker).toUpperCase().replace(/^HL:XYZ:/,"");
    settings.rr=rr||2;
    const tab=next?.tab||"maps";next=null;
    mount(tab,!nextCloud);
    if(nextCloud){
      const {p,op}=nextCloud;
      nextCloud=null;symbol=p.symbol;
      $("opSymbol").value=symbol;
      data={plans:[p]};selected=0;filtered=true;
      cents=Math.round((op||p.reference.close)*100);
      buildView("Render snapshot · "+timeET(p.snapshot)+" · "+p.rr+"R · "+p.unwind+"% exits",true);
    }
  }
  let nextCloud;
  function fromCloud(p,op){
    nextCloud={p,op};next={symbol:p.symbol,tab:"maps"};showPage("opening");
  }
  document.addEventListener("click",async e=>{
    const btn=e.target.closest("[data-opening],[data-bell]");
    if(!btn)return;
    const dest=btn.dataset.bell;
    if(dest){
      next={tab:["timing","saved"].includes(dest)?dest:"maps",
        symbol:dest==="gex"?$("gexTicker")?.value.trim():$("tickerForm")?.elements.ticker.value.trim()};
      showPage("opening");return;
    }
    const [key,value]=btn.dataset.opening.split("-");
    if(key==="tab"){readSettings();mount(value)}
    if(key==="check")refreshJournal(true);
    if(key==="model"){
      const msg=$("opStatus").textContent;
      selected=+value;buildView(msg,filtered);
    }
    if(key==="jump"){update(+value);$("opPrice").closest(".op-slider").scrollIntoView({block:"center"})}
    if(key==="restore"){
      const n=++token;
      try{
        const p=await read("maps",value);
        if(!p||n!==token)return;
        symbol=p.symbol;
        mount("maps",false);data={plans:[p]};selected=0;filtered=true;
        cents=Math.round(p.reference.close*100);
        buildView("Saved map · "+timeET(p.snapshot)+" · "+p.rr+"R · "+p.unwind+"% exits. Analyze for a new map.",true);
        window.scrollTo(0,0);
      }catch{$("opOut").textContent="Could not load this map from your device."}
    }
  });
  setInterval(()=>{
    if(document.hidden||!active())return;
    if(page==="saved"||page==="maps"&&performance.now()+clock>=bell)refreshJournal(true);
    if(page==="maps"&&!filtered&&$("opStatus")&&performance.now()+clock>=bell)
      $("opStatus").textContent="Forecast window closed. Check Saved opens for observed outcomes.";
  },60000);
  async function archive(rows){
    if(!rows.length)return;
    await write(index=>rows.forEach(r=>{
      if(r.actual?.done)index.put({...r,id:"server-"+r.id,cloudArchive:true},"server-"+r.id);
    }));
  }
  return {render,fromCloud,card:savedCard,archive};
})();

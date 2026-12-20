/* Opening review. This tab holds only frozen scenario levels, scores and
   derived checks. No remote calls, scheduled jobs or browser storage. */
(() => {
"use strict";
const events = ["Whipsaw", "Pin", "Upper rejection", "Lower reclaim", "Upside hold", "Downside hold"];
const MINUTE = 60000;
const dayClock = new Intl.DateTimeFormat("en-US", {
  timeZone:"America/New_York", year:"numeric", month:"2-digit", day:"2-digit",
  hour:"2-digit", minute:"2-digit", hourCycle:"h23"
});
const dollars = new Intl.NumberFormat("en-US", {
  style:"currency", currency:"USD", minimumFractionDigits:2, maximumFractionDigits:4
});
const price = n => dollars.format(n);
const cent = n => Math.round((n + Number.EPSILON) * 100) / 100;
const round4 = n => Math.round(n * 10000) / 10000;
const esc = v => String(v).replace(/[<>&"']/g, k => ({"<":"&lt;",">":"&gt;","&":"&amp;",'"':"&quot;","'":"&#39;"})[k]);
function eastern(value) {
  const t = typeof value === "number" ? value : Date.parse(value);
  if(!Number.isFinite(t)) return null;
  const f = Object.fromEntries(dayClock.formatToParts(t).map(v => [v.type,v.value]));
  return {day:f.year+"-"+f.month+"-"+f.day, minute:60*Number(f.hour)+Number(f.minute), t};
}
function weekdayAfter(isoDay) {
  const d = new Date(isoDay+"T12:00:00Z");
  do { d.setUTCDate(d.getUTCDate()+1); } while([0,6].includes(d.getUTCDay()));
  return d.toISOString().slice(0,10);
}
function validBar(b) {
  return b && [b.open,b.low,b.high,b.close].every(v => Number.isFinite(v) && v>0)
    && b.high>=Math.max(b.open,b.close) && b.low<=Math.min(b.open,b.close);
}
function block(bars, day, n, cutoff) {
  // Only the required first N candles. One duplicated, partial or missing bar
  // invalidates the entire window. Timestamps indicate the START of a bar.
  const rows = [];
  for(const b of bars) {
    const when = eastern(b?.time);
    if(!when || when.day!==day || when.minute<570 || when.minute>=570+n*5) continue;
    if(!validBar(b) || when.minute%5 || when.t%MINUTE || when.t+5*MINUTE>cutoff
       || when.minute!==570+5*rows.length) return null;
    rows.push(b);
  }
  return rows.length===n ? rows : null;
}
function distances(scale) {
  return [0.32,0.16,0.18].map(v => Math.max(0.01,cent(v*scale)));
}
function thresholds(op,row,scale) {
  const [swing,band,back] = distances(scale);
  const [,pin,top,bottom] = row;
  return {
    up:round4(op+swing), down:round4(op-swing), minPin:round4(pin-band), maxPin:round4(pin+band),
    top, bottom, reject:round4(top-back), reclaim:round4(bottom+back)
  };
}
function conditions(t) {
  return [
    "Reach "+price(t.up)+" and "+price(t.down)+" in separate 5m bars by 10:00.",
    "Both final closes fall within "+price(t.minPin)+" to "+price(t.maxPin)+".",
    "Reach "+price(t.top)+" by 9:45 and close at "+price(t.reject)+" or lower at 9:45.",
    "Touch "+price(t.bottom)+" or lower by 9:45 and close at "+price(t.reclaim)+" or higher at 9:45.",
    "Both final closes reach or exceed "+price(t.up)+".",
    "Both final closes are at or below "+price(t.down)+"."
  ];
}
function grade(bars,t) {
  if(!Array.isArray(bars)||bars.length!==6||!bars.every(validBar)) return null;
  const highs=[],lows=[];
  bars.forEach((b,i) => {
    if(b.high>=t.up) highs.push(i);
    if(b.low<=t.down) lows.push(i);
  });
  const both = highs.some(i => lows.some(j => i!==j));
  const first=bars.slice(0,3), last=bars.slice(4);
  return [
    !both&&highs.length&&lows.length ? null : both,
    last.every(b => b.close>=t.minPin && b.close<=t.maxPin),
    first.some(b => b.high>=t.top) && bars[2].close<=t.reject,
    first.some(b => b.low<=t.bottom) && bars[2].close>=t.reclaim,
    last.every(b => b.close>=t.up),
    last.every(b => b.close<=t.down)
  ];
}
function nearest(ladder,p) {
  let best=0;
  for(let i=1;i<ladder.length;i++)
    if(Math.abs(ladder[i][0]-p)<Math.abs(ladder[best][0]-p)-1e-9) best=i;
  return best;
}
function samples(ladder,close,scale,current) {
  return [...new Set([-1,-0.5,0,0.5,1].map(k => nearest(ladder,close+k*scale))
    .concat(current))].sort((a,b) => a-b);
}
function validModel(o) {
  return Number.isFinite(o?.range)&&o.range>0&&Array.isArray(o.ladder)&&o.ladder.length>0
    &&o.ladder.length<=500&&o.ladder.every((r,i) =>
      Array.isArray(r)&&r.length===10&&r.every((v,k) =>
        Number.isFinite(v)&&(k<4?v>0:v>=0&&v<=100))&&(!i||o.ladder[i-1][0]<r[0]));
}
function eligibility(data,now) {
  const clock=eastern(now), end=eastern(data.opening_ref||data.asof);
  const next=eastern(data.next_open);
  const until=eastern(data.asof);
  const last=data.bars?.at(-1);
  const fail=reason=>({reason});
  if(!validModel(data.opening)||!end||!clock||!until||!last||!validBar(last)||
    Date.parse(last.time)+5*MINUTE!==until.t)
    return fail("This snapshot needs a dated price ladder and completed candles.");
  if(data.synthetic) return {day:weekdayAfter(end.day),practice:true};
  if(!data.opening_ref||end.t!==until.t||until.t>now||data.market_status==="Delayed"||
    ![780,960].includes(end.minute)||end.t%MINUTE)
    return fail("Save after a verified session close. During trading, the model already uses intraday information.");
  if(!next||next.minute!==570||next.t%MINUTE||next.t<=end.t)
    return fail("The next session has no verified opening time.");
  if(now>=next.t) return fail("This open has already started. Save again after today’s close.");
  return {day:next.day,at:next.t,practice:false};
}
function freeze(data,now,index) {
  const schedule=eligibility(data,now);
  if(schedule.reason||!Number.isInteger(index)||!data.opening.ladder[index]) return null;
  return {
    ...schedule, symbol:data.symbol, provider:data.provider||"", saved:now,
    asof:data.asof, selected:index, scale:data.opening.range,
    ladder:data.opening.ladder.map(row=>row.slice())
  };
}
function review(snapshot,data,now) {
  if(snapshot.practice) return {message:"Practice only. The fictional sample has no future feed. Use the historical replay below."};
  if(data.synthetic||data.symbol!==snapshot.symbol||(data.provider||"")!==snapshot.provider)
    return {message:"Load the saved symbol on its original feed to check this open."};
  const cutoff=Math.min(now,Date.parse(data.asof));
  if(!Number.isFinite(cutoff)||snapshot.saved>=snapshot.at||snapshot.saved<Date.parse(snapshot.asof))
    return {message:"The timestamps cannot be verified."};
  if(cutoff<snapshot.at+30*MINUTE)
    return {message:"Waiting for six completed 5m candles through 10:00 ET on "+snapshot.day+"."};
  const candles=block(data.bars,snapshot.day,6,cutoff);
  if(!candles||Date.parse(candles[0].time)!==snapshot.at)
    return {message:"No grade. The exact 9:30–10:00 ET window is missing, incomplete or no longer on this chart."};
  const op=candles[0].open, ladder=snapshot.ladder;
  if(op<ladder[0][0]||op>ladder.at(-1)[0])
    return {message:"No grade. The observed "+price(op)+" open was outside the frozen price ladder."};
  const row=ladder[nearest(ladder,op)];
  const limits=thresholds(op,row,snapshot.scale);
  return {op,row,limits,hits:grade(candles,limits),close:candles[5].close};
}
function historical(data,now) {
  // Independent one-session diagnostic. Deliberately never reads the latest
  // model, historical frequencies, price, trend scores or full-sample range.
  const cutoff=Math.min(Date.parse(data.asof),now);
  if(!Number.isFinite(cutoff)) return null;
  const days=[...new Set(data.bars.map(b=>eastern(b?.time)?.day).filter(Boolean))].slice(-2);
  if(days.length<2||weekdayAfter(days[0])!==days[1]) return null;
  const [prior,day]=days;
  const full=block(data.bars,prior,78,cutoff);
  const start=block(data.bars,day,6,cutoff);
  if(!full||!start) return null;
  const low=rows=>Math.min(...rows.map(b=>b.low)),high=rows=>Math.max(...rows.map(b=>b.high));
  const first=full.slice(0,6);
  const close=cent(full.at(-1).close), op=start[0].open;
  const scale=cent(Math.max(0.08,close*(high(first)-low(first))/first[0].open));
  if(close<1||scale>=close*0.45) return null;
  const refs=[cent(low(full)),close,cent(high(full))];
  const pin=refs.reduce((a,b)=>Math.abs(a-op)<=Math.abs(b-op)?a:b);
  const top=refs.find(p=>p>op)??cent(op+scale/2);
  const bottom=refs.filter(p=>p<op).at(-1)??Math.max(0.01,cent(op-scale/2));
  const limits=thresholds(op,[op,pin,top,bottom],scale);
  return {prior,day,ref:close,op,scale,limits,hits:grade(start,limits),close:start[5].close};
}
if(typeof module!=="undefined"&&module.exports) {
  module.exports={eastern,weekdayAfter,block,distances,thresholds,grade,nearest,samples,eligibility,freeze,review,historical};
  return;
}
const saved=new Map();
let owner=null,controller=null;
const keyFor=(symbol,practice,day)=>(practice?"demo":"member")+"|"+symbol+"|"+day;
function resultLabel(v) {return v===null?"Unclear":v?"Observed":"Absent"}
function checks(limits,row=null,hits=null) {
  const rules=conditions(limits);
  return '<ol class="or-checks">'+events.map((name,i)=>
    '<li><div><strong>'+name+'</strong>'+(row?'<span>'+row[i+4]+' / 100</span>':'')+
    (hits?'<b class="or-outcome'+(hits[i]===true?' or-hit':'')+'">'+resultLabel(hits[i])+'</b>':'')+
    '</div><p>'+rules[i]+'</p></li>').join("")+'</ol>';
}
function resultCard(r,title) {
  const move=100*(r.close/r.op-1);
  return '<div class="or-result"><strong>'+title+'</strong><p>9:30 open '+price(r.op)+
    ' · 10:00 close '+price(r.close)+' · '+(move>0?"+":"")+move.toFixed(2)+'%</p>'+
    (r.row?'<p>Nearest saved price '+price(r.row[0])+'. The modeled levels stay frozen. Move thresholds use the observed open.</p>':'')+
    checks(r.limits,r.row,r.hits)+'</div>';
}
function mount(root,data,account) {
  if(!root) return;
  controller?.abort();
  controller=new AbortController();
  const options={signal:controller.signal};
  const identity=account?.active&&account?.signed_in&&account?.email?account.email:null;
  if(identity!==owner){saved.clear();owner=identity}
  if(!data||!Array.isArray(data.bars)||!validModel(data.opening)||
     (!data.synthetic&&!identity)) {
    root.replaceChildren();
    return;
  }
  const previousOpen=root.querySelector(".or-history")?.open;
  const previousStored=root.querySelector(".or-saved")?.open;
  const o=data.opening,rows=o.ladder;
  const close=data.opening_close??data.bars.at(-1)?.close;
  const symbol=String(data.symbol);
  const lab=document.getElementById("op-slider"), input=document.getElementById("open-price");
  const labIndex=()=>lab&&Number.isInteger(+lab.value)&&rows[+lab.value]?+lab.value:nearest(rows,o.price);
  let index=labIndex();
  root.innerHTML='<section class="panel or-review" aria-label="Opening review">'+
    '<div class="or-head"><h2>Opening review</h2><span>'+esc(symbol)+(data.synthetic?" · Practice":"")+'</span></div>'+
    '<p>Choose an assumed open or move the Opening lab slider. Each row highlights the strongest modeled scenario at that price.</p>'+
    '<div class="or-cols"><div><div class="or-axis"><span>If it opens at</span><span>Top scenario</span><span>Score</span></div>'+
    '<div class="or-list"></div><p class="or-caption">Prices sample the previous close and half-range moves on either side. Ties share the highest score. Scenarios may overlap.</p></div>'+
    '<div><h3 class="or-assumed"></h3><div class="or-tests"></div></div></div>'+
    '<div class="or-action"><button type="button" class="accent" data-review="save">'+(data.synthetic?"Save practice snapshot":"Save opening forecast")+'</button>'+
    '<p class="or-why" role="status"></p></div>'+
    '<details class="or-saved"><summary></summary><div class="or-journal"></div></details>'+
    '<details class="or-history"><summary>Replay the last available open</summary><div class="or-past"></div></details>'+
    '<details><summary>How these checks work</summary>'+
    '<p>The six scores measure price-model support out of 100. They are neither odds nor trade recommendations. There is no options chain, dealer inventory or proof of trapped buyers or sellers.</p>'+
    '<p>All times are Eastern. The final closes are at 9:55 and 10:00. The test uses 32% of a typical opening range for each side of a whipsaw or hold, 16% for the pin band and 18% for a rejection or reclaim. This view uses the displayed range, rounded to cents. A whipsaw inside a single bar is unclear.</p>'+
    '<p>One saved grid per symbol and opening date. The app checks when you load that symbol again with six complete opening candles. The provider’s 9:30 candle can differ from an official auction print. Data revisions, splits and missing sessions can distort results.</p>'+
    '<p>Up to 20 snapshots stay in this tab’s memory. Reloading, closing the tab or changing accounts clears them. The app does not check in the background.</p></details></section>';
  const $=selector=>root.querySelector(selector);
  function renderPrice(keepFocus=false) {
    const row=rows[index];
    $(".or-list").innerHTML=samples(rows,close,o.range,index).map(i=>{
      const r=rows[i], scores=r.slice(4), peak=Math.max(...scores);
      return '<button type="button" data-review="price" data-row="'+i+'" aria-pressed="'+(i===index)+'"><span>'+price(r[0])+
        '</span><span>'+events.filter((_,j)=>scores[j]===peak).join(" / ")+'</span><b>'+peak+'</b></button>';
    }).join("");
    $(".or-assumed").textContent="If the open is "+price(row[0]);
    $(".or-tests").innerHTML=checks(thresholds(row[0],row,o.range),row);
    if(keepFocus) $('.or-list [aria-pressed="true"]').focus({preventScroll:true});
  }
  function journal(openAfterSave=false) {
    const now=Date.now();
    const schedule=eligibility(data,now);
    const exists=saved.has(keyFor(symbol,!!data.synthetic,schedule.day));
    const why=schedule.reason||(exists?"A snapshot for this open is already saved.":saved.size>=20?"Remove a snapshot before saving more.":"");
    $('[data-review="save"]').disabled=!!why;
    $(".or-why").textContent=why||(data.synthetic?"Freeze this example in this tab only. There is no live outcome for the sample.":"Save all six scores at every tested price for "+schedule.day+". Check here after 10:00 ET in this tab.");
    $(".or-saved summary").textContent="Saved in this tab ("+saved.size+")";
    $(".or-saved").open=openAfterSave||!!previousStored;
    const items=[...saved.entries()].reverse();
    $(".or-journal").innerHTML=items.map(([key,s])=>{
      const matches=s.symbol===symbol&&!!data.synthetic===s.practice;
      if(matches&&!s.result) {
        const result=review(s,data,now);
        if(result.hits) s.result=result;
        else s.message=result.message;
      }
      const row=s.ladder[s.selected];
      const title=esc(s.symbol)+(s.practice?" · Practice":" · "+s.day);
      const stamp=dayClock.format(new Date(s.saved));
      return '<article><div class="or-head"><strong>'+title+'</strong>'+
        '<button type="button" class="text" data-review="remove" data-key="'+esc(key)+'" aria-label="Remove '+title+'">Remove</button></div>'+
        '<p>Saved '+stamp+' ET · Assumed '+price(row[0])+'</p>'+
        (s.result?resultCard(s.result,"First 30 minutes"):'<p>'+(matches?s.message:"Load this symbol again to check its open.")+'</p>')+
        '<details><summary>Six scores at the saved assumption</summary>'+checks(thresholds(row[0],row,s.scale),row)+'</details></article>';
    }).join("")||'<p>No saved snapshots. Saves stay in memory until you reload or close this tab.</p>';
  }
  function replay() {
    const r=historical(data,Date.now());
    $(".or-history").open=!!previousOpen;
    $(".or-past").innerHTML=r?
      '<p>'+(data.synthetic?"Fictional prices. ":"")+'This single-session replay uses only '+r.prior+
      ' high, low, close ('+price(r.ref)+') and its first 30-minute range scaled to the close ('+price(r.scale)+'). It excludes the current model scores.</p>'+
      resultCard(r,"Observed "+r.day+" open"):
      '<p>Replay needs a full prior session and the following weekday’s first six completed 5m bars. Shortened days, gaps and missing candles are skipped.</p>';
  }
  function sync(){index=labIndex();renderPrice()}
  lab?.addEventListener("input",sync,options);
  input?.addEventListener("change",sync,options);
  document.querySelector('[data-act="reset-open"]')?.addEventListener("click",()=>queueMicrotask(sync),options);
  root.addEventListener("click",e=>{
    const b=e.target.closest("button[data-review]");
    if(!b||!root.contains(b))return;
    if(b.dataset.review==="price") {
      index=Number(b.dataset.row);
      if(lab){lab.value=String(index);lab.dispatchEvent(new Event("input",{bubbles:true}))}
      renderPrice(true);
    }else if(b.dataset.review==="save") {
      const entry=freeze(data,Date.now(),index);
      if(entry&&saved.size<20){
        const key=keyFor(symbol,entry.practice,entry.day);
        if(!saved.has(key))saved.set(key,entry);
      }
      journal(true);
    }else if(b.dataset.review==="remove"){
      saved.delete(b.dataset.key);
      journal(true);
    }
  },options);
  renderPrice();
  journal();
  replay();
}
window.SwingReview={mount};
})();

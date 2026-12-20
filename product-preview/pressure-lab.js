/* Candle-based diagnostics only. All calculations use the closed bars already on the Desk. */
(() => {
"use strict";
const FIVE = 300000;
const et = new Intl.DateTimeFormat("en-US", {timeZone:"America/New_York", year:"numeric",
  month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", hourCycle:"h23", weekday:"short"});
const stamp = new Intl.DateTimeFormat("en-US", {timeZone:"America/New_York",
  month:"short", day:"numeric", hour:"2-digit", minute:"2-digit", hourCycle:"h23"});
const sum=(rows,f)=>rows.reduce((n,b)=>n+f(b),0);
const volume=b=>b.volume;
const actions={
  sellers:[1,"Possible trapped sellers"], buyers:[-1,"Possible trapped buyers"],
  accumulation:[1,"Possible accumulation"], distribution:[-1,"Possible distribution"],
  breakout:[1,"Upside breakout"], breakdown:[-1,"Downside break"]
};
function sessions(rows){
  const days=[];
  let previous=null;
  for(const b of rows){
    const t=Date.parse(b.time);
    if(!Number.isFinite(t)||t%FIVE||t<=previous||
      ![b.open,b.high,b.low,b.close,b.volume].every(Number.isFinite)||
      b.volume<0||b.low<=0||b.low>Math.min(b.open,b.close)||b.high<Math.max(b.open,b.close))
      throw Error("Invalid bar");
    const p=Object.fromEntries(et.formatToParts(t).map(x=>[x.type,x.value]));
    const key=p.year+p.month+p.day, minute=+p.hour*60+Number(p.minute);
    if(minute<570||minute>=960||["Sat","Sun"].includes(p.weekday))throw Error("Outside regular hours");
    if(days.at(-1)?.key!==key)days.push({key,bars:[]});
    const day=days.at(-1);
    if(minute!==570+day.bars.length*5)throw Error("Missing session bars");
    day.bars.push({...b,t});
    previous=t;
  }
  return days;
}
// A zero range contributes no directional weight. The denominator still includes its volume.
function signal(bars,i){
  if(i<14||i>=bars.length)return null;
  const base=bars.slice(i-14,i-2), last=bars.slice(i-2,i+1);
  const low=Math.min(...base.map(b=>b.low)),high=Math.max(...base.map(b=>b.high));
  const total=sum(last,volume),normal=sum(base,volume),close=bars[i].close;
  const pressure=total?sum(last,b=>b.high===b.low?0:b.volume*((b.close-b.low)-(b.high-b.close))/(b.high-b.low))/total:null;
  const ratio=normal?4*total/normal:null;
  const down=last.some(b=>b.low<low),up=last.some(b=>b.high>high);
  let key="",reason="";
  if(!normal||!total||base.some(b=>!b.volume)||last.some(b=>!b.volume))reason="A zero-volume bar leaves the evidence incomplete.";
  else if(high===low)reason="The prior hour has no price range.";
  else if(up&&down)reason="Both edges broke. The direction is ambiguous.";
  else if(ratio<1||Math.abs(pressure)<.25)reason="Pressure or volume is below the threshold.";
  else if(close>high&&pressure>0)key="breakout";
  else if(close<low&&pressure<0)key="breakdown";
  else if(close>=low&&close<=high){
    if(down&&pressure>0)key="sellers";
    if(up&&pressure<0)key="buyers";
    if(!down&&!up)key=pressure>0?"accumulation":"distribution";
  }
  if(!key&&!reason)reason="The range break and closing pressure disagree.";
  return {key,reason,side:actions[key]?.[0]||0,pressure,ratio,low,high,down,up,close};
}
function vwap(day){
  const total=sum(day,volume);
  return total?sum(day,b=>b.volume*(b.high+b.low+b.close)/3)/total:null;
}
function ema(values,n){
  if(values.length<n)return [];
  let mean=sum(values.slice(0,n),x=>x)/n;
  const result=[mean];
  for(const x of values.slice(n)){mean+=2/(n+1)*(x-mean);result.push(mean)}
  return result;
}
function macd(days,minutes){
  const step=minutes/5,closes=[];
  for(const {bars} of days)for(let i=step-1;i<bars.length;i+=step)closes.push(bars[i].close);
  const row={minutes,count:closes.length};
  if(closes.length<34)return row;
  const fast=ema(closes,12).slice(14);
  const line=ema(closes,26).map((v,i)=>fast[i]-v);
  const sig=ema(line,9);
  const hist=line.at(-1)-sig.at(-1);
  return {...row,line:line.at(-1),signal:sig.at(-1),hist,
    change:sig.length>1?hist-(line.at(-2)-sig.at(-2)):null};
}
function analyze(rows){
  const days=sessions(rows);
  if(!days.length)throw Error("No closed candles");
  const bars=days.at(-1).bars;
  return {days,bars,last:bars.at(-1),anchor:vwap(bars),current:signal(bars,bars.length-1),
    frames:[5,10,15,30,60].map(m=>macd(days,m))};
}
// A signal is fixed at the close before its outcome window. Subsequent signals
// during that window are counted separately and never replace the first observation.
function replay(days,minutes=30){
  if(![15,30,60].includes(minutes))throw Error("Invalid horizon");
  const width=minutes/5,records=[];
  let overlaps=0,unresolved=0;
  for(const {bars} of days){
    let next=0;
    for(let i=14;i<bars.length;i++){
      const s=signal(bars,i);
      if(!s.side)continue;
      if(i<next){overlaps++;continue}
      next=i+width;
      const future=bars.slice(i+1,next+1);
      if(future.length!==width||future.some(b=>!b.volume)){unresolved++;continue}
      const start=future[0].open,end=future.at(-1).close;
      const move=100*(end-start)/start;
      records.push({key:s.key,side:s.side,t:bars[i].t+FIVE,start,end,move,
        outcome:move===0?"Flat":s.side*move>0?"Aligned":"Opposite"});
    }
  }
  return {records,overlaps,unresolved};
}
if(typeof module!=="undefined"&&module.exports){module.exports={sessions,signal,vwap,analyze,macd,replay};return}

const value=(x,n=2)=>x==null?"—":x.toFixed(n);
const money=x=>x==null?"—":"$"+value(x,x<1?4:2);
const signed=(x,n=2)=>x==null?"—":(x>0?"+":"")+value(x,n);
const tint=x=>x>0?"pl-up":x<0?"pl-down":"";
const direction=x=>x>0?"Up":"Down";
const metric=(tag,v,desc,tone="")=>`<div><span>${tag}</span><strong class="${tone}">${v}</strong><small>${desc}</small></div>`;
function pressureView(a){
  const s=a.current,close=a.last.close;
  const vwapGap=a.anchor==null?null:(close/a.anchor-1)*100;
  const label=actions[s?.key]?.[1]||"No clear pattern";
  const evidence=!s?`Waiting for ${15-a.bars.length} more closed five-minute bars this session.`:
    s.reason||({
      sellers:"Price swept below the prior low and closed back in range with positive pressure.",
      buyers:"Price swept above the prior high and closed back in range with negative pressure.",
      accumulation:"Price stayed in range while volume concentrated in bars closing near their highs.",
      distribution:"Price stayed in range while volume concentrated in bars closing near their lows.",
      breakout:"Price closed above the prior high with positive pressure.",
      breakdown:"Price closed below the prior low with negative pressure."
    })[s.key];
  return `<div class="pl-metrics">
    ${metric("15m pressure",s?.pressure==null?"—":signed(100*s.pressure,1), "−100 to +100",tint(s?.pressure))}
    ${metric("Relative volume",s?.ratio==null?"—":value(s.ratio)+"×","vs prior hour")}
    ${metric("Session VWAP",money(a.anchor),vwapGap==null?"No volume":signed(vwapGap)+"% vs VWAP")}
    ${metric("5m close",money(close),stamp.format(a.last.t+FIVE)+" ET")}
    </div>
    <div class="pl-evidence"><div><b class="${tint(s?.side)}">${label}</b><p>${evidence}</p></div>
    <div class="pl-boundaries"><span>Prior hour low<b>${money(s?.low)}</b></span><span>Prior hour high<b>${money(s?.high)}</b></span></div></div>
    <p class="pl-note">Candle-based estimates cannot identify who traded, opened positions or got trapped.</p>`;
}
function momentum(frames){
  const ready=frames.filter(f=>f.line!=null);
  const missing=frames.filter(f=>f.line==null).map(f=>(f.minutes===60?"1h":f.minutes+"m")+" ("+f.count+"/34)");
  return `<h3>MACD by timeframe</h3>
    ${ready.length?`<div class="pl-scroll" tabindex="0" role="region" aria-label="MACD by timeframe"><table>
    <thead><tr><th>Bars</th><th>MACD</th><th>Signal</th><th>Histogram</th><th>Change</th></tr></thead><tbody>
    ${ready.map(f=>`<tr><th scope="row">${f.minutes===60?"1h":f.minutes+"m"}</th><td>${signed(f.line,4)}</td><td>${signed(f.signal,4)}</td>
    <td class="${tint(f.hist)}">${signed(f.hist,4)}</td><td>${signed(f.change,4)}</td></tr>`).join("")}</tbody></table></div>`:""}
    <p class="pl-note">A positive histogram places MACD above its signal. Change compares the last two histograms.</p>
    ${missing.length?`<p class="pl-note">Waiting for enough bars on ${missing.join(", ")}.</p>`:""}`;
}
function replayView(days,minutes,synthetic){
  const {records,overlaps,unresolved}=replay(days,minutes);
  const count=key=>records.filter(r=>r.outcome===key).length;
  return `<div class="pl-results" role="status">
    ${metric("Graded",records.length,"observations")}
    ${metric("Aligned",count("Aligned"),"with signal")}
    ${metric("Opposite",count("Opposite"),"to signal")}
    ${metric("Flat",count("Flat"),"no change")}
    </div>
    <p class="pl-note">${synthetic?"Synthetic example only. ":""}${days.length} session${days.length===1?"":"s"} in this snapshot. Skipped ${overlaps} overlapping and ${unresolved} incomplete windows. ${records.length?"A short sample cannot establish an edge.":"No eligible outcomes yet."}</p>
    ${records.length?`<div class="pl-scroll" tabindex="0" role="region" aria-label="Individual pressure signals">
    <table><thead><tr><th>Signal ET</th><th>Pattern</th><th>Bias</th><th>Next open</th><th>${minutes}m close</th><th>Price move</th><th>Result</th></tr></thead>
    <tbody>${records.reverse().map(r=>`<tr><th scope="row">${stamp.format(r.t)}</th><td>${actions[r.key][1]}</td><td>${direction(r.side)}</td>
    <td>${money(r.start)}</td><td>${money(r.end)}</td><td>${signed(r.move,3)}%</td><td>${r.outcome}</td></tr>`).join("")}</tbody></table></div>`:""}
    <p class="pl-note">Each signal uses only bars closed by its timestamp. The next bar’s open is compared with the close ${minutes} minutes later. Windows stay within one session and exclude zero-volume bars. These are price moves before costs and slippage. No trades are simulated.</p>`;
}
function mount(root,research){
  if(!root)return;
  const prev=root.querySelector(".pl-lab");
  const open=prev?.open??true,methods=root.querySelector(".pl-method")?.open;
  const regions=[...root.querySelectorAll(".pl-scroll")].map(el=>[el.scrollLeft,el.scrollTop]);
  const targets=".pl-lab>summary, .pl-scroll, .pl-lab select, .pl-method>summary";
  const focused=[...root.querySelectorAll(targets)].indexOf(document.activeElement);
  const horizon=Number(root.querySelector("select")?.value)||30;
  let a;
  try{a=analyze(research.bars)}catch{
    root.innerHTML='<p class="pl-unavailable">Pressure lab needs consecutive five-minute candles from the session open.</p>';
    return;
  }
  const label=actions[a.current?.key]?.[1]||"No clear pattern";
  const sample=research.synthetic===true;
  root.innerHTML=`<details class="pl-lab"${open?" open":""}><summary>
    <span>Pressure lab</span><span class="pl-summary">${sample?"Sample · ":""}${label}</span></summary>
    <div class="pl-body">
    ${pressureView(a)}
    ${momentum(a.frames)}
    <div class="pl-replay"><h3>Pressure replay</h3>
    <label>Review window <select aria-label="Replay horizon">${[15,30,60].map(n=>`<option value="${n}"${horizon===n?" selected":""}>${n} min</option>`).join("")}</select></label></div>
    <div class="pl-history"></div>
    <details class="pl-method"${methods?" open":""}><summary>How these readings work</summary>
    <p>Each five-minute bar scores +100 at its high and −100 at its low. Midpoint and flat bars score zero. Pressure averages the last three scores by volume. Relative volume compares their average volume to the preceding 12 bars.</p>
    <p>Signals require at least 25 points of pressure in either direction, at least 1× relative volume, and 15 traded bars in a row. A positive signal tests an upward move and a negative signal tests a downward move.</p>
    <p>Staying within the prior hour suggests possible accumulation or distribution. A move beyond one edge that closes back inside with opposing pressure flags a possible trap. A close beyond the edge with confirming pressure flags a break. Both edges swept or conflicting evidence suppress the signal.</p>
    <p>Session VWAP weights each bar’s average high, low and close by its volume. It resets at 9:30 a.m. Eastern. The MACD line subtracts the 26-bar exponential average from the 12-bar average. A 9-bar exponential average of that line is the signal. Each starts with a simple average.</p>
    <p>These diagnostics use only the returned five-minute history, independent of chart zoom. Each session starts fresh for range and pressure. MACD continues across sessions but only full intervals anchored at the session open count. The Desk scores can use a longer history.</p>
    </details></div></details>`;
  const selector=root.querySelector("select"),history=root.querySelector(".pl-history");
  function show(){history.innerHTML=replayView(a.days,Number(selector.value),sample)}
  selector.addEventListener("change",show);
  show();
  root.querySelectorAll(".pl-scroll").forEach((el,i)=>{
    if(regions[i]){el.scrollLeft=regions[i][0];el.scrollTop=regions[i][1]}
  });
  if(focused>=0)root.querySelectorAll(targets)[focused]?.focus({preventScroll:true});
}
window.SwingPressure={mount};
})();

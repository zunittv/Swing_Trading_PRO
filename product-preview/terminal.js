/* Client-only range planner. Its only market input is the current Desk's closed bars. */
(() => {
"use strict";
const MINUTE = 60000;
const defaults = Object.freeze({
  budget:50, multiplier:1, step:1, capture:90, buffer:0.5, entries:Object.freeze([15,30,50,70])
});
const price = value => value.toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});
const qty = value => value.toLocaleString("en-US",{maximumFractionDigits:2});
const usd = value => "$"+price(value);
// Match Python round(value, 2) in the six-play Desk. Decimal ties that are
// exactly representable in a binary float are odd eighths. JS toFixed rounds
// them away from zero, while the Desk rounds to the even cent.
const cents = value => Math.round(Number(value.toFixed(2))*100)-(value*8%4===1?1:0);
const fail = message => { throw new Error(message); };
const barsError = "The latest chart needs valid, ordered five-minute candles.";
const positive = value => Number.isFinite(value) && value>0;

// US regular hours begin on a quarter-hour in both EST and EDT. Timestamp
// buckets prevent a partial 15m bar, session break or missing 5m bar from
// borrowing minutes from the next interval.
function structure(bars){
  if(!Array.isArray(bars)||!bars.length)fail(barsError);
  const groups = new Map();
  let last = -Infinity;
  for(const b of bars){
    const t = typeof b?.time==="string" ? Date.parse(b.time) : NaN;
    if(!Number.isFinite(t)||t%(5*MINUTE)||t<=last||
       ![b.open,b.high,b.low,b.close].every(positive)||b.high>1e6||
       b.low>Math.min(b.open,b.close)||b.high<Math.max(b.open,b.close))fail(barsError);
    last=t;
    const k=Math.floor(t/(15*MINUTE));
    if(!groups.has(k))groups.set(k,[]);
    groups.get(k).push(b);
  }
  const frames=[];
  for(const group of groups.values()){
    if(group.length===3)frames.push({
      high:Math.max(...group.map(b=>b.high)),low:Math.min(...group.map(b=>b.low)),close:group[2].close
    });
  }
  if(frames.length<24)fail("The planner needs 24 complete 15-minute candles. This chart has "+frames.length+".");
  const recent=frames.slice(-24);
  const low=Math.min(...recent.map(b=>b.low)),high=Math.max(...recent.map(b=>b.high));
  const atr=recent.slice(-14).reduce((sum,b,i)=>{
    const prev=recent[9+i].close;
    return sum + Math.max(b.high-b.low,Math.abs(b.high-prev),Math.abs(b.low-prev));
  },0)/14;
  if(high-low<0.01999999||atr<0.005)fail("The recent range is too narrow to model in cents.");
  return {low,high,atr:Number(atr.toFixed(4)),close:bars.at(-1).close};
}
function calc(frame,settings=defaults,minimum=1.5){
  const {budget,multiplier,step,capture,buffer,entries}=settings;
  const {low,high,atr,close}=frame;
  const valid=(x,min,max,factor=1)=>Number.isFinite(x)&&x>=min&&x<=max&&Math.abs(x*factor-Math.round(x*factor))<1e-6;
  if(![low,high,atr,close].every(positive)||high<=low||Math.max(high,atr,close)>1e6)fail(barsError);
  if(!valid(budget,.01,1000000,100))fail("Enter a risk budget of $0.01 to $1,000,000 with at most two decimals.");
  if(!valid(multiplier,.001,10000,1000))fail("Use $0.001 to $10,000 per point per unit, with at most three decimals.");
  if(![1,.01].includes(step))fail("Choose whole or fractional units.");
  if(!valid(capture,5,125))fail("Set target capture between 5% and 125% in whole percentages.");
  if(!valid(buffer,0,3,100))fail("Use a stop buffer of 0 to 3 ATR with at most two decimals.");
  if(!Array.isArray(entries)||entries.length!==4||entries.some((n,i)=>!valid(n,1,99)||(i&&n<=entries[i-1])))
    fail("Use four increasing entry percentages from 1 to 99.");
  if(!valid(minimum,.5,10,100))fail("Check the reward/risk minimum in Compare plays.");
  const scale=Math.round(1/step),point=Math.round(multiplier*1000);
  const allocation=cents(budget)*1000*scale;
  const rows=[],skipped=[];
  for(const sign of [1,-1]){
    const side=sign===1?"Long":"Short",base=sign===1?low:high;
    for(const pct of [...entries,0]){
      const id=side[0]+(pct||"R");
      const entry=cents(base+sign*(high-low)*(pct/100));
      const stop=cents(base-sign*atr*(pct?buffer:Math.max(buffer,.25)));
      const target=cents(base+sign*(pct?(high-low)*(capture/100):2*atr));
      const distance=sign*(entry-stop),reward=sign*(target-entry);
      if(Math.min(entry,stop,target,distance,reward)<=0){
        skipped.push(id);continue;
      }
      // Budget, stop distance, and point value use integer minor units. Round
      // down to the selected size increment, never up to meet a minimum.
      const ticks=Math.floor(allocation/(distance*point));
      const units=ticks/scale;
      const loss=ticks*distance*point/(100000*scale);
      const gain=ticks*reward*point/(100000*scale);
      rows.push({id,side,pct,entry:entry/100,stop:stop/100,target:target/100,
        rr:reward/distance,meets:reward*100>=distance*Math.round(minimum*100),
        units,loss,gain,perUnit:distance*point/100000});
    }
  }
  return {rows,skipped};
}
if(typeof module!=="undefined"&&module.exports){
  module.exports={defaults,structure,calc};return;
}

const instances=new WeakMap();
const closeTime=new Intl.DateTimeFormat("en-US",{timeZone:"America/New_York",month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
const number=(key,label,value,min,max,step)=>`<label>${label}<input required type="number" name="${key}" value="${value}" min="${min}" max="${max}" step="${step}" inputmode="${step===1?"numeric":"decimal"}"></label>`;
const controls=`<details class="rp panel">
  <summary><span class="rp-title"><svg class="icon" aria-hidden="true"><use href="#scale"/></svg>Advanced planner</span><span class="rp-teaser"></span></summary>
  <div class="rp-body">
    <div class="rp-head"><div><strong class="rp-symbol"></strong><span class="rp-time"></span></div>
      <span class="rp-status" role="status"></span></div>
    <div class="rp-stats"></div>
    <details class="rp-settings"><summary>Adjust risk, entries and exits</summary>
      <form autocomplete="off">
        ${number("budget","Risk per play ($)",50,.01,1000000,.01)}
        ${number("multiplier","$/point per unit",1,.001,10000,.001)}
        <label>Unit size<select name="step"><option value="1">Whole</option><option value=".01">0.01 units</option></select></label>
        ${number("buffer","Stop buffer (ATR)",.5,0,3,.01)}
        ${number("capture","Target capture (%)",90,5,125,1)}
        <fieldset><legend>Entry depths (%)</legend>${defaults.entries.map((p,i)=>number("depth"+i,`<span class="rp-sr">Depth ${i+1} (%)</span>`,p,1,99,1)).join("")}</fieldset>
        <button type="reset">Reset</button>
      </form>
      <p>Changes update this planner immediately. Set the minimum R/R on the Desk under Compare plays. All amounts here are in US dollars.</p>
    </details>
    <p class="rp-error" role="alert" hidden></p>
    <div class="rp-plan">
      <div class="rp-tools">
        <div class="rp-filters" role="group" aria-label="Filter advanced plays">
          <button type="button" data-rp-show="all">All</button>
          <button type="button" data-rp-show="Long">Long</button>
          <button type="button" data-rp-show="Short">Short</button>
          <button type="button" data-rp-show="matches"></button>
        </div>
        <div class="rp-key"><span class="rp-dash">Close</span><span class="rp-entry">Entry</span><span class="rp-loss">Risk</span><span class="rp-gain">Reward</span></div>
      </div>
      <div class="rp-header rp-grid"><span>Play</span><span class="rp-scale"></span>
        <span class="rp-level">Entry</span><span class="rp-level">Stop</span><span class="rp-level">Target</span>
        <span>R/R</span><span>Units</span></div>
      <div class="rp-rows"></div>
      <p class="rp-warning" hidden></p>
      <p class="rp-note">Select a row to inspect its levels and dollar estimates. Each play uses its own risk budget.</p>
    </div>
    <details class="rp-help"><summary>How the planner works</summary>
      <p>These estimates use 24 complete 15-minute candles built from the chart. Average true range (ATR) averages the last 14 true ranges, including gaps from the previous close. The blue line shows the latest completed five-minute close.</p>
      <p>Long entries measure up from the range low. Short entries measure down from the high. A 90% target spans 90% of the full range from the same starting edge. Stops sit beyond that edge by the chosen ATR buffer.</p>
      <p>Reversal plays start at the low or high and target a move of 2 ATR. Their stops use at least 0.25 ATR. The R/R filter checks target distance divided by stop distance before rounding. It does not verify a trading signal or predict the likelihood of a gain.</p>
      <p>Units equal risk budget divided by estimated loss per unit, rounded down. For regular US shares the point value is $1 per share. A zero means the selected increment exceeds the budget. Actual losses can exceed this estimate due to gaps, costs and slippage. No buying power, borrowing limits or portfolio exposure checks are included.</p>
    </details>
  </div>
</details>`;

function band(r,x,ref){
  const e=x(r.entry),s=x(r.stop),t=x(r.target);
  return `<svg class="rp-band" viewBox="0 0 1000 34" preserveAspectRatio="none" aria-hidden="true">
    <rect x="${Math.min(e,s)}" y="9" width="${Math.abs(e-s)}" height="16" class="rp-loss"/>
    <rect x="${Math.min(e,t)}" y="9" width="${Math.abs(e-t)}" height="16" class="rp-gain"/>
    <path d="M${s},6v22" class="rp-loss"/><path d="M${t},6v22" class="rp-gain"/>
    <path d="M${ref},0v34" class="rp-baseline"/><path d="M${e},4v26" class="rp-entry"/></svg>`;
}
function row(r,x,ref,open){
  const label=r.side+" "+(r.pct?r.pct+"%":"reversal");
  const status=r.meets?"meets R/R filter":"below R/R filter";
  const details=[["Entry",usd(r.entry)],["Stop",usd(r.stop)],["Target",usd(r.target)],
    ["Risk per unit",r.perUnit<.01?"<$0.01":usd(r.perUnit)],["Loss at stop",usd(r.loss)],["Gain at target",usd(r.gain)]];
  return `<div class="rp-row">
    <button type="button" class="rp-grid" data-rp-id="${r.id}" aria-expanded="${open}"
      aria-label="${label}, entry ${price(r.entry)}, stop ${price(r.stop)}, target ${price(r.target)}, ${price(r.rr)} R, ${status}, ${qty(r.units)} units">
      <span class="rp-side rp-${r.side}">${r.side[0]} ${r.pct?r.pct+"%":"Rev"}</span>
      ${band(r,x,ref)}
      <span class="rp-level">${price(r.entry)}</span><span class="rp-level">${price(r.stop)}</span><span class="rp-level">${price(r.target)}</span>
      <strong class="${r.meets?"rp-pass":""}">${price(r.rr)}</strong><span>${qty(r.units)}</span>
    </button>
    <div class="rp-inspect" ${open?"":"hidden"}>
      <div><b>${label}</b> · ${status}${r.units?"":" · Risk budget too small for one increment"}</div>
      ${details.map(([k,v])=>`<span>${k}<b>${v}</b></span>`).join("")}
    </div>
  </div>`;
}
function build(root){
  root.innerHTML=controls;
  const find=sel=>root.querySelector(sel),form=find("form"),fields=form.elements;
  const panel=find(".rp"),rows=find(".rp-rows");
  let study,minimum,frame,problem,filter="all",expanded=new Set();
  const numberOf=key=>fields.namedItem(key).valueAsNumber;
  function inputs(){
    return {budget:numberOf("budget"),multiplier:numberOf("multiplier"),step:Number(fields.namedItem("step").value),
      capture:numberOf("capture"),buffer:numberOf("buffer"),entries:defaults.entries.map((_,i)=>numberOf("depth"+i))};
  }
  function update(){
    const money=inputs(),error=find(".rp-error"),chart=find(".rp-plan");
    const teaser=find(".rp-teaser"),status=find(".rp-status");
    error.hidden=true;
    let all;
    try{
      if(problem)fail(problem);
      all=calc(frame,money,minimum);
    }catch(e){
      error.textContent=e.message;error.hidden=false;
      chart.hidden=true;rows.replaceChildren();
      status.textContent="";
      teaser.textContent=problem?"Limited history":"Check inputs";
      return;
    }
    const focus=rows.contains(document.activeElement)?document.activeElement.dataset.rpId:null;
    chart.hidden=false;
    const passed=all.rows.filter(r=>r.meets).length;
    teaser.textContent=all.rows.length+" plays · "+usd(money.budget)+" budget each";
    status.textContent=`${passed} of ${all.rows.length} meet ${minimum}R`;
    for(const b of find(".rp-filters").children){
      b.setAttribute("aria-pressed",String(b.dataset.rpShow===filter));
      if(b.dataset.rpShow==="matches")b.textContent="≥ "+minimum+"R";
    }
    const warning=find(".rp-warning");
    const skipped=all.skipped.map(id=>id[0]+" "+(id[1]==="R"?"Rev":id.slice(1)+"%"));
    warning.hidden=!skipped.length;
    warning.textContent=skipped.length?`Omitted ${skipped.join(", ")}. Check that prices are positive, stops are distinct and targets lie beyond the entries.`:"";
    const list=all.rows.filter(r=>filter==="all"||r.side===filter||(filter==="matches"&&r.meets));
    find(".rp-header").hidden=!list.length;
    const prices=[frame.close,...all.rows.flatMap(r=>[r.stop,r.target])];
    const low=Math.min(...prices),high=Math.max(...prices);
    const x=p=>10+980*(p-low)/(high-low||1);
    find(".rp-scale").innerHTML=`<span>${price(low)}</span><span>${price(high)}</span>`;
    rows.innerHTML=list.map(r=>row(r,x,x(frame.close),expanded.has(r.id))).join("")||
      '<p class="rp-note">No plays meet this filter. Try All or adjust the settings.</p>';
    if(focus)rows.querySelector('[data-rp-id="'+focus+'"]')?.focus({preventScroll:true});
  }
  panel.addEventListener("click",e=>{
    const btn=e.target.closest("button");
    if(!btn)return;
    const key=btn.dataset.rpId,view=btn.dataset.rpShow;
    if(view){filter=view;update()}
    if(key){
      if(expanded.has(key))expanded.delete(key);else expanded.add(key);
      btn.setAttribute("aria-expanded",String(expanded.has(key)));
      btn.nextElementSibling.hidden=!expanded.has(key);
    }
  });
  form.addEventListener("input",update);
  form.addEventListener("submit",e=>{e.preventDefault();update()});
  function reset(){
    filter="all";expanded.clear();
    for(const el of form.querySelectorAll("input"))el.value=el.defaultValue;
    fields.namedItem("step").selectedIndex=0;
  }
  form.addEventListener("reset",e=>{e.preventDefault();reset();update()});
  return (data,rr)=>{
    if(study&&study.symbol!==data.symbol)reset();
    study=data;minimum=rr;
    find(".rp-symbol").textContent=data.symbol+(data.synthetic?" · Sample":"");
    const stamp=new Date(data.asof);
    find(".rp-time").textContent=Number.isFinite(+stamp)?" · "+closeTime.format(stamp)+" ET":"";
    problem="";
    try{frame=structure(data.bars)}catch(e){problem=e.message;frame=null}
    find(".rp-stats").innerHTML=frame?[["Low",frame.low],["High",frame.high],["15m ATR",frame.atr],["5m close",frame.close]]
      .map(([name,value])=>`<span>${name}<b>${usd(value)}</b></span>`).join(""):"";
    update();
  };
}
function mount(root,research,rr=1.5){
  if(!root||!research)return;
  if(!instances.has(root)||!root.querySelector(".rp"))instances.set(root,build(root));
  instances.get(root)(research,rr);
}
window.SwingPlanner=Object.freeze({mount});
})();
;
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
;
/* Session-local paper replays. Only completed 5m candles enter this model. */
((global) => {
"use strict";
const defaults=Object.freeze({stop:1,target:1.5,slip:2});
const rules=[
  ["Opening range","Close crosses above the first 30-minute high or below the low. The previous close must be inside that boundary."],
  ["VWAP cross","Close crosses the session volume-weighted average of high, low and close. Each bar contributes its total volume."],
  ["Trend pullback","With the 8-bar EMA above the 21-bar EMA, price recovers the fast average from below. Reverse the test for shorts. Wait for 21 bars."],
  ["Range rejection","Price sweeps one end of the previous six-bar range and closes back inside. Fade the sweep. Skip bars that sweep both ends."]
];
const zone="America/New_York", step=300000;
const clock=new Intl.DateTimeFormat("en-US",{timeZone:zone,hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
const date=new Intl.DateTimeFormat("en-US",{timeZone:zone,month:"short",day:"numeric",year:"numeric"});
const round=x=>Math.round(x*1e8)/1e8;

function groupSessions(bars){
  if(!Array.isArray(bars)||!bars.length||bars.length>156)throw Error("Need one or two sessions of five-minute bars.");
  const sessions=[];
  let prev;
  for(const b of bars){
    const t=Date.parse(b?.time);
    if(!Number.isSafeInteger(t)||t%step||![b.open,b.high,b.low,b.close,b.volume].every(Number.isFinite)
        ||b.low<=0||b.volume<0||b.low>Math.min(b.open,b.close)||b.high<Math.max(b.open,b.close))
      throw Error("Check the five-minute prices, volume and timestamps.");
    const et=clock.format(t),[hour,minute]=et.split(":").map(Number);
    if(hour*60+minute<570||hour>=16||t<=prev)
      throw Error("Supply regular-session bars in chronological order.");
    if(et==="09:30"){
      if(sessions.length===2)throw Error("Select the last two sessions only.");
      sessions.push({label:date.format(t),rows:[]});
    }else if(t-prev!==step)throw Error("A session must start at 09:30 ET and have no missing five-minute bars.");
    sessions.at(-1).rows.push({time:et,end:clock.format(t+step),o:b.open,h:b.high,l:b.low,c:b.close,v:b.volume});
    prev=t;
  }
  return sessions;
}

// Indicators reset each session. Signals use only the current close and earlier data.
function prepare(rows){
  let notional=0,volume=0,fast=rows[0].o,slow=fast;
  return rows.map((b,i)=>{
    const prior=rows[i-1];
    notional+=b.v*(b.h+b.l+b.c)/3;
    volume+=b.v;
    const vwap=volume?notional/volume:null;
    fast=i===0?b.c:fast+(b.c-fast)*2/9;
    slow=i===0?b.c:slow+(b.c-slow)*2/22;
    const signals=[0,0,0,0];
    const close=prior?.c??b.o;
    const tr=Math.max(b.h-b.l,Math.abs(b.h-close),Math.abs(b.l-close));
    let atr=0;
    if(i>=6){
      const last=rows.slice(i-6,i),hi=Math.max(...last.map(x=>x.h)),lo=Math.min(...last.map(x=>x.l));
      atr=(last.slice(1).reduce((sum,x)=>sum+x.tr,0)+tr)/6;
      const first=rows.slice(0,6),top=Math.max(...first.map(x=>x.h)),bottom=Math.min(...first.map(x=>x.l));
      if(b.v&&atr>0){
        if(close<=top&&b.c>top)signals[0]=1;
        else if(close>=bottom&&b.c<bottom)signals[0]=-1;
        if(prior.vwap!=null){
          if(close<=prior.vwap&&b.c>vwap)signals[1]=1;
          else if(close>=prior.vwap&&b.c<vwap)signals[1]=-1;
        }
        if(i>=20){
          if(fast>slow&&close<=prior.fast&&b.c>fast)signals[2]=1;
          else if(fast<slow&&close>=prior.fast&&b.c<fast)signals[2]=-1;
        }
        if(b.c>=lo&&b.c<=hi){
          if(b.l<lo&&b.h<=hi)signals[3]=1;
          else if(b.h>hi&&b.l>=lo)signals[3]=-1;
        }
      }
    }
    // Keep the input private to this session and leave original research bars untouched.
    Object.assign(b,{tr,vwap,fast});
    return {...b,atr,signals};
  });
}

function metrics(trades){
  let net=0,peak=0,dd=0,wins=0;
  const path=[0];
  for(const t of trades){
    net=round(net+t.r);
    if(t.r>0)wins++;
    peak=Math.max(peak,net);
    dd=Math.max(dd,peak-net);
    path.push(net);
  }
  const n=trades.length;
  return {n,wins,net:n?net:null,mean:n?net/n:null,dd:n?round(dd):null,path};
}

function simulate(rows,rule,cfg){
  const trades=[];
  let pos=null,incomplete=0;
  for(let i=1;i<rows.length;i++){
    const b=rows[i],signal=rows[i-1],side=signal.signals[rule];
    // A signal becomes tradable at the next open. No same-close fills.
    if(!pos&&side){
      const risk=cfg.stop*signal.atr;
      const stop=b.o-side*risk,goal=b.o+side*risk*cfg.target;
      if(risk>0&&stop>0&&goal>0)pos={side,risk,stop,goal,entry:b.o,time:b.time,index:i};
    }
    if(!pos)continue;
    // An empty bar cannot fill an order. Discard this unresolved attempt instead
    // of peeking at later volume or assuming a fill at a stale price.
    if(!b.v){pos=null;incomplete++;continue}
    const p=pos,d=p.side;
    const adverse=d>0?b.l:b.h,favorable=d>0?b.h:b.l;
    let fill,why;
    if(d*(b.o-p.stop)<=0){fill=b.o;why="Stop gap"}
    else if(d*(b.o-p.goal)>=0){fill=p.goal;why="Target"}
    else if(d*(adverse-p.stop)<=0){fill=p.stop;why=d*(favorable-p.goal)>=0?"Both · stop first":"Stop"}
    else if(d*(favorable-p.goal)>=0){fill=p.goal;why="Target"}
    else if(i-p.index>=11||b.end==="16:00"){fill=b.c;why=b.end==="16:00"?"Close":"60 min"}
    else continue;
    // Execution drag is charged per side against the reference fills. A gap
    // through a stop can lose more than 1R even before applying costs.
    const drag=(p.entry+fill)*cfg.slip/10000;
    const r=round((d*(fill-p.entry)-drag)/p.risk);
    trades.push({...p,exitBar:b.time,exit:fill,r,why});
    pos=null;
  }
  return {trades,...metrics(trades),unresolved:incomplete+Number(Boolean(pos))};
}

function settings(raw){
  const cfg={...defaults,...raw};
  for(const [name,lo,hi] of [["stop",.25,5],["target",.25,8],["slip",0,50]]){
    if(!Number.isFinite(cfg[name])||cfg[name]<lo||cfg[name]>hi)throw Error("Check the stop, target and slippage limits.");
  }
  return cfg;
}

function compare(bars,raw=defaults){
  const cfg=settings(raw),sessions=groupSessions(bars);
  if(sessions.length!==2)throw Error("Two sessions are needed for an earlier and later comparison.");
  const [earlier,latest]=sessions.map(s=>prepare(s.rows));
  const rows=rules.map(([title,about],j)=>{
    const base=simulate(earlier,j,cfg),fixed=simulate(latest,j,cfg);
    const variants=[];
    for(const ds of [0,-.1,.1])for(const dt of [0,-.1,.1]){
      const spec={...cfg,stop:round(cfg.stop*(1+ds)),target:round(cfg.target*(1+dt))};
      const test=ds===0&&dt===0?base:simulate(earlier,j,spec);
      variants.push({spec,n:test.n,net:test.net,dd:test.dd});
    }
    // Select before scoring the following session. Baseline wins exact ties.
    let chosen=variants[0];
    if(base.n>=5){
      for(const candidate of variants){
        if(candidate.n>=5&&candidate.net>0&&candidate.net>chosen.net)chosen=candidate;
      }
    }
    const changed=chosen!==variants[0];
    const tuned=changed?simulate(latest,j,chosen.spec):fixed;
    return {title,about,base,fixed,variants,changed,chosen,tuned};
  });
  return {labels:sessions.map(s=>s.label),counts:sessions.map(s=>s.rows.length),cfg,rows};
}

const num=(n,places=2)=>Number(n.toFixed(places)).toString();
const rText=n=>n==null?"—":(n>0?"+":"")+n.toFixed(2)+"R";
const tone=n=>n==null||n===0?"":n>0?"good":"bad";
const price=p=>p.toFixed(p<1?4:2);
const formatSpec=s=>num(s.stop,4)+" ATR · "+num(s.target,4)+"R";
const roots=new WeakMap();

function lineChart(run){
  if(!run.n)return "";
  const min=Math.min(...run.path),span=Math.max(...run.path)-min||1;
  const y=r=>62-55*(r-min)/span;
  const points=run.path.map((r,i)=>[5+i*290/run.n,y(r)].join(",")).join(" ");
  const color=run.net>=0?"#70edc5":"#ff938b";
  return `<svg viewBox="0 0 300 69" role="img" aria-label="Cumulative closed trade results starting at zero. ${run.path.map(x=>rText(x)).join(", ")}">
    <path d="M5 ${y(0)}H295" stroke="#526c84" stroke-dasharray="3 4"/>
    <polyline points="${points}" stroke="${color}" stroke-width="2" stroke-linejoin="round" fill="none"/>
    <circle cx="295" cy="${y(run.net)}" r="3" fill="${color}"/></svg>`;
}
function ledger(run){
  if(!run.n)return '<p class="paperx-note">No closed trades in this window.</p>';
  return `<div class="scroll" tabindex="0" role="region" aria-label="Latest session paper trades">
    <table><thead><tr><th>Entry ET</th><th>Side</th><th>Entry</th><th>Stop</th><th>Target</th><th>Exit bar ET</th><th>Exit</th><th>Reason</th><th>Net</th></tr></thead><tbody>${run.trades.map(t=>
    `<tr><td>${t.time}</td><td>${t.side===1?"Long":"Short"}</td><td>${price(t.entry)}</td><td>${price(t.stop)}</td><td>${price(t.goal)}</td><td>${t.exitBar}</td><td>${price(t.exit)}</td><td>${t.why}</td><td class="${tone(t.r)}">${rText(t.r)}</td></tr>`).join("")}</tbody></table></div>`;
}
function inspect(state){
  const {model,index,adaptive}=state,row=model.rows[index],run=adaptive?row.tuned:row.fixed;
  const note=!adaptive?"Using your fixed settings.":row.changed?"Prior session adjustment applied.":row.base.n<5?"Fewer than five prior trades. Original settings retained.":"No eligible adjustment improved the earlier result.";
  state.detail.innerHTML=`<div class="paperx-spot"><div>
    <h3>${row.title}</h3><p>${row.about}</p>
    <p class="paperx-spec">${formatSpec(adaptive?row.chosen.spec:model.cfg)} · ${num(model.cfg.slip)} bp per side</p>
    <p>${note}</p></div><div class="paperx-line">
    <small>Latest cumulative R · ${run.n} closed</small>${lineChart(run)}
    <div>Mean ${rText(run.mean)} · Drawdown ${run.dd==null?"—":run.dd.toFixed(2)+"R"}</div>
    </div></div>
    <details ${state.logOpen?"open":""}><summary>Latest trades · ${run.n} closed · ${run.unresolved} excluded</summary>${ledger(run)}</details>
    <details ${state.gridOpen?"open":""}><summary>Earlier session · 9 stop and target tests</summary>
    <p>Each trial changes the stop and target by up to 10%. Both the original rule and its replacement need five closed trades. A replacement must earn a positive net R and beat the original. Settings freeze before testing the latest session.</p>
    <div class="scroll" tabindex="0" role="region" aria-label="Earlier session parameter tests"><table><thead><tr><th>Trial</th><th>Stop × ATR</th><th>Target R</th><th>Trades</th><th>Net</th></tr></thead>
    <tbody>${row.variants.map((v,i)=>`<tr><td>${i===0?"Base":i+1}${v===row.chosen&&adaptive?" ✓":""}</td><td>${num(v.spec.stop,4)}</td><td>${num(v.spec.target,4)}</td><td>${v.n}</td><td class="${tone(v.net)}">${rText(v.net)}</td></tr>`).join("")}</tbody></table></div>
    <p>Earlier results exclude ${row.base.unresolved} unresolved baseline trade(s). The check marks the settings used for the next session in adaptive mode.</p></details>`;
  const [log,grid]=state.detail.querySelectorAll("details");
  log.ontoggle=()=>{if(log.isConnected)state.logOpen=log.open};
  grid.ontoggle=()=>{if(grid.isConnected)state.gridOpen=grid.open};
}

function paint(state){
  const {model,adaptive}=state;
  const {labels,counts,rows}=model;
  state.caption.textContent=(state.synthetic?"Synthetic · ":"")+labels[0]+" → "+labels[1]+" ET · "+counts.join(" + ")+" five-minute bars";
  state.status.textContent=counts[1]<8?"Waiting for enough completed bars in the latest session.":"Two sessions are a small sample. Repeat comparisons are exploratory. No forecast or orders.";
  state.output.hidden=false;
  state.mode.querySelectorAll("button").forEach((b,i)=>b.setAttribute("aria-pressed",String(i===Number(adaptive))));
  state.board.innerHTML=rows.map((row,i)=>{
    const prior=adaptive?row.chosen:row.base,next=adaptive?row.tuned:row.fixed;
    return `<button type="button" aria-pressed="${i===state.index}" data-rule="${i}"><span>${row.title}<small>${adaptive&&row.changed?"Adjusted":"Fixed"} · ${formatSpec(adaptive?row.chosen.spec:model.cfg)}</small></span>
      <span class="${tone(prior.net)}"><small>Earlier</small>${rText(prior.net)}</span><span class="${tone(next.net)}"><small>Latest</small>${rText(next.net)}</span>
      <span><small>Wins / closed</small>${next.n?next.wins+" / "+next.n:"—"}</span></button>`;
  }).join("");
  inspect(state);
}

function refresh(state){
  try{state.model=compare(state.bars,state.cfg);paint(state)}
  catch(err){
    state.output.hidden=true;
    state.caption.textContent="Replay unavailable";
    state.status.textContent=err.message;
    state.model=null;
    state.board.replaceChildren();state.detail.replaceChildren();
  }
}

function mount(root,research){
  if(!root)return;
  let state=roots.get(root);
  if(!state||!root.contains(state.output)){
    root.innerHTML=`<details class="panel paperx-lab"><summary><strong>Paper lab</strong><span>4 strategies</span></summary>
      <div class="paperx-content"><p class="paperx-date"></p>
        <form class="paperx-controls">
          <label>Stop × ATR<input type="number" name="stop" min=".25" max="5" step=".05" required value="1" inputmode="decimal"></label>
          <label>Target (R)<input type="number" name="target" min=".25" max="8" step=".05" required value="1.5" inputmode="decimal"></label>
          <label>Slip / side (bp)<input type="number" name="slip" min="0" max="50" step=".1" required value="2" inputmode="decimal"></label>
          <button type="submit">Run replay</button>
        </form>
        <p class="paperx-status" role="status"></p>
        <div class="paperx-output">
          <div class="paperx-toolbar"><strong>Session comparison</strong><div class="seg" role="group" aria-label="Parameter selection">
            <button type="button" aria-pressed="false">Fixed</button><button type="button" aria-pressed="true">Adaptive</button>
          </div></div>
          <div class="paperx-board"></div>
          <div class="paperx-detail"></div>
          <details><summary>How replay works</summary>
            <p>Each rule runs independently across both chart sessions. In adaptive mode, the earlier session alone sets the next session’s parameters. The earlier result includes the benefit of this selection. Switch to Fixed to benchmark the same controls on both days. Neither mode stores results.</p>
            <p>Signals use closed five-minute bars from the current day after 30 minutes of history. Enter at the next open. The stop uses the last six bars’ average true range. One R equals that initial price risk. Target distance equals R times the target setting. Two basis points of slippage means 0.02% per fill. Gains and losses include both sides’ slippage. Commissions, spread, financing and borrow fees are excluded.</p>
            <p>Allow one position per strategy. Exit on the stop, target, after 12 bars or by 16:00 ET. Gaps through stops use the open. Favorable gaps use the target. If both levels are touched in a bar, the stop takes priority after the open. No positions carry overnight. Exclude attempts on zero-volume bars and unfinished trades at the end of a partial or shortened session. The table shows reference prices before slippage and bar start times. Drawdown uses closed trades only.</p>
            <p>Results rerun on updated chart data while you use the app. The latest session may still be forming. A few trades or selected settings cannot establish a reliable edge. Simulated fills may differ substantially from actual execution.</p>
          </details>
        </div>
      </div></details>`;
    const get=s=>root.querySelector(s);
    state={cfg:defaults,index:0,adaptive:true,board:get(".paperx-board"),detail:get(".paperx-detail"),caption:get(".paperx-date"),status:get(".paperx-status"),mode:get(".paperx-toolbar .seg"),output:get(".paperx-output")};
    roots.set(root,state);
    get(".paperx-controls").onsubmit=e=>{
      e.preventDefault();
      const inputs=new FormData(e.currentTarget);
      state.cfg=settings(Object.fromEntries([...inputs].map(([k,v])=>[k,Number(v)])));
      refresh(state);
    };
    state.mode.querySelectorAll("button").forEach((b,i)=>b.onclick=()=>{
      if(!state.model)return;
      state.adaptive=!!i;
      paint(state);
    });
    state.board.onclick=e=>{
      const b=e.target.closest("[data-rule]");
      if(!b||!state.model)return;
      state.index=+b.dataset.rule;
      [...state.board.children].forEach(x=>x.setAttribute("aria-pressed",String(x===b)));
      inspect(state);
    };
  }
  state.synthetic=research?.synthetic===true;
  state.bars=research?.bars;
  refresh(state);
}

if(typeof module!=="undefined"&&module.exports)module.exports={compare,simulate,groupSessions,prepare,settings,metrics};
else global.SwingPaper={mount};
})(typeof window==="undefined"?globalThis:window);
;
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
;
/* One library per mounted Desk. Practice bookmarks never leave this page. */
(() => {
  "use strict";
  const views = new WeakMap();
  const valid = /^[A-Z][A-Z0-9]{0,6}([.-][A-Z])?$/;
  const money = n => "$"+Number(n).toFixed(2);
  const stamp = n => new Date(n*1000).toLocaleString([], {
    timeZone:"America/New_York",month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit"
  })+" ET";
  function node(tag,cls,text) {
    const item=document.createElement(tag);
    if(cls)item.className=cls;
    if(text!=null)item.textContent=text;
    return item;
  }
  function button(label,run,cls="",title="") {
    const b=node("button",cls,label);
    b.type="button";
    if(title){b.title=title;b.setAttribute("aria-label",title)}
    b.onclick=run;
    return b;
  }
  const clean = () => ({watch:[],plays:[],scope:""});
  const asof = r => Math.floor(Date.parse(r.asof)/1000);

  class Library {
    constructor(root){
      this.root=root;
      root.classList.add("swing-library","panel");
      this.sequence=0;
      this.counter=0;
      this.identity=null;
      this.list=clean();
      this.ready=false;
      this.loading=false;
      this.tab="watch";
      this.message="";
      this.draft="";
      this.page=0;
      this.clearPrivate=()=>{
        if(!this.cloud)return;
        this.abort();
        this.ready=false;
        this.list=clean();
        this.message=this.draft="";
        this.root.replaceChildren();
      };
      this.resume=()=>{
        if(this.cloud&&!document.hidden&&!this.ready&&!this.loading)this.load();
      };
      document.addEventListener("visibilitychange",()=>document.hidden?this.clearPrivate():this.resume());
      window.addEventListener("pagehide",this.clearPrivate);
      window.addEventListener("pageshow",this.resume);
    }
    abort(){
      this.sequence++;
      this.pending?.abort();
      this.loading=false;
    }
    mount(options){
      this.ctx=options;
      const a=options.account;
      const cloud=Boolean(!document.body.hasAttribute("data-preview")&&a?.configured&&a?.signed_in&&a?.active&&a?.email);
      const identity=cloud?(a.test_mode?"test/":"live/")+a.email:"practice";
      if(this.identity!==identity){
        this.abort();
        this.cloud=cloud;
        this.identity=identity;
        this.list=clean();
        this.ready=!cloud;
        this.tab="watch";
        this.page=0;
        this.draft=this.message="";
        this.root.replaceChildren();
        if(cloud&&!document.hidden){this.load();return}
      }
      if(!document.hidden||!this.cloud)this.draw();
    }
    async load(action="",body){
      if(this.loading||!this.cloud)return;
      const seq=++this.sequence;
      this.loading=true;this.message="";
      this.pending=new AbortController();
      this.draw();
      try {
        const options={cache:"no-store",credentials:"same-origin",redirect:"error",signal:this.pending.signal};
        if(action)Object.assign(options,{method:"POST",body:JSON.stringify(body),
          headers:{"Content-Type":"application/json","X-Swing":"1","X-Library-Scope":this.list.scope}});
        const res=await fetch("/api/library"+(action?"/"+action:""),options);
        if(seq!==this.sequence)return;
        if(res.status===401||res.status===403){
          this.ready=false;this.list=clean();this.draft="";
          throw Error("Sign in with an active membership to open your saved research.");
        }
        const result=await res.json();
        if(seq!==this.sequence)return;
        if(!res.ok)throw Error(typeof result.detail==="string"?result.detail:"Check your selection and try again.");
        if(!Array.isArray(result.watch)||!Array.isArray(result.plays)||!result.scope)throw Error("Please reload the library.");
        this.list=result;this.ready=true;
        this.done(action,body);
      }catch(err){
        if(seq===this.sequence)this.message=err instanceof TypeError?"Could not reach your library. Retry when online.":err.message;
      }finally{
        if(seq===this.sequence){this.loading=false;this.draw()}
      }
    }
    done(action,body){
      if(action==="watch"&&!body.remove){this.draft="";this.message=body.symbol+" is on your watchlist."}
      if(action==="plays"){this.tab="saved";this.page=0;this.message="Selected levels saved for review."}
    }
    change(action,body){
      if(this.loading||!this.ready)return;
      if(this.cloud){this.load(action,body);return}
      this.message="";
      if(action==="watch"){
        if(body.remove)this.list.watch=this.list.watch.filter(x=>x!==body.symbol);
        else if(!this.list.watch.includes(body.symbol)){
          if(this.list.watch.length===30)this.message="Remove a ticker to add another.";
          else this.list.watch.unshift(body.symbol);
        }
      }else if(action==="remove")this.list.plays=this.list.plays.filter(p=>p.id!==body.id);
      else if(action==="plays"){
        const items=body.plays.filter(p=>!this.saved(body,p.play)).map(p=>({
          ...p,id:String(++this.counter),asof:body.asof,symbol:body.symbol,saved_at:Math.floor(Date.now()/1000)
        }));
        if(items.length+this.list.plays.length>60)this.message="Remove a saved play or select fewer. The limit is 60.";
        else this.list.plays.unshift(...items);
      }
      if(!this.message)this.done(action,body);
      this.draw();
    }
    saved(data,id){
      return this.list.plays.some(p=>p.symbol===data.symbol&&p.asof===data.asof&&p.play===id);
    }
    async open(symbol){
      const seq=this.sequence;
      if(symbol==="DEMO"){
        document.getElementById("plot")?.scrollIntoView({block:"center"});
        return;
      }
      try{await this.ctx.lookup(symbol)}
      catch(err){if(seq===this.sequence){this.message=err.message||"Could not load the ticker.";this.draw()}}
    }
    watch(r){
      const box=node("div","sl-watch");
      const form=node("form","sl-form");
      const input=node("input");
      input.placeholder="Add a ticker";
      input.setAttribute("aria-label","Watchlist ticker");
      input.maxLength=9;input.autocomplete="off";input.spellcheck=false;
      input.value=this.draft;input.oninput=()=>{this.draft=input.value};
      const add=node("button","","Add");
      add.type="submit";
      form.append(input,add);
      form.onsubmit=e=>{
        e.preventDefault();
        const symbol=input.value.trim().toUpperCase();
        if(!valid.test(symbol)||(symbol==="DEMO"&&this.cloud)){
          this.message="Enter a US ticker such as SOXL or NVDA.";this.draw();return;
        }
        this.change("watch",{symbol});
      };
      if(r&&!this.list.watch.includes(r.symbol)&&(!r.synthetic||!this.cloud)){
        form.append(button("+ "+r.symbol,()=>this.change("watch",{symbol:r.symbol}),"sl-highlight","Add "+r.symbol+" to watchlist"));
      }
      box.append(form);
      const chips=node("div","sl-chips");
      for(const symbol of this.list.watch){
        const group=node("span",symbol===r?.symbol?"sl-chip sl-current":"sl-chip");
        group.append(button(symbol,()=>this.open(symbol),"","Open "+symbol),
          button("×",()=>this.change("watch",{symbol,remove:true}),"sl-remove","Remove "+symbol+" from watchlist"));
        chips.append(group);
      }
      if(chips.childNodes.length)box.append(chips);
      else box.append(node("p","","Add up to 30 symbols. Choose a ticker to open its chart."));
      return box;
    }
    review(r){
      const box=node("div","sl-review");
      const count=this.list.plays.length;
      if(!count){
        box.append(node("p","","Choose plays in Compare plays, then save the highlighted levels here."));
        return box;
      }
      box.append(node("p","","Compare saved levels with the loaded setup for the same ticker. A price crossing alone cannot verify a fill, stop or profit. No orders are placed."));
      const grid=node("div","sl-grid");
      this.page=Math.max(0,Math.min(this.page,Math.ceil(count/6)-1));
      for(const p of this.list.plays.slice(6*this.page,6*this.page+6)){
        const card=node("article","sl-item");
        const dir=p.play[0]==="L"?"Long":"Short";
        const head=node("div","sl-head");
        head.append(button(p.symbol,()=>this.open(p.symbol),"sl-highlight","Open "+p.symbol),
          node("strong",dir==="Long"?"good":"bad",p.play+" · "+dir),
          button("Remove",()=>{if(window.confirm("Remove "+p.symbol+" "+p.play+" from saved plays?"))this.change("remove",{id:p.id})},"sl-remove"));
        card.append(head,node("p","","Saved "+stamp(p.saved_at)),node("p","","Chart "+stamp(p.asof)));
        const current=r?.symbol===p.symbol?r.plays.find(row=>row.id===p.play):null;
        const levels=node("div","sl-levels");
        const row=(label,values)=>{levels.append(node("span","",label),...values.map(x=>node("span","",x)))};
        row("",["Entry","Stop","Target"]);
        const keys=["entry","stop","target"];
        row("Saved",keys.map(k=>money(p[k])));
        if(current){
          row("Loaded",keys.map(k=>money(current[k])));
          card.append(levels,node("p","",asof(r)<p.asof?"Loaded chart predates the bookmark.":
            keys.every(k=>p[k]===current[k])?"Levels unchanged.":"Setup levels changed. Review the differences."));
        }else card.append(levels,node("p","","Open "+p.symbol+" to compare this play."));
        grid.append(card);
      }
      box.append(grid);
      if(count>6){
        const pagination=node("div","sl-pages");
        const back=button("Previous",()=>{this.page--;this.draw()});
        const next=button("Next",()=>{this.page++;this.draw()});
        back.disabled=this.page===0;next.disabled=this.page+1>=Math.ceil(count/6);
        pagination.append(back,node("span","",(this.page+1)+" / "+Math.ceil(count/6)),next);box.append(pagination);
      }
      return box;
    }
    draw(){
      const r=this.ctx.research;
      const focus=this.root.querySelector("input");
      const editing=focus&&document.activeElement===focus;
      const cursor=editing?focus.selectionStart:0;
      const header=node("div","sl-header");
      for(const [tab,title] of [["watch","Watchlist"],["saved","Saved plays"]]){
        const b=button(title+" · "+(tab==="watch"?this.list.watch.length:this.list.plays.length),()=>{
          this.tab=tab;this.message="";this.draw();
        });
        b.setAttribute("aria-pressed",String(tab===this.tab));header.append(b);
      }
      if(this.cloud)header.append(button(this.ready?"Refresh":"Retry",()=>this.load(),"sl-reload"));
      const enabled=r&&this.ready&&(this.cloud?!r.synthetic:r.synthetic);
      const data=enabled?{symbol:r.symbol,asof:asof(r)}:null;
      const chosen=enabled?r.plays.filter(p=>this.ctx.selected?.has(p.id)):[];
      const plays=chosen.filter(p=>!this.saved(data,p.id)).map(({id,entry,stop,target})=>({play:id,entry,stop,target}));
      const save=button(plays.length?"Save selected · "+plays.length:chosen.length?"Selection saved":"Save selected",
        ()=>this.change("plays",{...data,plays}),"sl-save");
      save.disabled=!plays.length;
      header.append(save);
      const hint=node("p","sl-hint",this.cloud?
        (r?.synthetic?"Member library · Analyze a ticker to save real setups.":"Member library · Saved to your account."):
        "Practice only · Saved in this tab until reload. External charts stay separate from DEMO.");
      const message=node("p","sl-message",this.loading?"Syncing your library…":this.message);
      message.setAttribute("role","status");message.hidden=!message.textContent;
      this.root.replaceChildren(header,hint,message);
      if(this.ready)this.root.append(this.tab==="watch"?this.watch(r):this.review(r));
      if(this.loading)this.root.querySelectorAll("button,input").forEach(b=>b.disabled=true);
      if(editing&&!this.loading){
        const next=this.root.querySelector("input");next?.focus({preventScroll:true});next?.setSelectionRange(cursor,cursor);
      }
    }
  }
  window.SwingLibrary={mount(root,options){
    if(!root)return;
    if(!views.has(root))views.set(root,new Library(root));
    views.get(root).mount(options);
  }};
})();
;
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
;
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

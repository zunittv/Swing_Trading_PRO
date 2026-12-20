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

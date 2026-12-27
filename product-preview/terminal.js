// Presentation only. All chart levels are from one fictional, precomputed sample.
"use strict";
const el=id=>document.getElementById(id),money=x=>"$"+x.toFixed(2);
fetch("/samples/1.5.json").then(r=>r.json()).then(data=>{
  if(data.synthetic!==true||data.symbol!=="DEMO")throw Error();
  const bars=data.bars.slice(-78),steps=data.opening.ladder;
  const y=p=>Math.round(219-(p-127.8)*62);
  const line=bars.map((b,i)=>(8+4*i)+","+y(b.close)).join(" ");
  const modes=["deep-stack","balanced","range-reversal"];
  const params=new URLSearchParams(location.search);
  let selected=Math.max(0,modes.indexOf(params.get("play")));
  const originalStep=steps.findIndex(row=>row[0].toFixed(2)===params.get("open"));
  const slider=el("price"),action=el("share-action"),status=el("share-status"),manual=el("share-url");
  const nativeShare=typeof navigator.share==="function";
  if(nativeShare)action.textContent="Share demo";
  let revision=0;
  function current(){
    return el("modes").children[selected].textContent+" · "+money(steps[slider.value][0])+" open";
  }
  function refresh(){
    revision++;
    el("share-summary").textContent=current();
    status.textContent="";
    manual.hidden=true;
    manual.value="";
  }
  action.onclick=async()=>{
    const before=revision;
    // Build from the origin, never forwarding referral tags, arbitrary parameters or fragments.
    const url=new URL("/",location.origin);
    url.searchParams.set("play",modes[selected]);
    url.searchParams.set("open",steps[slider.value][0].toFixed(2));
    const payload={title:"Swing Score Pro",text:"One chart, multiple plays. Try this fictional example · "+current(),url:url.href};
    status.textContent="";
    manual.hidden=true;
    if(nativeShare){
      try{
        await navigator.share(payload);
        return;
      }catch(error){
        if(error.name==="AbortError"||revision!==before)return;
      }
    }
    try{
      await navigator.clipboard.writeText(url.href);
      if(revision===before)status.textContent="Demo link copied.";
    }catch{
      if(revision!==before)return;
      manual.value=url.href;
      manual.hidden=false;
      manual.focus();
      manual.select();
      status.textContent="Select and copy this link to share the example.";
    }
  };
// Use the same fictional candles already drawn above. No account, storage, or background service.
function demoScanners(bars, plans) {
  const root = document.getElementById('scanner-preview');
  if (!root || !root.querySelector || bars.length < 35) return () => {};
  const box = root.querySelector('.scan-body');
  const node = (parent, tag, value, cls) => {
    const item = document.createElement(tag);
    if (value != null) item.textContent = value;
    if (cls) item.className = cls;
    parent.append(item);
    return item;
  };
  const button = (parent, label, action) => {
    const item = node(parent, 'button', label);
    item.type = 'button';
    item.addEventListener('click', action);
    return item;
  };
  // Arrow keys move within one tab list, including the nested lists.
  function tabs(parent, name, prefix, titles) {
    const row = node(parent, 'div', null, 'scan-tabs');
    row.setAttribute('role', 'tablist');
    row.setAttribute('aria-label', name);
    const panels = titles.map((title, i) => {
      const tab = button(row, title, () => select(i));
      const panel = node(parent, 'div', null, 'scan-panel');
      tab.id = prefix+'-tab-'+i;
      panel.id = prefix+'-view-'+i;
      panel.tabIndex = 0;
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-controls', panel.id);
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      tab.addEventListener('keydown', e => {
        const n = titles.length;
        const next = {ArrowRight:(i+1)%n,ArrowLeft:(i+n-1)%n,Home:0,End:n-1}[e.key];
        if (!Number.isInteger(next)) return;
        e.preventDefault();
        select(next);
        row.children[next].focus();
      });
      return panel;
    });
    function select(current) {
      panels.forEach((panel, i) => {
        panel.hidden = i !== current;
        row.children[i].tabIndex = i === current ? 0 : -1;
        row.children[i].setAttribute('aria-selected', String(i === current));
      });
    }
    select(0);
    return panels;
  }
  const money = x => '$'+x.toFixed(2);
  const signed = (x, n=2) => (x>0?'+':'')+x.toFixed(n);
  const text = (p, message) => node(p, 'p', message);
  const metrics = (parent, rows) => {
    const list = node(parent, 'dl');
    for (const [title, value] of rows) {
      const item = node(list, 'div');
      node(item, 'dt', title);
      node(item, 'dd', value);
    }
    return list;
  };
  const closes = bars.map(bar => bar[3]);
  const end = closes.length-1;
  const ema = (values, n) => {
    const out = [];
    out[n-1] = values.slice(0,n).reduce((a,b)=>a+b, 0)/n;
    for (let i=n; i<values.length; i++) out[i] = out[i-1]+2*(values[i]-out[i-1])/(n+1);
    return out;
  };
  const fast=ema(closes,12), slow=ema(closes,26);
  const macd=slow.map((v,i) => fast[i]-v);
  const signal=Array(25).concat(ema(macd.slice(25),9));
  const gap=signal.map((s,i)=>macd[i]-s);
  const rsi=[];
  let gains=0, losses=0;
  for (let i=1; i<=end; i++) {
    const d=closes[i]-closes[i-1];
    gains=(i>14?gains*13/14:gains)+Math.max(0,d);
    losses=(i>14?losses*13/14:losses)+Math.max(0,-d);
    if (i>=14) rsi[i]=gains+losses===0?50:100*gains/(gains+losses);
  }
  const indices=closes.map((_,i)=>i);
  const crossing=(i,up)=> i>=34 && (up?gap[i-1]<=0 && gap[i]>0:gap[i-1]>=0 && gap[i]<0);
  const [market,desk,study,saved,performance,lab,background] = tabs(box,'Scanners','scan',
    ['Market','Desk plays','MACD + RSI','Saved scans','Performance','MACD Lab','Background scans']);
  const [overlay,builder,replay,alerts] = tabs(lab,'MACD Lab','scan-lab',
    ['Live Overlay','Pattern Builder','Historical Replay','Alerts']);
  const [momentum,pullback,pattern] = tabs(background,'Background scans','scan-bg',
    ['Momentum','Growth Pullback','MACD Pattern']);
  const last=closes[end], open=bars[0][0];
  const low=Math.min(...bars.map(b=>b[2])), high=Math.max(...bars.map(b=>b[1]));
  metrics(market,[['Last close',money(last)],['Session low',money(low)],['Session high',money(high)]]);
  text(market,'DEMO only. These prices come from the fictional five-minute candles above.');
  function showPlans() {
    desk.replaceChildren();
    for (const p of plans()) {
      metrics(desk,[[p.name+' entry',money(p.entry)],['Stop',money(p.stop)],['Target',money(p.target)],
                    ['Gross reward / risk',(Math.abs(p.target-p.entry)/Math.abs(p.entry-p.stop)).toFixed(2)+'×']]);
    }
    text(desk,'Change the setup on the chart above to compare the levels before costs.');
  }
  showPlans();
  metrics(study,[['MACD (12, 26)',signed(macd[end],3)],['Signal (9)',signed(signal[end],3)],['RSI (14)',rsi[end].toFixed(1)]]);
  text(study,'MACD compares two moving averages. The signal smooths MACD. An RSI above 50 means gains outweighed losses over the lookback.');
  const snapshots=[];
  const saveNotice=node(desk,'p');
  saveNotice.setAttribute('role','status');
  function renderSaved() {
    saved.replaceChildren();
    text(saved,snapshots.length?'Your last three examples stay here until you reload.':'Choose Desk plays, then Save example. Your examples stay in this page until you reload.');
    snapshots.forEach(line=>node(saved,'p',line,'scan-record'));
    if (snapshots.length) button(saved,'Clear examples',()=>{snapshots.length=0; renderSaved(); saved.focus()});
  }
  renderSaved();
  function syncPlans() {
    showPlans();
    button(desk,'Save example',()=>{
      const line=plans().map(p=>p.name+' · Entry '+money(p.entry)+' · Stop '+money(p.stop)+' · Target '+money(p.target)).join(' / ');
      const old=snapshots.indexOf(line);
      if (old>=0) snapshots.splice(old,1);
      snapshots.unshift(line);
      snapshots.length=Math.min(3,snapshots.length);
      renderSaved();
      saveNotice.textContent='Saved in Saved scans for this page.';
    });
    saveNotice.textContent='';
    desk.append(saveNotice);
  }
  syncPlans();
  let peak=open, drawdown=0;
  closes.forEach(close=>{peak=Math.max(peak,close); drawdown=Math.min(drawdown,100*(close/peak-1))});
  metrics(performance,[['Open to close',signed(100*(last/open-1))+'%'],['Largest pullback',drawdown.toFixed(2)+'%'],
      ['Up candles',bars.filter(b=>b[3]>b[0]).length+' of '+bars.length]]);
  text(performance,'The pullback uses closing prices after the open. These changes describe the fictional session, without assuming a trade.');
  text(overlay,'Live Overlay uses the final example candle. The chart stays fixed in this demo.');
  function lines(panel,index) {
    const label='MACD '+signed(macd[index],3)+' and signal '+signed(signal[index],3)+' through candle '+(index+1);
    const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg');
    svg.setAttribute('viewBox','0 0 560 88');
    svg.setAttribute('role','img');
    svg.setAttribute('aria-label',label);
    const values=[...macd.slice(33,index+1), ...signal.slice(33,index+1)];
    const bottom=Math.min(0,...values), top=Math.max(0,...values);
    const y=value=>82-(value-bottom)*76/Math.max(.00001,top-bottom);
    function draw(points,stroke,width) {
      const line=document.createElementNS(ns,'polyline');
      line.setAttribute('fill','none');
      line.setAttribute('stroke',stroke);
      line.setAttribute('stroke-width',width);
      line.setAttribute('points',points);
      svg.append(line);
    }
    draw('4,'+y(0)+' 556,'+y(0),'#426076',1);
    for (const [data,color] of [[macd,'#60f1cb'],[signal,'#f3c16e']]) {
      draw(data.slice(33,index+1).map((v,i)=>(4+i*552/(index-33))+','+y(v)).join(' '),color,2.5);
    }
    panel.append(svg);
    const key=node(panel,'div',null,'scan-key');
    node(key,'span','MACD '+signed(macd[index],3));
    node(key,'span','Signal '+signed(signal[index],3));
  }
  lines(overlay,end);
  function chooser(panel,name,options) {
    const field=node(panel,'label',name);
    const select=node(field,'select');
    options.forEach(title=>node(select,'option',title));
    return select;
  }
  const rule=chooser(builder,'MACD',['Above signal','Below signal','Crosses above','Crosses below']);
  const strength=chooser(builder,'RSI',['Any value','At least 50','Below 50']);
  const result=node(builder,'p');
  result.setAttribute('role','status');
  const matches=i=>i>=34 && [gap[i]>0,gap[i]<0,crossing(i,true),crossing(i,false)][rule.selectedIndex]
                  && [true,rsi[i]>=50,rsi[i]<50][strength.selectedIndex];
  function count(test,start) {
    const hits=indices.slice(start).filter(test);
    return hits.length+' of '+(indices.length-start)+' eligible candles matched.'+
      (hits.length?' Last match at candle '+(hits[hits.length-1]+1)+'.':'');
  }
  function evaluate() {
    result.textContent=count(matches,34);
    patternSummary.textContent='Uses Pattern Builder · '+rule.value+' · RSI '+strength.value+'.';
    patternOutput.textContent='';
  }
  const slider=node(node(replay,'label','Replay candle'),'input');
  slider.type='range'; slider.min='35'; slider.max=String(end+1); slider.value=String(end+1);
  const frame=node(replay,'div');
  function replayTo() {
    const i=Number(slider.value)-1;
    frame.replaceChildren();
    const readout='Candle '+(i+1)+' of '+(end+1)+' · Close '+money(closes[i]);
    slider.setAttribute('aria-valuetext',readout);
    text(frame,readout);
    lines(frame,i);
  }
  slider.addEventListener('input',replayTo); replayTo();
  const direction=chooser(alerts,'Alert condition',['Cross above signal','Cross below signal']);
  const alertText=text(alerts,'Test the condition on this sample. No messages are sent.');
  alertText.setAttribute('role','status');
  button(alerts,'Test alert',()=>{alertText.textContent=count(i=>crossing(i,direction.selectedIndex===0),34)+' No messages sent.'});
  direction.onchange=()=>{alertText.textContent='Test the condition on this sample. No messages are sent.'};
  function scan(panel,definition,test,first) {
    const desc=text(panel,definition);
    text(panel,'Runs once on this example. No scan continues in the background.');
    const output=node(panel,'p');
    output.setAttribute('role','status');
    button(panel,'Run example',()=>{output.textContent=count(test,first)});
    return [desc,output];
  }
  scan(momentum,'Find closes above the close three candles earlier with RSI above 50.',i=>closes[i]>closes[i-3] && rsi[i]>50,14);
  scan(pullback,'Find a lower close that still sits above the 26-candle exponential moving average.',i=>closes[i]<closes[i-1] && closes[i]>slow[i],25);
  const [patternSummary,patternOutput]=scan(pattern,'',matches,34);
  rule.onchange=strength.onchange=evaluate; evaluate();
  // Two illustrative fills on the public fictional chart, using integer cents.
  function exitExample() {
    const section=document.getElementById('exit-calculator');
    if (!section) return () => {};
    const body=section.querySelector('.scan-body');
    body.replaceChildren();
    const [auto,manual]=tabs(body,'Exit calculator','exit',['Auto','Manual']);
    const common=node(body,'div',null,'exit-fields');
    body.insertBefore(common,auto);
    const side=plans().length>1 ? chooser(common,'Chart side',['Long','Short']) : null;
    const field=(parent,title,low,high,step)=>{
      const input=node(node(parent,'label',title),'input');
      Object.assign(input,{type:'number',min:low,max:high,step,required:true,
                           inputMode:step===1?'numeric':'decimal'});
      return input;
    };
    const size=field(common,'Shares',4,10000,1);
    size.value=100;
    const split=chooser(common,'First exit',['25%','50%','75%']);
    split.selectedIndex=1;
    const entry=node(body,'p',null,'exit-plan');
    body.insertBefore(entry,auto);
    text(auto,'The first exit is halfway from entry to target. The rest closes at the target.');
    const custom=node(manual,'div',null,'exit-fields');
    const first=field(custom,'First price ($)',0.01,9999.99,0.01);
    const last=field(custom,'Final price ($)',0.01,9999.99,0.01);
    button(custom,'Use chart prices',sync);
    const outputs=[auto,manual].map(panel=>{
      const out=node(panel,'div');
      out.setAttribute('role','status');
      out.setAttribute('aria-atomic','true');
      return out;
    });
    text(body,'Fictional shares · Both exits assumed filled · Before fees and slippage.');
    let start,half,target,direction;
    const amount=cents=>money(cents/100);
    function compute() {
      const shares=size.valueAsNumber;
      const part=Math.round(shares*(split.selectedIndex+1)/4);
      const rest=shares-part;
      [size,first,last].forEach(input=>input.setAttribute('aria-invalid',String(!input.validity.valid)));
      outputs.forEach((out,i)=>{
        out.replaceChildren();
        if (!size.validity.valid) {
          text(out,'Enter 4 to 10,000 whole shares.');
          return;
        }
        if (i && (!first.validity.valid || !last.validity.valid)) {
          text(out,'Enter two prices from $0.01 to $9,999.99 in whole cents.');
          return;
        }
        const a=i ? Math.round(first.valueAsNumber*100) : half;
        const b=i ? Math.round(last.valueAsNumber*100) : target;
        const total=part*a+rest*b;
        const pnl=direction*(total-start*shares);
        const result=metrics(out,[
          ['First · '+part+(part===1?' share':' shares'),amount(a)],['Final · '+rest+(rest===1?' share':' shares'),amount(b)],
          ['Average exit',amount(Math.round(total/shares))],
          ['Gross P/L',(pnl<0?'−':pnl>0?'+':'')+amount(Math.abs(pnl))]
        ]);
        result.lastElementChild.className=pnl<0?'exit-loss':'exit-gain';
      });
    }
    function sync() {
      const play=plans()[side ? side.selectedIndex : 0];
      start=Math.round(play.entry*100);
      target=Math.round(play.target*100);
      half=Math.round((start+target)/2);
      direction=target>start ? 1 : -1;
      first.value=(half/100).toFixed(2);
      last.value=(target/100).toFixed(2);
      entry.textContent=play.name+' · Entry '+amount(start)+' · Target '+amount(target);
      compute();
    }
    for (const input of [size,first,last]) input.addEventListener('input',compute);
    split.addEventListener('change',compute);
    if (side) side.addEventListener('change',sync);
    function reveal() {
      section.open=true;
      section.querySelector('[aria-selected="true"]').focus({preventScroll:true});
      section.scrollIntoView({block:'start'});
    }
    document.querySelector('header a[href="#exit-calculator"]').addEventListener('click',event=>{
      if (event.button===0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) reveal();
    });
    const fromHash=()=>{if (location.hash==='#exit-calculator') reveal()};
    window.addEventListener('hashchange',fromHash);
    sync();
    fromHash();
    return sync;
  }
  const updateExit=exitExample();
  root.hidden=false;
  return ()=>{syncPlans();updateExit()};
}

  const refreshScanners=demoScanners(bars.map(b=>[b.open,b.high,b.low,b.close]),()=>
    data.plays.slice(selected*2,selected*2+2).map(p=>({...p,name:p.id+' '+p.side})));
  function show(i){
    selected=i;
    refreshScanners();
    refresh();
    const plays=data.plays.slice(i*2,i*2+2);
    [...el("modes").children].forEach((b,j)=>b.setAttribute("aria-pressed",String(j===i)));
    const svg=['<svg viewBox="0 0 484 255" aria-hidden="true">'];
    for(const p of [128,129,130,131])svg.push('<path d="M8 '+y(p)+'h424" stroke="#385061" stroke-dasharray="4 5"/><text x="479" text-anchor="end" y="'+(y(p)+5)+'" font-size="16" fill="#bfd4e6">'+p+'</text>');
    svg.push('<polyline points="'+line+'" stroke="#91ceff" stroke-width="3" stroke-linejoin="round" fill="none"/>');
    plays.forEach((p,j)=>{
      const x=347+50*j;
      for(const [k,c] of [["target","#59ecc1"],["stop","#ff9b8a"]]){
        svg.push('<rect x="'+x+'" width="30" y="'+Math.min(y(p.entry),y(p[k]))+'" height="'+Math.abs(y(p.entry)-y(p[k]))+'" fill="'+c+'" fill-opacity=".24" stroke="'+c+'"/>');
      }
      svg.push('<path d="M'+(x-4)+' '+y(p.entry)+'h38" stroke="white" stroke-width="4"/><text x="'+(x+15)+'" y="245" fill="white" text-anchor="middle" font-size="18">'+(j?"S":"L")+(i+1)+'</text>');
    });
    el("chart").innerHTML=svg.join("")+"</svg>";
    el("levels").innerHTML='<table><thead><tr><th>Play</th><th>Entry</th><th>Stop</th><th>Target</th></tr></thead><tbody>'+plays.map((p,j)=>'<tr><th scope="row" class="'+(j?'short':'long')+'">'+(j?'S':'L')+(i+1)+(j?' Short':' Long')+'</th>'+[p.entry,p.stop,p.target].map(x=>'<td>'+money(x)+'</td>').join("")+'</tr>').join("")+'</tbody></table>';
  }
  if(originalStep>=0)slider.value=originalStep;
  [...el("modes").children].forEach((b,i)=>b.onclick=()=>show(i));show(selected);
  // Keep the exercise tied to the prices shown, even when the sample changes.
  const longs=modes.map((_,i)=>data.plays[2*i]);
  const cents=longs.map(p=>Math.round(p.entry*100)-Math.round(p.stop*100));
  const closest=cents.indexOf(Math.min(...cents));
  if(longs.every((p,i)=>p.stop===longs[0].stop&&cents[i]>0)&&
     cents.lastIndexOf(cents[closest])===closest){
    const quiz=el("quiz");
    el("question").textContent="All three stops are at "+money(longs[0].stop)+". Pick the closest entry.";
    const labels=modes.map((_,i)=>String.fromCharCode(65+i)+" · "+el("modes").children[i].textContent);
    longs.forEach((p,i)=>{
      const button=document.createElement("button");
      button.type="button";
      const name=document.createElement("span");
      name.textContent=labels[i];
      button.append(name,money(p.entry));
      button.onclick=()=>{
        show(i);
        const gap=money(cents[i]/100);
        el("result").textContent=i===closest
          ? "Correct. "+labels[i]+" is "+money(p.entry)+" − "+money(p.stop)+" = "+gap+" per share from the stop. A smaller gap alone doesn’t make a better trade."
          : labels[i]+" is "+gap+" per share from the stop. Another entry is closer. Try again.";
      };
      el("answers").append(button);
    });
    quiz.hidden=false;
    quiz.open=channel==="facebook"||channel==="instagram";
    // The fragment target was hidden while the sample loaded.
    function openQuiz(){
      if(location.hash!=="#quiz")return;
      quiz.open=true;
      quiz.scrollIntoView({block:"center"});
    }
    window.addEventListener("hashchange",openQuiz);
    openQuiz();
  }
  function change(){
    refresh();
    const row=steps[slider.value];
    el("value").textContent=money(row[0]);
    slider.setAttribute("aria-valuetext",money(row[0]));
    el("pin").textContent=money(row[1]);el("score").textContent=row[4]+"/100";
  }
  slider.oninput=change;slider.disabled=false;el("reset").onclick=()=>{slider.value=162;change()};change();el("share").hidden=false;
}).catch(()=>{el("levels").textContent="The example didn’t load. Refresh this page to try again."});
const channel=new URLSearchParams(location.search).get("via");
if(["facebook","instagram"].includes(channel))el("notify").href=el("notify").href.replace("request&","request%20via%20"+channel+"&");

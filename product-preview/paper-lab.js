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

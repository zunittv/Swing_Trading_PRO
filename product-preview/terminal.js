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
  function show(i){
    selected=i;refresh();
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

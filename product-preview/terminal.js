// Presentation only. All chart levels are from one fictional, precomputed sample.
"use strict";
const el=id=>document.getElementById(id),money=x=>"$"+x.toFixed(2);
fetch("/samples/1.5.json").then(r=>r.json()).then(data=>{
  if(data.synthetic!==true||data.symbol!=="DEMO")throw Error();
  const bars=data.bars.slice(-78),steps=data.opening.ladder;
  const y=p=>Math.round(219-(p-127.8)*62);
  const line=bars.map((b,i)=>(8+4*i)+","+y(b.close)).join(" ");
  function show(i){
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
  [...el("modes").children].forEach((b,i)=>b.onclick=()=>show(i));show(0);
  const slider=el("price");
  function change(){
    const row=steps[slider.value];
    el("value").textContent=money(row[0]);
    slider.setAttribute("aria-valuetext",money(row[0]));
    el("pin").textContent=money(row[1]);el("score").textContent=row[4]+"/100";
  }
  slider.oninput=change;slider.disabled=false;el("reset").onclick=()=>{slider.value=162;change()};change();
}).catch(()=>{el("levels").textContent="The example didn’t load. Refresh this page to try again."});
const channel=new URLSearchParams(location.search).get("via");
if(["facebook","instagram"].includes(channel))el("notify").href=el("notify").href.replace("request&","request%20via%20"+channel+"&");

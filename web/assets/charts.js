/* Touch and keyboard alternatives to precision SVG hovers. */
const Charts=(()=>{
  function values(columns,rows,title="Chart values"){
    if(!rows?.length)return "";
    return `<details class="readings"><summary>${esc(title)} <span>${rows.length}</span></summary>
      <div role="region" aria-label="${esc(title)}" tabindex="0"><table>
      <thead><tr>${columns.map(c=>`<th scope="col">${esc(c)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map(r=>`<tr><th scope="row">${esc(r[0])}</th>${r.slice(1).map(v=>`<td>${esc(v??"—")}</td>`).join("")}</tr>`).join("")}</tbody>
      </table></div></details>`;
  }
  const bars=rows=>values(["Time · local","Open","High","Low","Close","Volume"],
    rows.map(r=>[new Date(r.time).toLocaleString(),r.open,r.high,r.low,r.close,r.volume]).reverse());
  const utc=ts=>new Date(ts*1000).toISOString().slice(5,16).replace("T"," ");
  function axis(high,low,y){
    return [high,low].map(v=>`<text x="6" y="${y(v)+5}" class="bounce-label">${esc(+v.toPrecision(5))}</text>`).join("");
  }
  return {values,bars,utc,axis};
})();

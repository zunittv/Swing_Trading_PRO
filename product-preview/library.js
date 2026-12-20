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

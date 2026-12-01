'use strict';
// Autocomplete with a "did you mean" hint. Close matches are offered, never applied silently.
(() => {
  let seq=0;
  window.attachSuggest=(input,kind)=>{
    const id='suggest-'+(++seq);const list=document.createElement('datalist');list.id=id;input.setAttribute('list',id);input.after(list);
    const hint=document.createElement('p');hint.className='muted suggest-hint';list.after(hint);
    let timer=null;
    const refresh=async()=>{
      try{const d=await api(`/api/suggest?kind=${kind}&q=${encodeURIComponent(input.value.trim())}`);
        list.replaceChildren(...d.items.map(x=>{const o=document.createElement('option');o.value=x.value;o.label=x.label||'';return o;}));
        const v=input.value.trim();const exact=d.items.some(x=>x.match==='exact');const fuzzy=d.items.filter(x=>x.match==='fuzzy');
        hint.replaceChildren();
        if(v&&!exact&&fuzzy.length){hint.append(document.createTextNode('没有找到 '+v+'，是否指：'));
          for(const x of fuzzy.slice(0,3)){const b=document.createElement('button');b.type='button';b.className='link-button';b.textContent=x.value;b.onclick=()=>{input.value=x.value;hint.replaceChildren();input.dispatchEvent(new Event('input'));};hint.append(b,document.createTextNode(' '));}}
      }catch{/* suggestions are optional */}
    };
    input.addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(refresh,180);});
    input.addEventListener('focus',refresh,{once:true});
    if(input.value)refresh();
  };
})();

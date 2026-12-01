'use strict';
// SQL asset library: find, try on synthetic data, submit with checks, review, export.
(() => {
  const by=id=>document.getElementById(id);
  const post=(url,body={})=>api(url,{method:'POST',body:JSON.stringify(body)});
  let actor=null;
  const statusName={published:'已发布',draft:'草稿',superseded:'已被新版本替代',retired:'已停用'};
  function gates(list){const ul=text('ul','','gate-list');for(const g of list||[])ul.append(text('li',`${g.passed?'✓':g.blocking?'✗':'!'} ${g.label}：${g.detail}`,g.passed?'gate-pass':g.blocking?'gate-fail':'gate-warn'));return ul;}
  function render(a){
    const card=text('div','','card sql-asset');card.dataset.asset=a.id;
    card.append(text('h3',`${a.name} · v${a.version} · ${statusName[a.status]||a.status}`),text('p',a.description),
      text('p',`标签：${a.tags.join('、')||'无'} · 作者 ${a.author}${a.reviewer?' · 审核 '+a.reviewer:''} · 试跑 ${a.runs||0} 次 · 导出 ${a.exports||0} 次 · 指纹 ${a.sha256.slice(0,10)}`,'muted'));
    const code=document.createElement('details');code.append(text('summary','查看 SQL'),text('pre',a.sql,'code'));card.append(code,gates(a.gates));
    const form=text('div','','action-form');
    for(const p of a.params){const l=text('label',`${p.meaning}（:${p.name}）`);const i=document.createElement('input');i.value=p.example;i.dataset.param=p.name;l.append(i);form.append(l);}
    const out=text('div','','template-result');
    const run=text('button','在合成数据上试跑','primary');run.type='button';
    run.onclick=async()=>{const params={};for(const i of form.querySelectorAll('[data-param]'))params[i.dataset.param]=i.value;
      try{const d=await post(`/api/sql-assets/${a.id}/run`,{params});out.replaceChildren(text('p',`${d.engine} · ${d.rows.length} 行${d.truncated?'（只显示前 200 行）':''} · 未调用模型`,'muted'),
        window.templatesBridge.table(d.rows,d.columns));}catch(e){out.replaceChildren(text('p',e.message,'warning'));}};
    form.append(run,out);card.append(form);
    const actions=text('div','','document-actions');
    if(['published','superseded'].includes(a.status)){const ex=document.createElement('a');ex.href=`/api/sql-assets/${a.id}/export`;ex.textContent='导出 .sql 到本机执行';ex.className='file-button';actions.append(ex);}
    if(actor&&a.status==='published'){const nv=text('button','基于此版本登记新版本');nv.type='button';nv.onclick=()=>{by('sql-name').value=a.name;by('sql-desc').value=a.description;by('sql-tags').value=a.tags.join(',');by('sql-params').value=a.params.map(p=>`${p.name}|${p.meaning}|${p.example}`).join('\n');by('sql-text').value=a.sql;by('sql-parent').value=a.id;by('sql-form').scrollIntoView({block:'start'});};actions.append(nv);}
    if(actor==='reviewer'&&a.status==='draft'){const b=text('button','审核发布');b.type='button';b.onclick=async()=>{try{await post('/api/sql-assets/'+a.id,{action:'publish'});await load();notice('已发布。');}catch(e){notice(e.message);}};actions.append(b);}
    if(actor==='reviewer'&&a.status==='published'&&!a.builtin){const b=text('button','停用');b.type='button';b.onclick=async()=>{try{await post('/api/sql-assets/'+a.id,{action:'retire'});await load();}catch(e){notice(e.message);}};actions.append(b);}
    card.append(actions);return card;
  }
  async function load(){
    const d=await api('/api/sql-assets?q='+encodeURIComponent(by('sql-search').value.trim()));actor=d.actor;
    by('sql-list').replaceChildren(text('p',d.scope,'muted'));
    if(!d.assets.length)by('sql-list').append(text('p','没有找到匹配的查询。','muted'));
    for(const a of d.assets)by('sql-list').append(render(a));
  }
  by('sql-search-go').onclick=()=>load().catch(e=>notice(e.message));
  by('sql-search').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();load().catch(x=>notice(x.message));}};
  by('sql-form').onsubmit=async e=>{e.preventDefault();
    try{const params=by('sql-params').value.split('\n').map(l=>l.trim()).filter(Boolean).map(l=>{const [name,meaning,example]=l.split('|').map(x=>(x||'').trim());return {name,meaning,example:example||''};});
      const a=await post('/api/sql-assets',{name:by('sql-name').value.trim(),description:by('sql-desc').value.trim(),tags:by('sql-tags').value.split(/[,，]/).map(s=>s.trim()).filter(Boolean),params,sql:by('sql-text').value,parent:by('sql-parent').value||null});
      const failed=a.gates.filter(g=>g.blocking&&!g.passed);by('sql-form-note').textContent=failed.length?'已保存为草稿，但这些检查未通过：'+failed.map(g=>g.label).join('、'):'检查全部通过，等待另一账号审核发布。';
      by('sql-parent').value='';await load();}catch(x){notice(x.message);}};
  for(const b of document.querySelectorAll('[data-tab="sql"]'))b.addEventListener('click',()=>load().catch(e=>notice(e.message)));
  window.attachSuggest?.(by('sql-search'),'sql');
  window.sqlAssets={load};
})();

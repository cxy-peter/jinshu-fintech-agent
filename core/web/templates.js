'use strict';
// Templates and worked examples: what each tool needs, the rule it follows, and what it does to an example.
(() => {
  const by=id=>document.getElementById(id);
  let templates=[],selected=null;
  const fmt=v=>v===null||v===undefined||v===''?'（缺失）':Array.isArray(v)?v.join('、'):typeof v==='object'?JSON.stringify(v):/^-?\d+\.\d{7,}$/.test(String(v))?Number(v).toFixed(6):String(v);

  function table(rows,columns,{cell}={}){
    const wrap=text('div','','table-wrap'),t=document.createElement('table');t.className='data-table';
    const head=document.createElement('tr');for(const c of columns)head.append(text('th',c));
    const thead=document.createElement('thead');thead.append(head);t.append(thead);
    const body=document.createElement('tbody');
    rows.forEach((row,i)=>{const tr=document.createElement('tr');for(const c of columns){const td=text('td',fmt(row[c]));if(row[c]===null||row[c]===undefined||row[c]==='')td.classList.add('cell-missing');cell?.(td,row,c,i);tr.append(td);}body.append(tr);});
    t.append(body);wrap.append(t);return wrap;
  }
  // Shared renderer for any tool result: summary lines, rows as a table, then issues.
  function resultView(data){
    const box=text('div','','result-view'),body=data.tool_result?.result||data.result||{};
    if(data.summary?.length){const ul=document.createElement('ul');for(const line of data.summary)ul.append(text('li',line));box.append(ul);}
    const rows=body.rows||[];
    if(rows.length){const columns=[...new Set(rows.flatMap(r=>Object.keys(r)))].filter(c=>c!=='synthetic');box.append(text('h4',`结果表 · ${rows.length} 行`),table(rows,columns));}
    if(body.checks)box.append(text('h4','勾稽差额'),table([body.checks],Object.keys(body.checks)));
    if(body.candidate)box.append(text('h4','候选配置'),table([body.candidate],Object.keys(body.candidate)));
    if(body.issues?.length)box.append(text('h4',`需要处理 · ${body.issues.length} 项`),table(body.issues,[...new Set(body.issues.flatMap(r=>Object.keys(r)))]));
    if(body.note)box.append(text('p',body.note,'muted'));
    return box;
  }
  function weeklyCompare(raw,cleaned){
    const bySource=new Map(cleaned.map(r=>[r['源行'],r]));
    const rows=raw.map((r,i)=>{const c=bySource.get(i+2)||{};return {'源行':i+2,'登记编码':r['登记编码'],'规模万元·原始':r['规模万元'],'规模万元·清洗后':c['规模万元'],'区间收益率·原始':r['区间收益率'],'区间收益率·清洗后':c['区间收益率']};});
    const columns=['源行','登记编码','规模万元·原始','规模万元·清洗后','区间收益率·原始','区间收益率·清洗后'];
    const box=text('div','','weekly-compare');
    box.append(text('h4','原始 → 清洗后 对照'),table(rows,columns,{cell:(td,row,c)=>{
      if(c.endsWith('·清洗后')){const before=row[c.replace('清洗后','原始')];if(row[c]!==null&&row[c]!==undefined&&String(row[c])!==String(before))td.classList.add('cell-changed');}
      if(c==='登记编码'&&/^0/.test(row[c]))td.classList.add('cell-kept');
    }}));
    const legend=text('div','','legend');
    for(const [cls,label] of [['cell-changed','已规范：去千分位 / 百分数转小数'],['cell-missing','缺失：保留为空并列入问题清单，不按 0 计'],['cell-kept','前导零按文本保留']]){const s=text('span',label);s.className='legend-item '+cls;legend.append(s);}
    box.append(legend);return box;
  }
  function rule(doc){
    const box=text('div','','rule-doc');
    for(const line of doc.text.split('\n')){if(!line.trim())continue;
      if(line.startsWith('#'))box.append(text(line.startsWith('##')?'h5':'h4',line.replace(/^#+\s*/,'')));
      else if(line.startsWith('>'))box.append(text('p',line.replace(/^>\s*/,''),'muted'));
      else box.append(text('p',line));}
    return box;
  }
  function importReport(data){
    const box=text('div','','import-report');
    for(const r of data.reports){
      if(r.error){box.append(text('p',`${r.file}：${r.error}`,'warning'));continue;}
      if(!r.supported){box.append(text('p',`${r.file}：${r.note||'已读取表头'}`,'muted'));continue;}
      box.append(text('p',`${r.file} → 表 ${r.table}：共 ${r.rows_total} 行，可导入 ${r.rows_ok} 行，拒绝 ${r.rows_rejected} 行${r.missing_columns?.length?'；缺少列：'+r.missing_columns.join('、'):''}`,r.rows_rejected?'warning':'muted'));
      if(r.rejections?.length)box.append(table(r.rejections,['源行','字段','原因']));
    }
    if(data.absent_files?.length)box.append(text('p','未上传：'+data.absent_files.join('、'),'muted'));
    box.append(text('p',data.note,'muted'));return box;
  }
  function uploadCheck(t,f){
    const wrap=text('div','','upload-check'),out=text('div','');
    const label=text('label','上传你的文件检查格式（不保存）');const input=document.createElement('input');input.type='file';input.accept=f.kind==='csv'?'.csv,text/csv':'.json,application/json';
    input.onchange=async()=>{const file=input.files[0];if(!file)return;out.replaceChildren(text('p','检查中…','muted'));
      try{const body=await file.text();const data=await api('/api/import/check',{method:'POST',body:JSON.stringify({tool:t.tool,documents:[{title:f.name,text:body}]})});out.replaceChildren(importReport(data));}
      catch(e){out.replaceChildren(text('p',e.message,'warning'));}finally{input.value='';}};
    label.append(input);wrap.append(label,out);return wrap;
  }
  async function runSql(out,button){
    button.disabled=true;out.replaceChildren(text('p','正在用 SQL 复算…','muted'));
    try{
      const example=await api('/api/tools/wealth_benchmark/example');
      const d=await api('/api/sql/benchmark',{method:'POST',body:JSON.stringify({values:example.values,data_mode:'synthetic'})});
      out.replaceChildren(text('p',`${d.status==='consistent'?'✓ 与 Python 结果一致':'✗ 需要复核'} · 最大差 ${Number(d.max_diff).toExponential(1)}（容差 ${d.tolerance}）· ${d.engine} · 未调用模型`,d.status==='consistent'?'gate-pass':'warning'));
      out.append(text('h4','SQL 结果'),table(d.rows,Object.keys(d.rows[0]||{})));
      if(d.issues?.length)out.append(text('h4','问题'),table(d.issues,['产品编码','原因']));
      out.append(text('h4','逐项对照'),table(d.comparison,['产品编码','字段','SQL','Python','差']));
      const code=document.createElement('details');code.append(text('summary','查看 SQL（窗口函数）'),text('pre',d.sql,'code'));out.append(code);
      const imp=document.createElement('details');imp.append(text('summary','导入报告'),importReport({reports:d.imports,absent_files:[],note:'示例数据逐行校验后载入内存库。'}));out.append(imp);
    }catch(e){out.replaceChildren(text('p',e.message,'warning'));}
    finally{button.disabled=false;}
  }
  function filePanel(f,t){
    const card=text('div','','card file-template');card.append(text('h4',`${f.name} · 示例共 ${f.row_count} ${f.kind==='csv'?'行':'个节假日'}`));
    const fields=Object.entries(f.fields||{});
    if(fields.length)card.append(table(fields.map(([k,v])=>({'字段':k,'填写要求':v})),['字段','填写要求']));
    if(f.kind==='csv')card.append(text('p','示例数据（前 8 行）','muted'),table(f.sample,f.all_columns.filter(c=>c!=='synthetic')));
    else card.append(text('pre',JSON.stringify(f.sample,null,2)));
    const actions=text('div','','document-actions');
    const b=text('button',f.kind==='csv'?'下载 CSV 模板':'下载日历 JSON 模板');b.type='button';
    b.onclick=()=>download(f.template,f.kind==='csv'?f.name.replace('.csv','_模板.csv'):'calendar_模板.json',f.kind==='csv'?'text/csv':'application/json');
    actions.append(b);card.append(actions,uploadCheck(t,f));return card;
  }
  async function runExample(t,out,button){
    button.disabled=true;out.replaceChildren(text('p','正在用示例数据计算（不调用模型）…','muted'));
    try{
      const example=await api('/api/tools/'+t.tool+'/example');
      const data=await api('/api/business-actions/run',{method:'POST',body:JSON.stringify({tool:t.tool,values:example.values,data_mode:'synthetic'})});
      out.replaceChildren(text('p',`参数：${JSON.stringify(data.values)} · ${data.data_source} · 未调用模型`,'muted'));
      if(t.tool==='weekly_report')out.append(weeklyCompare(t.files[0].sample,data.tool_result.result.rows));
      out.append(resultView(data));
      const actions=text('div','','document-actions');const open=text('button','在业务工具页打开同一示例');open.type='button';
      open.onclick=()=>{by('tool-select').value=t.tool;by('tool-select').onchange();by('load-example').click();tab('tools');};
      actions.append(open);out.append(actions);
    }catch(e){out.replaceChildren(text('p',e.message,'warning'));}
    finally{button.disabled=false;}
  }
  function render(tool){
    selected=templates.find(t=>t.tool===tool)||templates[0];if(!selected)return;
    for(const b of by('template-picker').querySelectorAll('button'))b.classList.toggle('selected',b.dataset.tool===selected.tool);
    const t=selected,root=by('template-detail');root.replaceChildren();
    root.append(text('h2',t.name),text('p',t.scenario));
    const flow=text('ol','','flow-steps');for(const s of t.steps)flow.append(text('li',s));root.append(flow);
    const grid=text('div','','template-grid');
    const left=text('div','');left.append(text('h3','输入模板'));for(const f of t.files)left.append(filePanel(f,t));
    const right=text('div','');right.append(text('h3','依据的规则（合成制度文本）'));const ruleCard=text('div','','card');ruleCard.append(rule(t.rule));right.append(ruleCard);
    const bound=text('div','','card');bound.append(text('h4','边界'));for(const x of t.boundaries)bound.append(text('p',x,'muted'));right.append(bound);
    grid.append(left,right);root.append(grid);
    const runCard=text('div','','card');runCard.append(text('h3','用示例复现'));
    const out=text('div','','template-result');const run=text('button','运行示例并展示结果','primary');run.type='button';run.onclick=()=>runExample(t,out,run);
    runCard.append(run,out);root.append(runCard);
    if(t.tool==='wealth_benchmark'){
      const sqlCard=text('div','','card');sqlCard.append(text('h3','用 SQL 复算并与 Python 对照'),
        text('p','把产品表和净值表按 sql/schema.sql 建成关系表（主键、外键、索引），用窗口函数算区间收益率和最大回撤，再与 Python 工具逐项比较。','muted'));
      const sqlOut=text('div','','template-result');const b=text('button','运行 SQL 复算','primary');b.type='button';b.onclick=()=>runSql(sqlOut,b);
      sqlCard.append(b,sqlOut);root.append(sqlCard);
    }
  }
  async function load(){
    if(templates.length)return;
    const data=await api('/api/templates');templates=data.templates;
    by('template-notice').textContent=data.notice;
    const picker=by('template-picker');picker.replaceChildren();
    for(const t of templates){const b=text('button',t.name);b.type='button';b.dataset.tool=t.tool;b.onclick=()=>render(t.tool);picker.append(b);}
  }
  async function open(tool){try{await load();render(tool||selected?.tool||'weekly_report');tab('templates');}catch(e){notice(e.message);}}
  window.templatesBridge={open,resultView,load,table};
  for(const b of document.querySelectorAll('[data-tab="templates"]'))b.addEventListener('click',()=>open(selected?.tool||'weekly_report'));
})();

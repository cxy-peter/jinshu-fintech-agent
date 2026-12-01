'use strict';
(() => {
  const by=id=>document.getElementById(id);
  function launch(suggestion,workflow=false){
    if(workflow){window.workflowBridge?.prefill(suggestion.tool,suggestion.values||suggestion.prefill||{}).then(()=>tab('workflows')).catch(e=>notice(e.message));return;}
    if(![...by('tool-select').options].some(o=>o.value===suggestion.tool)){notice('业务目录尚未载入，请稍后重试。');return;}
    by('tool-select').value=suggestion.tool;by('tool-select').onchange();
    by('tool-values').value=JSON.stringify(suggestion.values||suggestion.prefill||{},null,2);by('tool-values').oninput();
    tab('tools');notice('已定位业务工具并填入问题中的明确参数。请补齐数据并复核；尚未计算，也未发送任何业务消息。');
  }
  const CALENDAR_TOOLS=['issuance','material_fill'];
  function chatDocuments(){return typeof documents!=='undefined'?documents.map(d=>({title:d.title,text:d.text})):[];}
  function openInTools(s,run){
    if(![...by('tool-select').options].some(o=>o.value===s.tool)){notice('业务目录尚未载入，请稍后重试。');return;}
    by('tool-select').value=s.tool;by('tool-select').onchange();
    by('tool-values').value=JSON.stringify(run.values,null,2);
    if(run.use_examples){by('tool-examples').checked=true;}else{by('tool-sources').value=JSON.stringify(run.sources,null,2);by('tool-examples').checked=false;}
    invalidateTool();tab('tools');notice('已带入同一组参数和数据。请在此重新运行、核对后导出。');
  }
  async function runInChat(s,form,out){
    const values={};for(const input of form.querySelectorAll('[data-param]')){input.classList.remove('missing');values[input.dataset.param]=input.value.trim();}
    const mode=form.querySelector('select[data-mode]').value,button=form.querySelector('button[data-run]');
    button.disabled=true;out.replaceChildren(text('p','正在计算（不调用模型）…','muted'));
    try{
      const response=await fetch('/api/business-actions/run',{method:'POST',headers:headers(),cache:'no-store',body:JSON.stringify({tool:s.tool,values,data_mode:mode,documents:mode==='documents'?chatDocuments():[]})});
      const data=await response.json();
      if(!response.ok){
        const missing=data.error?.missing||[];
        for(const key of missing)form.querySelector(`[data-param="${key}"]`)?.classList.add('missing');
        out.replaceChildren(text('p',(data.error?.message||'计算失败')+(missing.length?'：'+missing.join('、'):''),'warning'));return;
      }
      out.replaceChildren(text('p','数据来源：'+data.data_source+' · 未调用模型 · 未执行任何业务操作','muted'));
      const list=document.createElement('ul');for(const line of data.summary)list.append(text('li',line));out.append(list);
      if(window.templatesBridge&&data.tool_result?.result?.rows?.length){const more=document.createElement('details');more.append(text('summary','查看结果表'),window.templatesBridge.resultView({tool_result:data.tool_result}));out.append(more);}
      out.append(text('p','这是程序计算的待复核草稿，需本人核对；正式使用请走“可恢复业务流程”的独立复核。','muted'));
      const actions=text('div','','document-actions');
      const open=text('button','到业务工具页复核与导出');open.type='button';open.onclick=()=>openInTools(s,data);
      const save=text('button','下载本次结果');save.type='button';save.onclick=()=>download(data,'jinshu-'+s.tool+'-'+data.trace_id+'.json');
      actions.append(open,save);out.append(actions);
      if(typeof history!=='undefined'){history.push({role:'assistant',content:('【业务工具结果·'+s.name+'·'+data.data_source+'】\n'+data.summary.join('\n')).slice(0,1500)});history=history.slice(-8);}
    }catch(e){out.replaceChildren(text('p',e.message,'warning'));}
    finally{button.disabled=false;}
  }
  function actionForm(s){
    const form=text('div','','action-form'),out=text('div','','action-result');
    for(const key of s.required_params||[]){
      const label=text('label',(s.inputs||{})[key]||key);const input=document.createElement('input');
      input.dataset.param=key;input.value=(s.values||s.prefill||{})[key]??'';label.append(input);form.append(label);
      if(key==='product')window.attachSuggest?.(input,'product');
    }
    const label=text('label','数据来源');const select=document.createElement('select');select.dataset.mode='1';
    const options=[];if(CALENDAR_TOOLS.includes(s.tool))options.push(['cn_calendar','内置2026中国节假日日历']);
    options.push(['documents','本次参考资料（文件名需为 '+(s.source_files||[]).join('、')+'）'],['synthetic','项目合成示例（仅演示）']);
    for(const [value,name] of options){const o=text('option',name);o.value=value;select.append(o);}
    label.append(select);form.append(label);
    const run=text('button','确认参数并运行（不调用模型）');run.type='button';run.dataset.run='1';run.className='primary';run.onclick=()=>runInChat(s,form,out);
    form.append(run,out);return form;
  }
  function renderSuggestions(node,rows){
    if(!rows?.length)return;
    const box=text('div','','business-suggestions');box.append(text('h3','可继续使用的业务工具'));
    for(const s of rows){const card=text('div','','card');card.append(text('strong',s.name));
      if(s.missing_fields?.length)card.append(text('p','待补参数：'+s.missing_fields.map(k=>(s.inputs||{})[k]||k).join('、'),'muted'));
      card.append(actionForm(s));
      const controls=text('div','','document-actions');
      for(const [label,workflow] of [['打开业务计算',false],['创建可恢复任务',true]]){const b=text('button',label);b.type='button';b.onclick=()=>launch(s,workflow);controls.append(b);}
      const tpl=text('button','查看模板与示例');tpl.type='button';tpl.onclick=()=>window.templatesBridge?.open(s.tool);controls.append(tpl);card.append(controls);box.append(card);
    }node.append(box);
  }
  for(const b of document.querySelectorAll('[data-issuance-demo]'))b.onclick=async()=>{b.disabled=true;try{const d=await api('/api/business-capabilities/issuance/demo');await window.workflowBridge.prefill(d.workflow,d.values,d.sources);tab('workflows');notice(d.notice);}catch(e){notice(e.message);}finally{b.disabled=false;}};
  by('load-cn-calendar').onclick=async()=>{try{if(!['issuance','material_fill'].includes(by('tool-select').value))throw Error('请先选择发行排期或发行材料工具。');const calendar=await api('/api/calendars/cn/2026'),sources=JSON.parse(by('tool-sources').value||'{}');sources['calendar.json']=calendar;by('tool-sources').value=JSON.stringify(sources,null,2);by('tool-examples').checked=false;invalidateTool();notice(calendar.notice);}catch(e){notice(e.message);}};
  by('wf-cn-calendar').onclick=async()=>{try{await window.workflowBridge.calendar(await api('/api/calendars/cn/2026'));}catch(e){notice(e.message);}};
  window.businessBridge={renderSuggestions};
  (async()=>{try{const d=await api('/api/business-capabilities'),root=by('business-capability-list');
    for(const c of d.capabilities){const item=document.createElement('details');item.append(text('summary',c.name),text('p',c.scenario));
      const queries=c.examples||[];if(queries.length){const buttons=text('div','','document-actions');for(const q of queries){const b=text('button',typeof q==='string'?q:q.query);b.type='button';b.onclick=()=>{tab('chat');by('query').value=typeof q==='string'?q:q.query;by('query').focus();};buttons.append(b);}item.append(buttons);}
      item.append(text('p','数据文件：'+(c.source_files||[]).join('、'),'muted'));for(const boundary of c.boundaries||[])item.append(text('p',boundary,'muted'));root.append(item);
    }
  }catch(e){by('business-capability-list').textContent=e.message;}})();
})();

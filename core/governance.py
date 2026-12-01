"""Review, five memory boundaries and human-gated policy loop for the V10 UI.
The original enterprise implementation remains under jinshu/ and engine/.
"""
from __future__ import annotations
import copy
import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import datetime, timezone
from .rag import active_documents, candidates, digest, rank

DEPARTMENTS={'dept_wealth':'理财产品','dept_release':'发行与报表','dept_risk':'准入与风控','dept_service':'客服知识','shared':'公共流程'}
CATEGORIES={'retrieval':'召回遗漏','intent':'理解或流程错误','generation':'回答与资料不符','knowledge_gap':'知识缺口'}
ACCOUNTS=[{'username':'editor','password':'demo-editor','role':'editor','name':'资料编辑'},
          {'username':'reviewer','password':'demo-reviewer','role':'reviewer','name':'独立审核'},
          {'username':'operations','password':'demo-operations','role':'operator','name':'运营观察'}]
TEMPLATES={'direct':'先直接回答，再列出依据与待确认事项。','checklist':'按核对清单列出步骤、来源和人工复核项。','compare':'按口径、差异、依据组织对比。'}

def now(): return datetime.now(timezone.utc).isoformat()
def uid(): return uuid.uuid4().hex
AUDIT_KEEP=300
def _entry_hash(entry):
    body={k:v for k,v in entry.items() if k!='hash'}
    return digest(json.dumps(body,ensure_ascii=False,sort_keys=True,default=str))
def audit(state,action,actor,**details):
    # Append-only, hash-chained ledger: every entry carries the previous entry's hash,
    # so editing or deleting a kept entry breaks the chain and shows up in verify_ledger.
    log=state['audit']
    prev=(log[-1].get('hash') or 'legacy') if log else state.get('audit_anchor','genesis')
    entry=dict(id=uid(),at=now(),action=action,actor=actor,**details,prev=prev)
    entry['hash']=_entry_hash(entry)
    log.append(entry)
    if len(log)>AUDIT_KEEP:
        state['audit_anchor']=log[-AUDIT_KEEP-1].get('hash') or 'legacy'
        state['audit_trimmed']=state.get('audit_trimmed',0)+len(log)-AUDIT_KEEP
        state['audit']=log[-AUDIT_KEEP:]

def verify_ledger(state):
    log=state.get('audit',[]);legacy=0;expected=None;checked=0
    for i,e in enumerate(log):
        if 'hash' not in e:
            legacy+=1;expected='legacy';continue
        if expected is None:
            expected=state.get('audit_anchor','genesis') if i==0 else 'legacy'
        if e.get('prev')!=expected or _entry_hash(e)!=e['hash']:
            return dict(ok=False,checked=checked,legacy=legacy,broken_at=e.get('id'),action=e.get('action'),
                        detail='第 %d 条记录与前一条的哈希链不一致：可能被修改或删除' % (i+1))
        expected=e['hash'];checked+=1
    return dict(ok=True,checked=checked,legacy=legacy,trimmed=state.get('audit_trimmed',0),head=expected if checked else None,
                detail='哈希链完整：%d 条记录逐条核对通过' % checked + ('；另有 %d 条早期记录没有哈希，未纳入核对' % legacy if legacy else ''))

def owner(request):
    token=request.cookies.get('jinshu_owner','')
    return digest(token) if len(token)==64 else None

def actor(state,request):
    token=request.cookies.get('jinshu_session','')
    session=state['sessions'].get(digest(token)) if token else None
    if not session or session['expires']<time.time(): return None
    return session

def login(state,username,password,env):
    users=ACCOUNTS if env.get('JINSHU_DEMO_ACCOUNTS')=='1' else []
    # Custom accounts require server-managed scrypt hashes, not public passwords.
    configured=json.loads(env.get('JINSHU_USERS_JSON','[]'))
    match=next((u for u in users if u['username']==username),None)
    valid=match and hmac.compare_digest(digest(password),digest(match['password']))
    if not valid:
        match=next((u for u in configured if u['username']==username),None)
        if match:
            expected=hashlib.scrypt(password.encode(),salt=bytes.fromhex(match['salt']),n=16384,r=8,p=1).hex()
            valid=hmac.compare_digest(expected,match['password_hash'])
    if not valid: raise PermissionError('账号或密码错误。这里不是 DeepSeek API Key。')
    if match['role'] not in ('editor','reviewer','operator'): raise PermissionError('无效账号角色')
    state['sessions']={k:v for k,v in state['sessions'].items() if v['expires']>time.time()}
    if len(state['sessions'])>=100: raise ValueError('演示登录会话已满，请稍后重试。')
    token=secrets.token_hex(32)
    who={k:match[k] for k in ('username','role','name')}
    state['sessions'][digest(token)]=who|{'expires':time.time()+4*3600}
    return token,who

def require(who,*roles):
    if not who or who['role'] not in roles: raise PermissionError('请使用有权限的账号登录。')

def publish(state,did,who,decision,reason,external_allowed):
    require(who,'reviewer')
    d=state['documents'].get(did)
    if not d or d['status']!='pending': raise ValueError('资料不在待审状态')
    if d['author']==who['username']: raise PermissionError('不能审核自己提交的资料')
    if not reason.strip(): raise ValueError('请填写审核意见')
    if decision=='reject': d.update(status='rejected',reviewer=who['username'],review_note=reason)
    else:
        old=[x for x in state['documents'].values() if x['status']=='active' and x['topic']==d['topic'] and x['department']==d['department']]
        if any(x['version']>=d['version'] for x in old): raise ValueError('版本必须高于当前已发布版本')
        from datetime import date
        today=date.today().isoformat()
        if (d.get('effective') and d['effective']>today) or (d.get('expires') and d['expires']<today): raise ValueError('资料不在生效期内')
        for previous in old: previous['status']='archived'; d['replaces']=previous['id']
        d.update(status='active',reviewer=who['username'],review_note=reason,external_allowed=external_allowed,published_at=now())
        for previous in old: flag_revision(state,previous,d)
    audit(state,'document_'+decision,who['username'],doc_id=did,version=d['version'])
    return d

def withdraw(state,did,who,reason):
    """Take reviewed material out of retrieval. Kept for audit; never deleted."""
    require(who,'reviewer')
    d=state['documents'].get(did)
    if not d: raise ValueError('资料不存在')
    if d['status']!='active': raise ValueError('只有已发布的资料可以下线')
    if not reason.strip(): raise ValueError('请写明下线理由')
    d.update(status='withdrawn',withdrawn_by=who['username'],withdrawn_at=now(),withdraw_reason=reason.strip()[:500])
    flag_revision(state,d,None)
    audit(state,'document_withdrawn',who['username'],doc_id=did,version=d['version'])
    return d

def flag_revision(state,old,new):
    """When reviewed material is replaced, list what was built on the old version.

    Adapted from the stock-research V2 watch/incremental review: find conclusions
    that cite the changed evidence and ask a person to look again. Nothing is
    rewritten automatically. Conversation content stays private: operators only
    see a count; the owner sees the notice when reopening the conversation.
    """
    alerts=state.setdefault('review_alerts',[])
    seen={(a['old_doc'],a['kind'],a['target']) for a in alerts}
    def add(kind,target,summary):
        if (old['id'],kind,target) in seen: return
        seen.add((old['id'],kind,target))
        alerts.append(dict(id=uid(),at=now(),status='open',kind=kind,target=target,summary=summary,
            old_doc=old['id'],old_version=old['version'],new_doc=new['id'] if new else None,
            new_version=new['version'] if new else None,withdrawn=new is None,
            title=(new or old).get('title') or old.get('title','')))
    for f in state['feedback'].values():
        cited=old['id'] in f.get('expected_docs',[]) or any(x.get('doc_id')==old['id'] for x in f.get('sources',[]))
        if cited:
            add('feedback',f['id'],(('样本标注指向已下线资料，回放会失效，请改标或移出样本：' if new is None else '样本标注指向旧版本，回放会失效，请改标到新版本或移出样本：')
                if old['id'] in f.get('expected_docs',[])
                else ('该反馈引用了已下线资料，请确认结论是否仍成立：' if new is None else '该反馈引用了旧版本，请确认结论在新版本下是否仍成立：'))+f['query'][:60])
    for k in state['skills'].values():
        if k['status'] in ('active','evaluated') and (old['department']=='shared' or k['department']==old['department']):
            add('skill',k['id'],f"策略 {k['id'][:8]}（{k['status']}）绑定的资料已更新，需重新回放后再发布或扩量")
    n=sum(1 for c in state['conversations'].values() for t in c['turns'] if any(x.get('doc_id')==old['id'] for x in t.get('sources') or []))
    if n: add('conversations',old['id'],f"{n} 条已保存回答引用了{'已下线资料' if new is None else '旧版本'}；会话所有者重新打开时会看到提示")
    state['review_alerts']=alerts[-200:]
    audit(state,'revision_flagged','system',old_doc=old['id'],new_doc=new['id'] if new else None)

def resolve_alert(state,aid,who,note):
    require(who,'editor','reviewer','operator')
    alert=next((a for a in state.get('review_alerts',[]) if a['id']==aid),None)
    if not alert: raise ValueError('提醒不存在')
    if alert['status']!='open': raise ValueError('提醒已处理')
    if not note.strip(): raise ValueError('请写明复核结论')
    alert.update(status='reviewed',reviewer=who['username'],reviewed_at=now(),note=note.strip()[:300])
    audit(state,'revision_reviewed',who['username'],alert_id=aid)
    return alert

def stale_sources(state,turns):
    """Sources in saved answers whose document is no longer the active version."""
    docs=state['documents'];out=[]
    for t in turns:
        for src in t.get('sources') or []:
            d=docs.get(src.get('doc_id'))
            if not d or d['status']=='active': continue
            newer=next((x for x in docs.values() if x.get('replaces')==d['id']),None)
            out.append(dict(trace_id=t.get('trace_id'),title=src.get('title') or d.get('title'),old_version=d.get('version'),
                            new_version=newer['version'] if newer else None,status=d['status']))
    unique={(o['trace_id'],o['title'],o['old_version']):o for o in out}
    return list(unique.values())

def binding(state,skill):
    data={'skill':{k:skill[k] for k in ('id','terms','top_k','template','department')},
          'documents':[(d['id'],d['version'],[c['hash'] for c in d['chunks']]) for d in [d for d in active_documents(state,skill['department']) if d['external_allowed']]],
          'cases':[state['feedback'].get(x) for x in skill['feedback_ids']], 'evaluator':'paired-retrieval-v1'}
    return digest(json.dumps(data,ensure_ascii=False,sort_keys=True))

def lineage(state,department):
    """Most recent skill in the department that was ever released (active or rolled back)."""
    released=[k for k in state['skills'].values() if k['department']==department and k['status'] in ('active','rolled_back','superseded')]
    return max(released,key=lambda k:k['created_at'],default=None)

def fingerprint(skill):
    body={k:skill.get(k) for k in ('department','terms','top_k','template','parent','reason')}
    return hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def propose(state,who,feedback_ids,top_k,terms,template,reason=''):
    require(who,'editor','operator','reviewer')
    cases=[state['feedback'][i] for i in feedback_ids if i in state['feedback']]
    if not cases: raise ValueError('请先选取反馈记录')
    department=cases[0]['department']
    if any(c['department']!=department for c in cases): raise ValueError('不同部门的问题请分开建候选')
    if all(c['category']=='knowledge_gap' for c in cases):
        raise ValueError('知识缺口先补资料并独立审核，不能让 Skill 编造事实。')
    source_text='\n'.join(c['text'] for d in active_documents(state,department) if d['external_allowed'] for c in d['chunks'])
    if any(t not in source_text for t in terms): raise ValueError('扩展词必须能在当前有效资料中找到；请先补齐知识缺口。')
    parent=lineage(state,department)
    skill=dict(id=uid(),author=who['username'],department=department,terms=terms,top_k=top_k,template=template,
        status='draft',rollout=0,feedback_ids=[c['id'] for c in cases],created_at=now(),replay=None,
        reason=reason.strip()[:300],parent=parent['id'] if parent else None,version=(parent.get('version') or 1)+1 if parent else 1)
    skill['sha256']=fingerprint(skill)
    state['skills'][skill['id']]=skill
    audit(state,'skill_proposed',who['username'],skill_id=skill['id'])
    return skill

BASE_TOP_K=4

def _paired(state,skill,cases,rows):
    details=[];seen=set()
    for case in cases:
        if not case or case['query'] in seen: continue
        seen.add(case['query']); expected=set(case.get('expected_docs',[]))
        # Labels are human-selected document ids, never inferred from candidate output.
        baseline=rank(case['query'],rows,top_k=BASE_TOP_K)
        treatment=rank(case['query']+' '+' '.join(skill['terms']),rows,top_k=skill['top_k'])
        b=bool(expected & {s['doc_id'] for s in baseline}); t=bool(expected & {s['doc_id'] for s in treatment})
        valid=bool(expected) and expected<={d['doc_id'] for d in rows}
        details.append(dict(feedback_id=case['id'],query=case['query'],label_valid=valid,baseline_hit=b,candidate_hit=t,
                            baseline_ids=[s['doc_id'] for s in baseline],candidate_ids=[s['doc_id'] for s in treatment]))
    return details

def _gate(name,label,passed,detail,blocking=True):
    return dict(name=name,label=label,passed=bool(passed),blocking=blocking,detail=detail)

def evaluate(state,skill):
    """Pure-code gates, adapted from the stock-research V2 RSI release gates. Nothing here calls a model."""
    docs=[d for d in active_documents(state,skill['department']) if d['external_allowed']]
    rows=candidates(docs)
    evolution=[state['feedback'].get(f) for f in skill['feedback_ids']]
    details=_paired(state,skill,evolution,rows)
    evo_queries={c['query'] for c in details}
    pool=[f for f in state['feedback'].values() if f['department']==skill['department'] and f['id'] not in skill['feedback_ids']
          and f.get('expected_docs') and set(f['expected_docs'])<={d['id'] for d in docs}]
    overlap=[f for f in pool if f['query'] in evo_queries]
    holdout=_paired(state,skill,[f for f in pool if f['query'] not in evo_queries],rows)
    regressed=[c['query'] for c in holdout if c['baseline_hit'] and not c['candidate_hit']]
    source_text='\n'.join(c['text'] for c in rows)
    unsupported=[t for t in skill['terms'] if t not in source_text]
    released=sum(1 for k in state['skills'].values() if k['department']==skill['department'] and k['status'] in ('active','rolled_back','superseded') and k['id']!=skill['id'])
    max_step=max(1,4//(1+released)); step=abs(skill['top_k']-BASE_TOP_K)
    bound=binding(state,skill)
    gates=[
        _gate('protocol','协议一致',True,f'资料、样本与候选绑定哈希 {bound[:10]}；发布时再比对，任何一项变化都要重新回放'),
        _gate('samples','样本充足',len(details)>=3 and all(c['label_valid'] for c in details),
              f'{len(details)} 个不同问题，人工标注目标资料均有效' if len(details)>=3 and all(c['label_valid'] for c in details)
              else f'需要至少 3 个不同问题且目标资料仍有效，当前 {len(details)} 个'),
        _gate('evolution','进化集命中且不退化',details and all(c['candidate_hit'] and c['candidate_hit']>=c['baseline_hit'] for c in details),
              f"候选命中 {sum(c['candidate_hit'] for c in details)}/{len(details)}，基线 {sum(c['baseline_hit'] for c in details)}/{len(details)}"),
        _gate('holdout','留出集不退化',bool(holdout) and not regressed,
              (f'留出 {len(holdout)} 个问题，候选未丢失基线已命中的资料' if holdout else '留出集为空：只能证明对已选问题有效，未检验迁移')
              if not regressed else '以下留出问题基线命中、候选丢失：'+'；'.join(regressed[:3]),blocking=bool(holdout)),
        _gate('leakage','防泄漏',True,f'进化 {len(details)} 个与留出 {len(holdout)} 个问题文本无交集'
              +(f'；{len(overlap)} 条与进化集同问的反馈已排除出留出集' if overlap else '')),
        _gate('evidence','扩展词有依据',not unsupported,'全部扩展词能在当前有效资料中找到' if not unsupported else '资料中找不到：'+'、'.join(unsupported)),
        _gate('step','改动幅度',step<=max_step,f'top-k 与基线相差 {step}，本部门已发布 {released} 版，本轮允许 ≤{max_step}（越往后越小）'),
        _gate('reason','改动理由',bool(skill.get('reason')),skill.get('reason') or '未填写改动理由；建议写明针对哪类反馈',blocking=False),
    ]
    return dict(details=details,holdout=holdout,gates=gates,binding=bound,
                passed=all(x['passed'] for x in gates if x['blocking']))

def replay(state,sid,who):
    require(who,'editor','reviewer','operator')
    skill=state['skills'].get(sid)
    if not skill or skill['status'] not in ('draft','evaluated'): raise ValueError('只回放未发布候选')
    e=evaluate(state,skill);details=e['details']
    skill['replay']=dict(at=now(),sample_count=len(details),passed=e['passed'],details=details,binding=e['binding'],
        holdout=e['holdout'],gates=e['gates'],
        scope='确定性关键词召回回放；不代表生成准确率、神经重排收益或统计显著性',
        strict_improvements=sum(c['candidate_hit'] and not c['baseline_hit'] for c in details))
    skill['status']='evaluated'
    audit(state,'skill_replay',who['username'],skill_id=sid,passed=e['passed'])
    return skill

def _restorable(state,skill):
    """A previously released version can serve again only if its replay still matches current material."""
    if not skill.get('replay') or not skill['replay'].get('passed'): return '该版本没有通过的回放记录'
    if skill['replay']['binding']!=binding(state,skill): return '该版本回放时依据的资料或样本已变化，需要重新回放'
    failed=[x['label'] for x in evaluate(state,skill)['gates'] if x['blocking'] and not x['passed']]
    return '门控复核未通过：'+'、'.join(failed) if failed else None

def release(state,sid,who,action):
    require(who,'reviewer')
    skill=state['skills'].get(sid)
    if not skill: raise ValueError('候选不存在')
    if skill['author']==who['username']: raise PermissionError('候选发布需要另一位审核人')
    dept_active=[s for s in state['skills'].values() if s['status']=='active' and s['department']==skill['department'] and s['id']!=sid]
    if action=='rollback':
        if skill['status']!='active': raise ValueError('候选没有在运行')
        skill.update(status='rolled_back',last_rollout=skill['rollout'],rollout=0,rolled_back_at=now())
        # Return to the version that was serving right before this one, if it is still valid.
        previous=next((k for k in state['skills'].values() if k.get('superseded_by')==sid and k['status']=='superseded'),None)
        if previous:
            problem=_restorable(state,previous)
            if problem:
                skill['restore_note']=f"上一版本 v{previous.get('version') or 1} 未恢复：{problem}；当前回到基线"
            else:
                previous.update(status='active',rollout=previous.get('last_rollout') or 5,restored_at=now(),restored_by=who['username'])
                previous.pop('superseded_by',None)
                skill['restore_note']=f"已恢复上一版本 v{previous.get('version') or 1}，流量 {previous['rollout']}%"
                audit(state,'skill_restored',who['username'],skill_id=previous['id'],from_skill=sid,rollout=previous['rollout'])
        else:
            skill['restore_note']='没有在它之前运行的版本，回到基线'
    elif action=='restore':
        if skill['status'] not in ('rolled_back','superseded'): raise ValueError('只有已回滚或已被替代的版本可以恢复')
        if dept_active: raise ValueError('同部门已有运行中的策略，请先回滚它（回滚会自动恢复它的上一版本）')
        problem=_restorable(state,skill)
        if problem: raise ValueError(problem)
        skill.pop('superseded_by',None)
        skill.update(status='active',rollout=5,reviewer=who['username'],restored_at=now(),restored_by=who['username'])
    elif action=='canary':
        if skill['status']!='evaluated' or not skill['replay']['passed']: raise ValueError('回放门控未全部通过（至少三个不同且有人工目标标注的问题），不能灰度')
        if skill['replay']['binding']!=binding(state,skill): raise ValueError('资料、样本或候选发生变化，请重新回放')
        failed=[x['label'] for x in evaluate(state,skill)['gates'] if x['blocking'] and not x['passed']]
        if failed: raise ValueError('门控在发布时复核未通过：'+'、'.join(failed)+'；请重新回放')
        if dept_active:
            current=dept_active[0]
            if current['id']!=skill.get('parent'): raise ValueError('同部门已有灰度策略，且不是本候选的上一版本；请先回滚旧策略')
            # The new version replaces its parent; the parent is kept so rollback can return to it.
            current.update(status='superseded',superseded_by=sid,last_rollout=current['rollout'],rollout=0)
            audit(state,'skill_superseded',who['username'],skill_id=current['id'],by=sid)
        skill.update(status='active',rollout=5,reviewer=who['username'])
    elif action=='promote':
        if skill['status']!='active' or skill['replay']['binding']!=binding(state,skill): raise ValueError('策略或资料已变，请重新回放')
        metrics=skill_metrics(state,sid)
        if min(metrics[g]['n'] for g in ('control','treatment'))<5: raise ValueError('每组至少五个不同浏览器标识明确反馈后才允许扩量；不是实名用户或统计显著性证明')
        if metrics['treatment']['rate']<metrics['control']['rate']: raise ValueError('处理组低于基线，请先检查或回滚')
        steps=[5,20,50,100];skill['rollout']=steps[min(steps.index(skill['rollout'])+1,3)]
    else:
        raise ValueError('未知操作')
    audit(state,'skill_'+action,who['username'],skill_id=sid,rollout=skill['rollout'])
    return skill

def skill_metrics(state,sid):
    out={}
    for group in ('control','treatment'):
        users={f['owner']:f for f in state['feedback'].values() if f.get('skill_id')==sid and f.get('group')==group}
        out[group]={'n':len(users),'rate':sum(f['resolved'] for f in users.values())/len(users) if users else None}
    return out

def policy(state,owner_id,department):
    for skill in state['skills'].values():
        if skill['status']=='active' and skill['department'] in (department,'all'):
            # Superseded evidence invalidates a previously reviewed treatment immediately.
            if skill['replay']['binding']!=binding(state,skill): continue
            bucket=int(digest(owner_id+'|'+skill['id'])[:8],16)%100
            group='treatment' if bucket<skill['rollout'] else 'control'
            return skill,group
    return None,'baseline'

def dashboard(state):
    feedback=list(state['feedback'].values()); total=len(feedback)
    resolved=sum(f['resolved'] for f in feedback)
    conversations=list(state['conversations'].values())
    turns=[m for c in conversations for m in c['turns'] if m['role']=='assistant']
    rates=dict(resolution=resolved/total if total else None,feedback_coverage=total/len(turns) if turns else None)
    alerts=state.get('review_alerts',[])
    ordered=sorted(alerts,key=lambda a:a['at'],reverse=True)
    lessons=sorted(state.get('lessons',{}).values(),key=lambda k:k['created_at'],reverse=True)[:50]
    return dict(lessons=lessons,review_alerts=([a for a in ordered if a['status']=='open']+[a for a in ordered if a['status']!='open'])[:100],
        documents=[{k:v for k,v in d.items() if k not in ('chunks','text')} for d in state['documents'].values()],
        feedback=feedback,skills=[s|{'metrics':skill_metrics(state,s['id'])} for s in state['skills'].values()],audit=state['audit'][-50:],ledger=verify_ledger(state),
        metrics={'answered_turns':len(turns),'feedback_count':total,'resolved_count':resolved,**rates,
                 'categories':{k:sum(f['category']==k for f in feedback if not f['resolved']) for k in CATEGORIES},
                 'scope':'本空间实际保存记录；没有反馈不算解决；与历史离线评测及真实机构业务收益分开'},
        alerts=[{'level':'red','message':'已反馈问题的解决率低于 60%，请查看具体上下文。'}] if total>=5 and rates['resolution']<.6 else [])

'use strict'
const Scout = (() => {
  const el = id => document.getElementById(id)
  const stage = el('stage'), explore = el('explore')
  const source = () => el('source')?.value || 'Manual'
  const esc = s => String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
  const client = key => state.requests.find(r=>r.key===key)?.client || ''
  const person = alias => alias ? 'Engineer '+alias : 'Open'
  const ratio = c => c.matched+'/'+c.total
  const signed = n => n>0 ? '+'+n : String(n)
  const plural = n => Math.abs(n)===1 ? 'request' : 'requests'
  const describe = changes => changes.map(c=>client(c.key)+' · '+person(c.before)+' → '+person(c.after)).join('   /   ')
  const date = iso => new Date(iso+'T00:00:00+07:00').toLocaleDateString('en-US',{month:'short', day:'numeric',timeZone:'Asia/Ho_Chi_Minh'})
  const diffText = diff => diff.map(d=>d.field+' '+d.before+' → '+d.after).join(' · ')
  const duration = n => n+' day'+(Math.abs(n)===1?'':'s')
  const optionText = x => `Ask ${client(x.key)} about ${[x.delay ? date(x.start)+' (+'+duration(x.delay)+')' : '', x.skill ? 'making '+x.skill+' optional' : ''].filter(Boolean).join(' and ')}. ${person(x.alias)} could match${x.skill?'':' with all required skills'}.${x.gain?'':' Total coverage stays the same.'}`
  let state, screen, last, examples, current, patch, calculation, requestId=0
  let busy=false
  async function post(path, body) {
    const response=await fetch('/scout/'+path,{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body),signal:AbortSignal.timeout(6000)})
    const result=await response.json().catch(()=>null)
    if(!response.ok) throw Error(result?.detail || 'Refresh the desk and try again.')
    return result
  }
  function showError(dialog, message) { dialog.querySelector('.error').textContent=message }
  function inputs() {
    const kind=el('kind').value
    for(const [id,kinds] of Object.entries({who:['change','why','priority','minimum','compare'],
      engineer:['unavailable','earlier','why'],extra:['change'],start:['change','earlier'],
      ability:['change'],strength:['change'],protection:['privacy']})){
      el(id).parentElement.hidden=!kinds.includes(kind)
    }
    const both=el('who').querySelector('[value="both"]')
    if(both) {
      both.disabled=kind!=='change'
      if(both.disabled && both.selected)el('who').selectedIndex=0
    }
    el('run').textContent=screen?'Add to preview':'Run challenge'
  }
  function questions() {
    el('extra').value=el('start').value=el('ability').value=''
    el('kind').value='change'
    const rs=state.requests, target=rs.find(r=>!state.plan.optimized[r.key])||rs.at(-1)
    el('who').innerHTML=rs.map(r=>`<option value="${r.key}">${esc(r.client)}</option>`).join('')+
      (rs.length===2?'<option value="both">Both requests</option>':'')
    el('engineer').innerHTML=state.pool.map(e=>`<option>${e.alias}</option>`).join('')
    examples=[]
    if(target){
      const key=target.key
      el('who').value=screen?.key || key
      const alias=state.plan.optimized[key] || state.plan.optimized[rs[0].key]
      const skill=rs.flatMap(r=>r.preferred).find(s=>rs.some(r=>r.required.includes(s)))||target.required[0]
      examples.push(['Deadline',`Can ${target.client} wait just five days?`,{kind:'change',patch:{key,days:5}}])
      if(rs.length===2) examples.push(['Requirements',`What if both require ${skill}?`,{kind:'change',patch:{key:'both',skills:{[skill]:'required'}}}])
      if(alias)examples.push(['Availability',`What if we lose Engineer ${alias}?`,{kind:'unavailable',alias}])
      const blocked=state.pool.find(e=>e.busy)
      examples.push(['Decision',blocked?`Why not Engineer ${blocked.alias}?`:'Why optimize?',blocked?{kind:'why',key,alias:blocked.alias}:{kind:'optimize'}])
      examples.push(['Negotiation','What is the smallest concession?',{kind:'minimum',key}])
    }
    examples.push(['Privacy','Can we share personal details?',{kind:'privacy',protection:'identity'}])
    el('examples').innerHTML=examples.map(([category,label],i)=>`<button data-example="${i}"><span>${category}</span>${esc(label)}</button>`).join('')
    inputs()
  }
  function forecast(label,c,tone='') {
    return `<div class="forecast ${tone}"><span>${label}</span><b>${ratio(c)}</b>${c.percent}% matched</div>`
  }
  function render(result, open=false) {
    screen=result
    last=JSON.stringify(result)
    if(!result && !open){stage.close();return}
    const stale=result?.stale
    el('status').textContent=stale?'Out of date':result?'Hypothetical preview · '+result.source:'Choose a simulation'
    showError(stage,'')
    el('suggestions').hidden=!!result
    el('custom').hidden=!!stale
    el('custom').open=false
    el('stageActions').hidden=!result
    el('next').hidden=el('undo').hidden=!!stale
    el('recover').hidden=!result?.recovery
    let html=''
    if(stale) html='<h2>Live data changed</h2><p>Recalculate this scenario before using its results.</p><button id="recalculate">Recalculate</button>'
    else if(result) {
      const x=result, a=x.current?.coverage, b=x.projected?.coverage, recovery=x.recovery
      html=`<h2>${esc(x.title)}</h2>`
      if(a) {
        html+=`<p class="hint">${esc(x.assumptions.join(' · ') || 'Current requirements and availability')}</p>`
        const delta=b.matched-(x.previous || x.first || a).matched
        const tone=delta<0?'loss':delta>0?'win':'hint'
        let stats=forecast('Live optimized',a)
        const compare=x.presets && recovery && !x.previous
        if(x.first)stats+=forecast('First come',x.first,x.first.matched<b.matched?'loss':'hint')
        if(x.previous)stats+=forecast('Previous preview',x.previous,x.previous.matched<a.matched?'loss':'hint')
        if(compare)stats+=forecast('With concession',recovery.coverage,'win')
        else stats+=forecast(x.first?'Optimized':x.previous && delta>0 && !x.gain?'Recovered':'Projected',b,tone)
        if(recovery && !x.previous && !x.first && x.gain<0)stats+=forecast('Possible recovery',recovery.coverage,'win')
        html+=`<div class="forecasts">${stats}</div>`
        if(x.previous)html+=`<p>Previous · ${esc(x.previous_title)}</p>`
        const relative=x.previous?' vs previous':x.first?' vs first come':''
        const change=compare?'Recommended change · +'+recovery.gain+' matched':
          delta?signed(delta)+' '+plural(delta)+' matched'+relative:'No change in total matches'+relative
        html+='<p class="outcome"><strong class="'+(compare?'win':tone)+'">'+change+'</strong> '+
          esc(describe(compare?recovery.changed:x.changed))+'</p>'
        if(x.presets)html+=`<div class="ladder">${x.presets.filter(r=>[3,5,7].includes(r.days)).map(r=>`<span>+${r.days} days <b>${ratio(r.coverage)}</b></span>`).join('')}</div>`
      }
      html+=`<p class="why">${esc(x.explanation)}</p>`
      if(recovery)html+=`<p class="win">${esc(optionText(recovery))}</p>`
      else if(x.remaining && Object.keys(x.remaining).length && ['change','unavailable','minimum','compare'].includes(x.kind))
        html+='<p class="loss">No tested concession restores the unmatched requests.</p>'
      if(x.options?.length>1 && x.kind==='minimum')html+=`<p>Alternative · ${esc(optionText(x.options[1]))}</p>`
      if(x.projected && !x.differences.some(d=>d.field!=='Start date') && x.kind==='change')
        html+='<p>Required skills preserved.</p>'
    }
    el('stageResult').innerHTML=html
    questions()
    if(!stage.open)stage.showModal()
    stage.scrollTop=0
  }
  async function command(action, question, dialog=stage, open=false){
    if(busy)return
    busy=true
    showError(dialog,'')
    try {
      const result=await post('challenge',{action,question,version:state.version,source:source()})
      if(dialog===stage)render(result,open)
      else {
        screen=result
        dialog.querySelector('.error').textContent=result?'Preview ready for the board in this browser session.':'Audience board is live.'
      }
    }catch(e){showError(dialog,e.message)}
    finally{busy=false}
  }
  function makePatch(key, days, start, skill, rule) {
    const patch={key}
    if(el(days).value!=='')patch.days=Number(el(days).value)
    if(el(start).value)patch.start=el(start).value
    if(el(skill).value)patch.skills={[el(skill).value]:el(rule).value.toLowerCase()}
    return patch
  }
  for(const [a,b] of [['extra','start'],['days','date']]){
    if(el(a)){
      el(a).oninput=()=>{el(b).value=''}
      el(b).oninput=()=>{el(a).value=''}
    }
  }
  el('kind').onchange=inputs
  el('challenge').onclick=()=>{if(state)render(screen,true)}
  el('examples').onclick=e=>{
    const btn=e.target.closest('[data-example]')
    if(btn)command('start',examples[btn.dataset.example][2])
  }
  el('run').onclick=()=>{
    const kind=el('kind').value, key=el('who').value
    const q={kind}
    if(kind==='change')q.patch=makePatch(key,'extra','start','ability','strength')
    if(['why','minimum','compare','priority'].includes(kind))q.key=key
    if(['unavailable','earlier','why'].includes(kind))q.alias=el('engineer').value
    if(kind==='earlier')q.date=el('start').value
    if(kind==='privacy')q.protection=el('protection').value
    command(screen?'follow':'start',q)
  }
  el('stageResult').onclick=e=>{if(e.target.id==='recalculate')command('recalculate')}
  el('live').onclick=()=>command('clear')
  stage.oncancel=e=>{e.preventDefault();command('clear')}
  el('another').onclick=()=>command('clear',null,stage,true)
  el('undo').onclick=()=>command('undo',null,stage,true)
  el('next').onclick=()=>{el('custom').open=true;el('kind').focus();el('custom').scrollIntoView({block:'nearest'})}
  el('recover').onclick=()=>{
    const x=screen.recovery
    command('follow',{kind:'change',patch:{key:x.key,start:x.start,skills:x.skill?{[x.skill]:'preferred'}:{}}})
  }
  function sync(d) {
    if(busy)return
    const changed=state && d.version!==state.version
    state=d
    if(explore?.open && changed)invalidate('Live data changed. Close and reopen the preview.')
    if((!explore || stage.open) && JSON.stringify(d.presentation)!==last)render(d.presentation)
    else if(stage.open && !screen && changed)questions()
    if(explore)screen=d.presentation
    if(!stage.open)el('challenge').textContent=screen && explore?'View challenge':'Challenge Dot'
  }
  function invalidate(message='') {
    requestId++
    calculation=null
    el('result').replaceChildren()
    el('project').disabled=el('clarify').disabled=true
    el('draft').hidden=true
    showError(explore,message)
  }
  async function calculate(input) {
    invalidate()
    const id=requestId
    try {
      const x=await post('preview',input)
      if(id!==requestId)return
      if(x.version!==state.version || x.version!==current.version)throw Error('Live data changed. Reopen What if?')
      calculation=x
      patch=input
      const k=current.key
      const best=x.options[0]
      const gained=x.newly_eligible[k].map(person).join(', ')
      const lost=x.lost_eligibility[k].map(person).join(', ')
      const rows=x.presets.map(r=>`<tr><td>${r.days?'+'+duration(r.days):'Live'} · ${date(r.start)}</td><td>${ratio(r.coverage)}</td><td>${person(r.alias)}${r.newly_eligible.length===1 && r.alias===r.newly_eligible[0]?' · newly eligible':r.newly_eligible.length?' · '+r.newly_eligible.map(person).join(', ')+' newly eligible':''}</td></tr>`).join('')
      const blockers=x.remaining[k]?.map(m=>person(m.alias)+' · '+m.reasons.join(' · ')) || []
      const info=[gained && gained+' newly eligible',lost && lost+' no longer eligible',describe(x.changed)].filter(Boolean)
      el('result').innerHTML=`<h3>${ratio(x.current.coverage)} → ${ratio(x.projected.coverage)} projected · ${person(x.projected.assignments[k])}</h3>
        <p class="hint">${esc(diffText(x.diff)||'Live constraints')}</p>
        <p>${esc(info.join(' · ')||'No assignment change')}</p>
        ${best?`<p class="win">${esc(optionText(best))} <button id="useBest">Preview option</button></p>`:''}
        ${x.options.slice(1).map(o=>`<p>Alternative · ${esc(optionText(o))}</p>`).join('')}
        ${blockers.length?'<details><summary>Remaining blockers</summary>'+blockers.map(t=>'<p>'+esc(t)+'</p>').join('')+'</details>':''}
        <table><thead><tr><th>Date only</th><th>Matched</th><th>Assignment</th></tr></thead><tbody>${rows}</tbody></table>`
      el('clarify').disabled=!x.clarification && !best
      el('project').disabled=false
      if(best)el('useBest').onclick=()=>{
        el('days').value=''
        el('date').value=best.start
        if(best.skill){el('skill').value=best.skill;el('rule').value='Preferred'}
        calculate({...input,days:undefined,start:best.start,skills:{...input.skills,...(best.skill?{[best.skill]:'preferred'}:{})}})
      }
    }catch(e){if(id===requestId)showError(explore,e.message)}
  }
  if(explore){
    document.querySelectorAll('[data-preview]').forEach(btn=>btn.onclick=()=>{
      if(!state)return
      const r=state.requests.find(r=>r.key===btn.dataset.preview)
      if(!r)return location.reload()
      current={...r,version:state.version}
      el('requestSummary').textContent=`${r.client} · ${r.level} · ${r.required.join(' + ')} · ${r.start}${r.preferred.length?' · Prefers '+r.preferred.join(', '):''}`
      el('days').value=el('date').value=el('skill').value=''
      el('rule').value='Preferred'
      el('presets').innerHTML=[1,3,5,7,14].map(n=>`<button data-days="${n}">+${n} day${n===1?'':'s'}</button>`).join('')
      explore.showModal()
      calculate({key:r.key})
    })
    explore.oninput=()=>invalidate('Calculate to see the new result.')
    el('presets').onclick=e=>{
      if(e.target.dataset.days){
        el('date').value=''
        el('days').value=e.target.dataset.days
        el('calculate').click()
      }
    }
    el('calculate').onclick=()=>calculate(makePatch(current.key,'days','date','skill','rule'))
    el('project').onclick=()=>command('start',calculation.diff.length?{kind:'change',patch}:{kind:'compare',key:current.key},explore)
    el('clearPreview').onclick=()=>command('clear',null,explore)
    el('clarify').onclick=()=>{
      const best=calculation.options[0]
      el('draft').hidden=false
      el('draft').textContent='Unsent draft · '+(calculation.clarification ||
        `Hello ${current.client} team, would ${best.delay?'a start by '+best.start:''}${best.delay&&best.skill?' and ':''}${best.skill?'making '+best.skill+' optional':''} work for you? All other requirements would stay the same.`)
      el('draft').scrollIntoView({block:'center'})
    }
    document.querySelectorAll('[data-close]').forEach(btn=>btn.onclick=()=>btn.closest('dialog').close())
  }
  return {sync,post,el,esc,showError,source,describe,ratio,person,get state(){return state}}
})()

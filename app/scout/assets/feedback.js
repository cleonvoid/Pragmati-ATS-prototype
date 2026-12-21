'use strict'
;(() => {
  const {el,esc,post,source,showError,describe,ratio,person}=Scout
  const panel=el('feedback'), selectors=panel.querySelectorAll('[data-skill]')
  const checked=id=>Array.from(el(id).querySelectorAll(':checked'),box=>box.value)
  let key, revision, review, sending=false
  const toggle=editing=>{el('editor').hidden=!editing;el('reviewed').hidden=editing}
  document.querySelectorAll('[data-feedback]').forEach(button=>button.onclick=()=>{
    if(!Scout.state)return
    key=button.dataset.feedback
    revision=Number(button.dataset.revision)
    const r=Scout.state.requests.find(t=>t.key===key)
    if(!r)return location.reload()
    review=null
    toggle(true)
    showError(panel,'')
    el('reference').textContent=`${r.client} · Revision ${revision} · ${source()} input · ${r.start}`
    el('newDate').value=''
    el('message').selectedIndex=0
    panel.querySelectorAll('input[type=checkbox]').forEach(box=>box.checked=false)
    selectors.forEach(select=>{
      select.selectedIndex=0
      const skill=select.dataset.skill
      select.options[0].textContent=r.required.includes(skill)?'Keep required':r.preferred.includes(skill)?'Keep preferred':'No change'
    })
    panel.showModal()
  })
  function display(x) {
    review=x.review
    const rows=x.diff.map(d=>`<tr><td>${esc(d.field)}</td><td>${esc(d.before)}</td><td>${esc(d.after)}</td></tr>`).join('')
    const gained=x.newly_eligible[key].map(person).join(', ')
    const lost=x.lost_eligibility[key].map(person).join(', ')
    el('diff').innerHTML=`<h3>Proposed changes · ${esc(x.message)}</h3>
      ${rows?`<table><thead><tr><th>Requirement</th><th>Before</th><th>Proposed</th></tr></thead><tbody>${rows}</tbody></table>`:'<p>No requirement changes.</p>'}
      <strong>Unchanged</strong><p>${esc(x.unchanged.join(' · '))}</p>
      ${x.protected.length?`<p class="blocked">Blocked by privacy policy · ${esc(x.protected.join(', '))}. Offer a mediated introduction.</p>`:''}
      ${x.ambiguous.length?`<p class="loss">Clarify before applying · ${esc(x.ambiguous.join(', '))}</p>`:''}
      <strong class="hint">Projected matches · ${ratio(x.current.coverage)} → ${ratio(x.projected.coverage)}</strong>
      <p>${esc([gained && gained+' newly eligible',lost && lost+' loses eligibility',describe(x.changed)].filter(Boolean).join(' · ')||'No assignment change')}</p>
      ${x.supersedes?'<p class="loss">This replaces the current proposal and withdraws any pending review. Fresh approval will be required.</p>':''}
      <p>Requirements only. No email, sharing approval or placement.</p>`
    el('confirm').disabled=!x.confirmable
    toggle(false)
    panel.scrollTop=0
    el('edit').focus()
  }
  async function act(action){
    if(sending)return
    sending=true
    showError(panel,'')
    try {
      if(action==='preview'){
        const skills={}
        selectors.forEach(select=>{if(select.value)skills[select.dataset.skill]=select.value})
        const patch={key,skills,start:el('newDate').value||null}
        const run=document.querySelector('input[name=run]').value
        display(await post('requirements/preview',{run,revision,patch,source:source(),message:el('message').value,
          protected:checked('protected'),ambiguous:checked('ambiguous')}))
      } else if(action==='confirm'){
        await post('requirements/confirm',{review,confirmed:true})
        location.reload()
      } else {
        if(review)await post('requirements/discard',{review})
        review=null
        if(action==='edit')toggle(true)
        else panel.close()
      }
    } catch(e){
      if(action==='dismiss')panel.close()
      else showError(panel,e.message)
    } finally{sending=false}
  }
  el('review').onclick=()=>act('preview')
  el('edit').onclick=()=>act('edit')
  el('confirm').onclick=()=>act('confirm')
  panel.querySelectorAll('[data-dismiss]').forEach(button=>button.onclick=()=>act('dismiss'))
  panel.oncancel=e=>{e.preventDefault();act('dismiss')}
})()

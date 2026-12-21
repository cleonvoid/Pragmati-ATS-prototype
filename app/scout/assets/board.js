'use strict'
const $ = id => document.getElementById(id)
// Escape projected values where they enter markup. Inline SVG and layout are fixed here.
const entities = {'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}
const esc = value => String(value).replace(/[&<>"']/g, c => entities[c])
const paths = {
  case: 'M3 7h18v13H3z M8 7V4h8v3M3 12q9 4 18 0M12 12v3',
  person: 'M15.5 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0M5 21v-2a7 5 0 0 1 14 0v2',
  team: 'M14 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M2 21v-2a7 5 0 0 1 14 0v2M17 4q6 3 0 7M19 15q4 1 3 6',
  match:'M4 5h4q2 0 4 6t4 7h5m-3-3 3 3-3 3M4 18h4q1 0 2-3m4-7q1-3 3-3h4m-3-3 3 3-3 3',
  eye:'M2 12Q12-4 22 12 12 28 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  chart:'M12 3a9 9 0 1 0 9 9h-9zM16 2v6h6a9 9 0 0 0-6-6',
  check:'m5 12 4 4L19 6', down:'m5 12 7 7 7-7M12 4v14', arrow:'M4 12h15m-6-6 6 6-6 6',
  calendar:'M4 5h16v16H4zM8 3v4m8-4v4M4 10h16',
  alert:'m12 3 10 18H2zM12 9v5m0 3v.1',
  inbox:'M3 5h18v14H3zM3 6l9 7 9-7',
  target:'M21 12a9 9 0 1 1-9-9M17 12a5 5 0 1 1-5-5m0 5 9-9m-4 0v4h4',
  expand:'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  collapse:'M9 4v5H4m16 0h-5V4m0 16v-5h5M4 15h5v5',
  lock:'M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3m-4 5v2',
  mail:'M3 6h18v13H3zM3 6l9 7 9-7',
  spark:'M12 3q0 9 9 9-9 0-9 9 0-9-9-9 9 0 9-9ZM20 2v5M17.5 4.5h5',
  right:'m9 5 7 7-7 7', pause:'M8 6v12m8-12v12',
}
const icon = key => '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+paths[key]+'"/></svg>'
const brand = key => key==='lotus'
  ? '<svg class="lotus" viewBox="0 0 40 40" aria-hidden="true"><path d="M20 4Q9 17 20 29Q31 17 20 4" fill="#e6d6ff"/><path d="M5 12Q6 30 20 32Q18 17 5 12M35 12Q34 30 20 32Q22 17 35 12" fill="#bb99ff"/><path d="M1 22Q4 36 19 34Q9 27 1 22M39 22Q36 36 21 34Q31 27 39 22" fill="#9872ec"/></svg>'
  : '<svg class="mekong" viewBox="0 0 40 40" aria-hidden="true"><path d="M3 24 14 6l6 10-5 8-1-2-6 10z" fill="#85d5ff"/><path d="M12 32 27 7l10 17-5 8-5-9-5 9z" fill="#609bff"/></svg>'
const when = iso => new Date(iso+'T00:00:00+07:00').toLocaleDateString('en-US',{month:'short', day:'numeric',timeZone:'Asia/Ho_Chi_Minh'})
const time = iso => iso.slice(11,19)
let data, mode='optimized', last='', focusKey=null
const client = key => data.requests.find(r=>r.key===key)?.client || ({lotus:'Lotus Test Co.',mekong:'Mekong Finance'})[key] || ''
const chips = skills => skills.filter(s=>s!=='Kubernetes'||!skills.includes('Production Kubernetes')).map(s=>'<span'+(s===data.plan.impact.decisive[0]?.skill?' class="scarce"':'')+'>'+(s==='Production Kubernetes'?'K8s · Prod':esc(s))+'</span>').join('')
function metrics() {
  const m=data.metrics
  const values=[['case','Active requests',m.active],['team','Available engineers',m.available],['match','Eligible matches',m.eligible],
    ['eye','Monitoring',m.monitored],['clock','Pending approval',m.pending],['chart','Coverage',m.active ? Object.keys(data.plan[mode]).length+'<small> / '+esc(m.active)+'</small>' : '—']]
  $('metrics').innerHTML=values.map(([symbol,label,value])=>'<div><span>'+icon(symbol)+label+'</span><strong>'+(symbol==='chart'?value:esc(value))+'</strong></div>').join('')
}
function nextStep(r) {
  return ({'Match found':'Prepare proposal','Awaiting approval':'Review in Dot','Monitoring':'Watch for a match',
    'Clarification':'Confirm requirements','Approved':'Issue private review','Awaiting response':'Check client review',
    'Proposal sent':'Await client feedback','Accepted':'Recruiter follow-up','Needs review':'Review reservation'})[r.status]
}
function requestCard(r) {
  const waiting = ['Monitoring','Clarification','Needs review'].includes(r.status)
  const status = mode==='baseline' && !data.plan.baseline[r.key] && data.plan.optimized[r.key] ? 'Unfilled' : r.status
  const n = r.exact.length
  return `<button class="client tile" data-inspect="${esc(r.key)}">
    <span class="name">${brand(r.key)}<b>${esc(r.client)}</b><em class="${waiting || status==='Unfilled'?'amber':''}">${esc(status)}</em></span>
    <span class="role">${esc(r.level)} ${r.required.includes('Go')?'Go ':''}engineer <i></i> ${icon('calendar')}${when(r.start)}</span>
    <span class="chips">${chips(r.required)}</span>
    <span class="foot">${status==='Needs review'?'Hold retained':n?n+' exact '+(n===1?'match':'matches'):'No exact match'} · ${status==='Unfilled'?'Compare allocation':nextStep(r)} <time title="Last update, ICT">${esc(time(r.updated).slice(0,5))}</time>${icon('right')}</span>
  </button>`
}
function engineer(r, alias) {
  if (r.status === 'Needs review') {
    return `<button class="tile idle" data-inspect="${esc(r.key)}">${icon('lock')}
      <b>Engineer ${esc(data.plan.holds[r.key])} on hold</b><span>Requirements no longer met</span></button>`
  }
  const alternative = r.alternatives[0]
  const fallback = !alias && !r.clarify && !r.exact.length && alternative
  const profile = data.pool.find(e=>e.alias===(alias || fallback?.alias))
  if (!profile) {
    const reason = r.clarify?'Waiting for clarification':r.exact.length?'Shared engineer assigned elsewhere':'Monitoring availability'
    return `<button class="tile idle" data-inspect="${esc(r.key)}">${icon('eye')}<b>No assignment</b><span>${esc(reason)}</span></button>`
  }
  const late= fallback && fallback.late
  const note = late ? '+'+late+' days' : fallback ? 'Verify skills' : 'Eligible'
  const hint = late ? (r.flexible?'Confirm ':'Ask about ')+when(profile.date) : fallback ? fallback.concessions.join(' · ') :
    data.plan.holds[r.key] ? 'Reserved for review' : data.plan.contested.includes(alias) ? 'Eligible for both clients' : 'All requirements met'
  return `<button class="engineer tile ${fallback?'alternative':''}" data-inspect="${esc(r.key)}">
    <span class="name"><span class="avatar">${icon('person')}</span><b>Engineer ${esc(profile.alias)}</b><em class="${fallback?'amber':''}">${esc(note)}</em></span>
    <span class="role">${esc(profile.level)} · Available ${when(profile.date)}</span>
    <span class="chips">${chips(profile.skills.filter(s=>s!=='Production Kubernetes'||r.required.includes(s)))}</span>
    <span class="foot">${icon(fallback?'clock':'check')}${esc(hint)}</span>
  </button>`
}
function renderMap(){
  const p = data.plan
  const count = data.requests.length
  const x=p.impact
  $('impact').hidden=!(x.gain || x.preference_gain)
  $('impact').innerHTML=x.gain ? `<b>+${x.gain} request${x.gain===1?'':'s'} matched</b>
    <strong>${x.before.percent}% → ${x.after.percent}% coverage</strong>
    <span>${esc(x.decisive[0]?.skill || 'Shared capacity')}</span>` : esc(x.explanation)
  $('comparison').innerHTML = [['baseline','First come'],['optimized','Optimized']].map(([key,label])=>
    `<button data-mode="${key}" aria-pressed="${mode===key}">${label} <b>${Object.keys(p[key]).length} / ${count}</b></button>`).join('')
  if(!count) $('comparison').replaceChildren()
  const shown = new Set()
  const links = []
  $('routes').innerHTML=data.requests.map((r,i)=>{
    const alias=p[mode][r.key]
    const other = r.status!=='Needs review' && !alias && !r.clarify && !r.exact.length && r.alternatives[0]
    if(r.status==='Needs review') shown.add(p.holds[r.key])
    else if(alias||other) shown.add(alias||other.alias)
    if(count===2 && alias && p.contested.includes(alias)) links.push(i)
    const style=alias?'exact':other?'possible':'unfilled'
    return `<div class="pair ${style} ${x.changed.some(c=>c.key===r.key)?'changed':''} ${x.additional.includes(r.key)?'gained':''}">${requestCard(r)}
    <div class="connector"><span>${icon(alias?'check':other?'clock':'pause')}</span></div>${engineer(r,alias)}</div>`
  }).join('') || '<div class="empty">No active requests. Waiting for a client brief.</div>'
  if(links.length) $('routes').insertAdjacentHTML('beforeend',
    `<svg class="cross ${links[0]===0?'up':''}" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><path d="M0 0C53 0 47 100 100 100"/></svg>`)
  $('reserves').innerHTML=data.pool.filter(e=>!shown.has(e.alias)).map(e=>{
    const reason = e.busy?'Already submitted':!e.free?'On project':!e.date?'Unknown date':Object.values(p.holds).includes(e.alias)?'Reserved':'Available '+when(e.date)
    return `<span>${icon(e.busy?'lock':e.free?'calendar':'case')} <b>Engineer ${esc(e.alias)}</b> ${esc(reason)}</span>`
  }).join('')
}
function brief() {
  const {plan:p,metrics:m,requests:rs} = data
  const waiting=rs.find(r=>r.status==='Monitoring'), change=rs.find(r=>r.privacy)
  const alt=waiting?.alternatives[0]
  const problem=rs.find(r=>r.status==='Needs review')
  const accepted=rs.find(r=>r.status==='Accepted')
  let title='Watching the bench', text='The ATS will recheck open requests when staffing conditions change.'
  if (problem) {
    title='Review the hold on Engineer '+p.holds[problem.key]
    text=problem.client+' accepted the profile, but eligibility changed. Confirm availability or release the hold before offering a replacement.'
  } else if (accepted) {
    title=accepted.client+' accepted Engineer '+p.holds[accepted.key]
    text='Guest review complete. Placement still needs a recruiter decision.'
  } else if(change) {
    title='Personal contact details stay private'
    text=(p.optimized[change.key]?'Verified the revised requirements. ':'Rechecking the revised requirements. ')+'Offer a mediated introduction and ask for approval.'
  } else if (mode==='baseline' && m.coverage>Object.keys(p.baseline).length){
    title='First come leaves '+(m.active-p.impact.before.matched)+' unmatched'
    text=p.impact.explanation
  } else if (m.pending) {
    title=m.pending+(m.pending===1?' proposal needs':' proposals need')+' recruiter approval'
    text='Review the anonymous profile, recipient and message in Dot before sharing.'
  } else if (rs.some(r=>r.status==='Approved')) {
    title='Ready for private handoff'
    text='Issue the approved review once. Only the intended reviewer should open the link.'
  } else if (m.coverage>Object.keys(p.baseline).length) {
    title=p.impact.remaining.length ? p.impact.remaining.length+' still unmatched' : 'Every request has a match'
    text=p.impact.explanation
  } else if(waiting && alt?.late && !alt.missing.length && !alt.unverified.length) {
    title=waiting.flexible?'Confirm a start date with '+waiting.client:'A '+alt.late+'-day shift opens another option'
    const gap = waiting.alternatives.find(m=>m.unverified.length && !m.late && !m.missing.length)
    text=waiting.flexible ? 'The client is flexible. Confirm '+when(alt.available)+' for Engineer '+alt.alias+' before changing the deadline.' :
      gap ? 'Engineer '+gap.alias+' lacks verified '+gap.unverified.join(', ').toLowerCase()+' experience. Ask '+waiting.client+' if '+when(alt.available)+' works for Engineer '+alt.alias+'.' :
      'Ask '+waiting.client+' about '+when(alt.available)+'. Engineer '+alt.alias+' meets every skill requirement. Keep monitoring for '+when(waiting.start)+'.'
  } else if (rs.some(r=>r.status==='Awaiting response'||r.status==='Proposal sent')) {
    title='Waiting for the client’s review'
    text='Track feedback through the ATS. Only the intended reviewer should open the private link.'
  } else if(waiting) {
    title='Watching for a qualified engineer'
    text=alt?'Engineer '+alt.alias+' needs a clarification. '+alt.concessions.join('. ')+'.':'No uncommitted engineer currently meets every constraint.'
  } else if(m.coverage){
    title=m.coverage===1?'One request has a match':'Every request has a match'
    text='Review the suggested allocation in Dot. An explicit decision is required before sharing.'
  }
  $('brief').innerHTML=`<div class="dotIcon">${icon('spark')}</div><div><strong>Dot briefing</strong><h3>${esc(title)}</h3><p>${esc(text)}</p></div>`
}
function timeline(events, expanded=false){
  return events.slice().reverse().map(e=>{
    const warning=/Monitoring|Conflict detected|expired|withdrawn|declined|invalidated|needs review/.test(e.kind)
    const good=/match|approved|improved|available|accepted|protected/.test(e.kind)
    const symbol=warning?(e.kind==='Monitoring'?'eye':'alert'):e.kind==='New match'?'target':e.kind==='Request received'?'mail':
      e.kind==='Allocation improved'?'match':e.kind==='Engineer available'?'person':good?'check':'clock'
    return `<article class="${warning?'warn':good?'good':''}"><span class="marker">${icon(symbol)}</span>
    <div><div class="meta">${esc(e.source)}${expanded?' · '+esc(e.status):''} <time>${esc(time(e.at))}</time></div><b>${esc(e.kind)}</b>
    <p>${e.key && e.kind!=='Request received'?esc(client(e.key))+' · ':''}${esc(e.text)}</p></div></article>`
  }).join('') || '<p>Waiting for activity.</p>'
}
function inspect(key) {
  focusKey=key
  const r = data.requests.find(r=>r.key===key)
  if(!r) $('detail').innerHTML='<h2>Activity history · ICT</h2>'+timeline(data.events, true)
  else $('detail').innerHTML=`<h2>${esc(r.client)}</h2><p>${esc(r.status)} · ${nextStep(r)} · Updated ${esc(time(r.updated))} ICT</p>
  <p>Required by ${when(r.start)} · ${esc(r.level)} · ${esc(r.required.join(', '))}<br>Preferred · ${esc(r.preferred.join(', ')||'None')}</p>`+
  data.plan.matrix[key].map(m=>`<section><b>Engineer ${esc(m.alias)} · ${m.exact?'Eligible':m.alternative?'Alternative':'Excluded'}</b>
  <p>Verified · ${esc(m.satisfied.concat(m.preferred).join(', ')||'None')}</p>
  ${m.unverified.length?'<p>Unverified · '+esc(m.unverified.join(', '))+'</p>':''}
  ${m.missing.length?'<p>Missing · '+esc(m.missing.join(', '))+'</p>':''}
  <p>${esc(m.blockers.concat(m.concessions).join(' · ')||'Available '+when(m.available))}</p></section>`).join('')
  if(!document.querySelector('dialog').open)document.querySelector('dialog').showModal()
}
document.addEventListener('click',e=>{
  const modeButton=e.target.closest('[data-mode]'), tile=e.target.closest('[data-inspect]')
  if(modeButton){mode=modeButton.dataset.mode;metrics();renderMap();brief()
    if(mode==='optimized' && data.plan.impact.gain) $('metrics').lastElementChild.classList.add('lift')
    $('comparison').querySelector('[aria-pressed=true]').focus()}
  if(tile) inspect(tile.dataset.inspect)
})
$('history').onclick=()=>{if(data)inspect('history')}
$('fullscreen').innerHTML=icon('expand')
$('fullscreen').onclick=async()=>{
  try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen()}
  catch { $('fullscreen').title='Use your browser’s fullscreen command' }
}
document.addEventListener('fullscreenchange',()=>{
  $('fullscreen').innerHTML=icon(document.fullscreenElement?'collapse':'expand')
  $('fullscreen').setAttribute('aria-label',$('fullscreen').title=document.fullscreenElement?'Exit fullscreen':'Enter fullscreen')
})
function health(ok,label){
  $('health').className=ok?'online':'offline'
  $('health').textContent=label
}
async function sync(){
  try{
    const res=await fetch('/scout/state',{signal:AbortSignal.timeout(3000)})
    if(!res.ok)throw Error([401,403].includes(res.status)?'Sign in again':'Sync paused')
    const d=await res.json()
    health(d.monitor,d.monitor?'Monitoring on':'Monitor paused')
    $('sync').textContent='Synced '+time(d.synced)+' ICT'
    Scout.sync(d)
    const mark=d.version+'-'+d.events.at(-1)?.at
    if(last!==mark){
      if(data && d.events[0]?.at !== data.events[0]?.at) mode="optimized"
      data=d
      metrics();renderMap();brief()
      $('activity').innerHTML=timeline(d.events)
      if (document.querySelector('dialog').open) inspect(focusKey)
      last=mark
    }
  }catch(e){health(false,e.message==='Sign in again'?e.message:'Sync paused')}
  setTimeout(sync,750)
}
sync()

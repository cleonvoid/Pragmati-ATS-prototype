const sync = document.querySelector('#sync')
const version = Number(document.querySelector('[data-version]').dataset.version)
async function checkDesk() {
  try {
    const response = await fetch('/scout/state', {signal: AbortSignal.timeout(3000)})
    if (!response.ok) throw Error()
    const state = await response.json()
    Scout.sync(state)
    const changed = state.version !== version
    const editing = document.querySelector('dialog[open], details[open], input:focus, textarea:focus, select:focus, input[type=checkbox]:checked:not([checked])')
    if (changed && !editing && !document.body.dataset.dirty) return location.reload()
    sync.textContent = (changed ? 'New activity — refresh status' : state.monitor ? 'Monitoring active' : 'Monitor reconnecting') +
      ' · Synthetic data only · No automatic email'
  } catch { sync.textContent = 'Disconnected — check the local service or sign in again' }
  setTimeout(checkDesk, 1200)
}
document.addEventListener('input', e => {if(!e.target.closest('dialog, #source')) document.body.dataset.dirty = '1'})
checkDesk()

const simulator = document.querySelector('#sim')
async function checkSimulator() {
  try {
    const result = await fetch('/healthz',{signal: AbortSignal.timeout(2000)})
    simulator.textContent = (await result.json()).erp_simulator ? 'ERP simulator online' : 'ERP simulator offline'
  } catch { simulator.textContent = 'ERP status unknown' }
  setTimeout(checkSimulator, 10000)
}
if (simulator) checkSimulator()

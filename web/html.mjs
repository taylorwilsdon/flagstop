import {describeModel, modelName} from './models.mjs'

export const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))

const paths = {
  branch:'M6 3v12m3 3a3 3 0 1 1-6 0 3 3 0 1 1 6 0ZM21 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0Zm-3 3c0 8-9 3-11 6',
  pull:'M5 8v8M7.5 5.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Zm0 13a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Zm14 0a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0ZM19 16V9q0-4-4-4h-4m3-3-3 3 3 3',
  trees:'M3 3h7v6H3zM14 15h7v6h-7zM6 9v7q0 2 2 2h6M14 6h7v5',
  mac:'M5 4h14a1 1 0 0 1 1 1v11H4V5a1 1 0 0 1 1-1ZM2 19h20',
  refresh:'M20 10a8 8 0 1 0-1.8 7M20 4v6h-6',
  keyboard:'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2ZM6 9h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M6 12h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M8 15h8',
  moon:'M20.6 14.4A9 9 0 0 1 9.6 3.4a9 9 0 1 0 11 11Z',
  sun:'M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5',
  filter:'M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2 2 0 1 1-4 0 2 2 0 0 1 4 0Zm6 10a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z',
  search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6',
  folder:'M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V7Zm0 3h18',
  wrench:'M21 7.5a6 6 0 0 1-7.7 6L6 20.8A2.1 2.1 0 0 1 3 17.8l7.3-7.3a6 6 0 0 1 7-7.9L13.5 6.4l.8 3.2 3.2.8 3.3-3.3Z',
  chevron:'m6 9 6 6 6-6',back:'m15 5-7 7 7 7',close:'M6 6l12 12M6 18 18 6',
  chat:'M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 3V6a2 2 0 0 1 2-2Z',
  terminal:'m4 6 6 6-6 6m9-1h7',
  external:'M14 3h7v7m0-7L10 14m0-10H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-5',
  power:'M12 3v9M6.3 6.3a8 8 0 1 0 11.4 0',
  plus:'M12 5v14M5 12h14',send:'M12 20V4m-7 7 7-7 7 7',down:'M12 4v16m-7-7 7 7 7-7',check:'m5 12 5 5L20 7',
  chart:'M4 20h16M7 16v-5M12 16V6M17 16v-8',
  flame:'M12 2.5c2.8 3.2 6 6.2 6 10.5a6 6 0 1 1-12 0c0-2.3 1.1-4.3 2.5-6 .2 1.8 1.2 2.8 2.2 3.1-.4-2.7.2-5.2 1.3-7.6Z',
  copy:'M9 9h10v11H9zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1',
  trophy:'M8 4h8v5a4 4 0 0 1-8 0V4ZM8 6H5a2 2 0 0 0 2 4h1m8-4h3a2 2 0 0 1-2 4h-1m-4 3v5m-3 0h6',
  layers:'M12 3 3 8l9 5 9-5-9-5ZM3 12.5l9 5 9-5M3 17l9 5 9-5',
  clock:'M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z',
  zap:'M13 2 4 14h7l-1 8 9-12h-7l1-8Z',
  drive:'M3 5a1 1 0 0 1 1-1h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Zm2 2h.01m14 0h.01M7 15h10',
  unlock:'M7 11V8a5 5 0 0 1 10 0v3m-13 0h14v9H7Z'
}
export const icon = (key,size=18) => `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="${paths[key]}"/></svg>`

export function modelBadge(id) {
  const info = describeModel(id)
  if (!info.badge) return ''
  return `<span class="model-badge ${info.local ? 'local' : 'open'}" title="${esc(info.title)}">${icon(info.local ? 'drive' : 'unlock', 12)}${esc(info.badge)}</span>`
}

const actions = new Map(Object.entries({
  exec_command:'Run command', shell_command:'Run command', run_command:'Run command',
  apply_patch:'Apply patch', web_search:'Search web', view_file:'Read file',
  view_image:'View image', write_to_file:'Write file', Skill:'Load skill'
}))
const outcomes = new Map(Object.entries({
  success:'Succeeded', failed:'Failed', cancelled:'Cancelled', returned:'Result returned',
  running:'In progress', unknown:'No result recorded'
}))
export function toolRow(m) {
  const status=outcomes.has(m.status)?m.status:'unknown'
  const label=actions.get(m.text)||m.text
  return `${icon('wrench',15)}<span class="tool-action"><strong title="${esc(m.text)}">${esc(label)}</strong>${
    m.target?` <code>${esc(m.target)}</code>`:''}</span>
    <span class="tool-result ${status}">${outcomes.get(status)}${m.result?' · '+esc(m.result):''}</span>`
}

const agentStates=new Map(Object.entries({
  running:['Running','running'], done:['Finished','success'], failed:['Failed','failed'],
  stopped:['Stopped','cancelled'], waiting:['Waiting','cancelled'], idle:['Idle',''],
  returned:['Result returned',''], unknown:['Unconfirmed','']
}))

export function subagentSummary(rows) {
  const active=rows.filter(row=>row.status==='running')
  const first=active[0]||rows[0]
  if(!first) return ''
  return `${icon('layers',15)}<strong>${rows.length} subagent${rows.length===1?'':'s'}</strong>
    ${active.length?`<span class="tool-result running">${active.length} running</span>`:''}
    <span class="plan">${esc(first.task||first.name)}</span>${icon('chevron',14)}`
}

export function subagentRow(row) {
  const [state,tone]=agentStates.get(row.status)||agentStates.get('unknown')
  const tools=row.tools.map(tool=>`<code>${esc(tool)}</code>`).join(' → ')
  const labels=[row.task&&row.name!==row.task?row.name:'',modelName(row.model)].filter(Boolean)
  return `<span class="tool-result ${tone}">${state}</span>
    <div><strong>${esc(row.task||row.name)}</strong>
    ${labels.length?`<span class="agent-label">${esc(labels.join(' · '))}${modelBadge(row.model)}</span>`:''}
    ${tools?`<div class="agent-tools" aria-label="Recent tools">${tools}</div>`:''}</div>`
}

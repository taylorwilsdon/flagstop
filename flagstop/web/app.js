import {icon,esc,toolRow,subagentSummary,subagentRow,modelBadge} from './html.mjs'
import {modelName,modelDescriptor} from './models.mjs'
import {railGit,gitSummary,worktrees,mergeInfo} from './git.mjs'
import {markdown} from './markdown.mjs'
import {renderStats} from './stats.mjs'
import {unfinishedPage,splitDismissed} from './unfinished.mjs'
import {
  renderTerminal,clearTerminalState,applyTerminalTheme,fitTerminalFont,nextPollDelay,
  foldKeyOp,takeKeyBatch,locateCursorFromDiff,predictTerminal
} from './terminal.mjs'

const $ = selector => document.querySelector(selector)
const $$ = selector => [...document.querySelectorAll(selector)]
const names = {claude:'Claude Code', codex:'Codex', agy:'Antigravity'}
const groups = {waiting:'Needs input', working:'Working', idle:'Idle', shell:'Shell mode', unknown:'Unconfirmed'}
const logos = {
  claude:'<path fill="#df7752" d="M14 1h3l.3 11 5-10 2.8 1.5-5.6 10L29 7l1.6 3-10 5 11-1v3l-11 .5L31 22l-1.5 3-10-5.5 6.5 9-3 1.8-5.3-10.1.7 11.3H15l.5-11.7L10 31l-3-1.5 6.3-10.4L3.5 26l-2-3 10.4-5.6-11 .8v-3.5l11.2.6L1.5 10l1.7-3 10 6L6.8 3.5l3-1.6 5.1 10.6Z"/>',
  codex:Array.from({length:6},(_,i)=>`<path transform="rotate(${60*i} 16 16)" d="M11.5 18.6V8.8a7.3 7.3 0 0 1 13.7-3.3" fill="none" stroke="currentColor" stroke-width="2.15" stroke-linecap="round"/>`).join(''),
  agy:'<path d="M1 25C10 24 7 5 16 5s6 19 15 20l-5 2c-6-1-7-13-10-13S12 26 6 27Z" fill="#4285f4"/><path d="M1 25c6-1 7-9 9-14l5 4C11 18 12 26 6 27Z" fill="#8359ef"/><path d="M17 14c3 2 3 11 9 13l5-2c-4 0-6-6-7-9Z" fill="#32b69b"/><path d="M1 25q5-1 7-8l3 5q-2 5-5 5Z" fill="#f56b50"/>'
}
function logo(agent,boxed=true) {
  const svg = `<svg viewBox="0 0 32 32" height="20" width="20" aria-hidden="true">${logos[agent]}</svg>`
  return boxed ? `<span class="logo" title="${names[agent]}">${svg}</span>` : svg
}
$$('[data-icon]').forEach(el => {
  el.innerHTML = icon(el.dataset.icon)
  if (el.title) el.setAttribute('aria-label',el.title)
})

const time = ts => ts ? `<time title="${new Date(ts).toLocaleString()}">${new Date(ts).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})}</time>` : ''
function ago(ts) {
  if (!ts) return ''
  const seconds = Math.max(0,(Date.now()-ts)/1000)
  for (const [unit,period] of [['d',86400],['h',3600],['m',60]])
    if (seconds>=period) return Math.floor(seconds/period)+unit
  return 'now'
}
const setHTML = (el,html) => {
  if (el._html === html) return false
  el.innerHTML = el._html = html
  return true
}
let sessions=[], selected='', detail=null, provider='', mode='chat', serverError='', sending=false
let visible=[], generation=0, pollTimer, toastTimer, online=false
let terminalTimer, terminalGen=0, terminalSeq=0, terminalUnchanged=0, termFrame=0
let termCharRatio=0, termFontKey=''
let stickyFollow=true, lastScrollTop=0
let launchable, started
let view='sessions', statsData=null, limitsData=null, statsGen=0
const statsState={
  period:['1h','24h','7d','30d','90d','all'].includes(localStorage.statsPeriod)?localStorage.statsPeriod:'30d',
  agent:'', metric:'tokens', stack:'agent', sortKey:'total', sortDir:'desc'
}
const drafts=new Map(), closed=new Set()
const search=$('#query'), reply=$('#reply'), scrollBox=$('#scroll')
const keyboard=$('#terminal-input'), terminalHint=$('#terminal-hint')
const terminalHintText=$('#terminal-hint .hint-text'), terminalMeta=$('#terminal-hint .term-meta')
const terminalEcho=$('#terminal-echo'), terminalEchoText=$('#terminal-echo .echo-text')
const lineForm=$('#terminal-line-form'), lineInput=$('#terminal-line'), lineSend=$('#terminal-line-send')
const termName=s=>s?.terminal||'terminal'
const isLineMode=s=>s?.inputMode==='line'
const theme = dark => {
  document.documentElement.classList.toggle('dark',dark)
  $('#theme').innerHTML=icon(dark?'sun':'moon')
}
theme(localStorage.theme ? localStorage.theme==='dark' : matchMedia('(prefers-color-scheme:dark)').matches)
$('#theme').onclick=()=>{theme(!document.documentElement.classList.contains('dark'));localStorage.theme=document.documentElement.className||'light'}
function toast(msg) {
  $('#toast').textContent=msg
  $('#toast').hidden=false
  clearTimeout(toastTimer)
  toastTimer=setTimeout(()=>$('#toast').hidden=true,4400)
}
const compact=new Intl.NumberFormat('en',{notation:'compact',maximumSignificantDigits:3})
function tokenLabel(u) {
  if (u?.total==null) return 'Usage unavailable'
  const prefix=u.source==='text'?'≈':u.source==='recent'?'Recent ':''
  return prefix+compact.format(u.total)+' tokens'
}
function windowLabel(minutes) {
  if (minutes%1440===0) return minutes/1440+'d'
  return minutes%60===0 ? minutes/60+'h' : minutes+'m'
}
const toolLabels={mcp:'MCP servers',skills:'Skills',plugins:'Plugins',tools:'Tools'}
function toolGroups(s) {
  return Object.entries(toolLabels).filter(([key])=>s.toolUse?.[key]?.length)
    .map(([key,label])=>[label,s.toolUse[key]])
}
function toolIndicator(s,preview=false) {
  const groups=toolGroups(s)
  if(!groups.length) return ''
  const items=groups.flatMap(([,values])=>values)
  const title=['Recently used',...groups.map(([label,values])=>label+' · '+values.join(', '))].join('\n')
  const first=preview?`<span class="tool-name">${esc(items[0])}</span>`:''
  const count=preview?(items.length>1?'+'+(items.length-1):''):items.length
  return `<span class="tool-indicator" title="${esc(title)}" role="img" aria-label="${esc(title)}">${icon('wrench',13)}${first}${count}</span>`
}
function renderUsage(s,reset) {
  const u=s.usage||{}
  const windows=(u.windows||[]).filter(w=>w.reset>Date.now())
  const usageDate=ts=>new Date(ts).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})
  const label=w=>windowLabel(w.minutes)+' '+w.percent.toLocaleString(undefined,{maximumFractionDigits:1})+'%'
  if (reset) $('#usage').open=false
  setHTML($('#usage summary'),`<strong>${tokenLabel(u)}</strong><span class="plan">${esc(u.plan||'Plan unknown')}</span>
    ${windows.length?`<span class="limits">Shared usage &nbsp;${windows.map(label).join(' · ')}</span>`:''}
    ${toolIndicator(s,true)}${icon('chevron',15)}`)
  const source={
    text:'Estimated from visible text at about four characters per token. Tools and hidden context are excluded.',
    recent:'Recent requests only. Earlier usage falls outside the local read limit.',
    claude:'Claude Code usage from saved totals and distinct responses.',
    agy:'Antigravity usage from recorded model requests.'
  }
  const groups=toolGroups(s)
  let html=groups.length?`<div class="tool-list"><strong>Recently used</strong><dl>${groups.map(([label,values])=>
    `<dt>${label}</dt><dd>${values.map(esc).join(' · ')}</dd>`).join('')}</dl></div>`:''
  html+=`<p>${esc(names[s.agent])}${s.model?` · ${esc(modelName(s.model))}${modelBadge(s.model)}`:''}</p>`
  const descriptor=modelDescriptor(s.model)
  if(descriptor) html+=`<p class="model-desc">${esc(descriptor)}</p>`
  if (u.total!=null) {
    const counts=[u.total.toLocaleString()+' tokens']
    if (u.input!=null) counts.push(u.input.toLocaleString()+' in',u.output.toLocaleString()+' out')
    html+=`<p><strong>${counts.join(' · ')}</strong></p>`
    if (u.cached||u.written) html+=`<p>Cache tokens included in input · ${u.cached.toLocaleString()} read · ${u.written.toLocaleString()} written</p>`
    html+=`<p>${source[u.source]||'Codex cumulative thread usage.'}</p>`
  } else {
    html+=`<p>${s.sid?'No token data or recent messages yet.':'No unique conversation match for this terminal.'}</p>`
  }
  if (u.configured) html+='<p>Plan label set locally for '+names[s.agent]+'.</p>'
  if (windows.length) {
    html+='<p><strong>Shared plan usage</strong>'+(u.asOf?' · as of '+usageDate(u.asOf):'')+'</p>'
    for (const w of windows) html+=`<p>${label(w)} used · resets ${usageDate(w.reset)}</p>`
  } else if (s.sid) html+='<p>No current plan limits reported.</p>'
  setHTML($('#breakdown'),html)
}
function renderRail() {
  const q=search.value.trim().toLowerCase()
  const results=sessions.filter(s=>(!provider||s.agent===provider) &&
    [s.title,s.cwd,s.agent,names[s.agent],s.tty,s.terminal,s.model,modelName(s.model),s.usage?.plan,s.sid,groups[s.status],
      s.git?.repo,s.git?.branch,...(s.git?.pulls||[]).map(p=>'#'+p.number+' '+p.title),
      ...Object.values(s.toolUse||{}).flat()].join(' ').toLowerCase().includes(q))
  $('#count').textContent=results.length
  $('#tab-count').textContent=sessions.length
  $('#filter').classList.toggle('active',!!provider)
  setHTML($('#providers'),['',...Object.keys(names)].map(key=>
    `<button data-agent="${key}" class="${provider===key?'active':''}">${key?logo(key,false):icon('filter',20)}${names[key]||'All agents'}<span>${sessions.filter(s=>!key||s.agent===key).length}</span></button>`).join(''))
  visible=[]
  const html=Object.entries(groups).map(([key,label])=>{
    const items=results.filter(s=>s.status===key)
    if (!items.length) return ''
    const hide=closed.has(key)&&!q
    let out=`<button class="group ${key} ${hide?'closed':''}" data-group="${key}" aria-expanded="${!hide}"><i></i>${label}<span class="num">${items.length}</span>${icon('chevron',15)}</button>`
    if (!hide) for(const s of items) {
      visible.push(s.id)
      out+=`<button class="item ${s.id===selected?'selected':''}" aria-current="${s.id===selected}" data-id="${esc(s.id)}" title="${esc(s.title)} · ${names[s.agent]}${s.terminal?' · '+esc(s.terminal):''} · ${esc(s.tty)}">
       ${logo(s.agent)}<span class="info"><strong>${esc(s.title)}</strong><small>${icon('folder',13)}<span>${esc(s.project)}</span>
       ${s.usage?.total!=null?`<span class="tokens" title="${esc(s.usage.plan||names[s.agent])} · ${tokenLabel(s.usage)}">${tokenLabel(s.usage)}</span>`:''}</small>${railGit(s.git)}</span>
       <span class="item-end"><time>${ago(s.updated)}</time>${toolIndicator(s)}</span></button>`
    }
    return out
  }).join('')
  setHTML($('#sessions'),html||`<p class="blank">${sessions.length?'No matching sessions':'No live sessions'}</p>`)
}
function choose(id) {
  if (!id) return
  document.body.classList.add('reading')
  if (id===selected && detail) return
  selected=id
  detail=null
  renderRail()
  empty('Opening session…')
  refresh()
}
$('#sessions').onclick=e=>{
  const button=e.target.closest('button')
  if (!button) return
  const key=button.dataset.group
  if (key) {
    if (search.value) return
    closed.has(key)?closed.delete(key):closed.add(key)
    renderRail()
  } else choose(button.dataset.id)
}
search.oninput=renderRail
search.onkeydown=e=>{if(e.key==='Enter'&&visible.length){search.blur();choose(visible[0])}}
function showFilters(show) {
  $('#providers').hidden=!show
  $('#filter').setAttribute('aria-expanded',String(show))
}
$('#filter').onclick=()=>showFilters($('#providers').hidden)
$('#providers').onclick=e=>{
  const button=e.target.closest('button')
  if (button) {provider=button.dataset.agent;showFilters(false);renderRail()}
}
document.addEventListener('click',e=>{if (!e.target.closest('.filter-wrap')) showFilters(false)})

const agents=$('#subagents'), agentList=$('#subagents ul')
function renderSubagents(s,reset) {
  const rows=s.subagents||[]
  agents.hidden=mode!=='chat'||!rows.length
  if(reset||agents.hidden) {
    agents.open=false
    agentList.replaceChildren()
    agentList.scrollTop=0
  }
  if(agents.hidden) return
  setHTML(agents.querySelector('summary'),subagentSummary(rows))
  const existing=new Map([...agentList.children].map(el=>[el.agentId,el]))
  rows.forEach((row,index)=>{
    const el=existing.get(row.id)||document.createElement('li')
    el.agentId=row.id
    existing.delete(row.id)
    setHTML(el,subagentRow(row)+time(row.updated))
    const current=agentList.children[index]
    if(current!==el) agentList.insertBefore(el,current||null)
  })
  for(const el of existing.values()) el.remove()
}

const gitToggle=$('#git-toggle'), treeList=$('#worktrees'), mergeDialog=$('#merge')
let pendingMerge, merging=false
function toggleTrees(open) {
  if(open) {$('#usage').open=false;agents.open=false}
  gitToggle.setAttribute('aria-expanded',String(open))
  treeList.hidden=!open
}
for(const panel of [agents,$('#usage')]) panel.ontoggle=()=>{
  if(panel.open) {
    toggleTrees(false)
    const other=panel===agents?$('#usage'):agents
    other.open=false
  }
  if(mode==='chat'&&stickyFollow) bottom(false)
}
function renderGit(s,reset) {
  $('#git').hidden=!s.git
  if(reset) {toggleTrees(false);treeList.scrollTop=0}
  if(!s.git) return
  const enabled=online&&s.pane&&s.status!=='shell'&&!merging
  const {toggle,summary}=gitSummary(s.git,enabled)
  setHTML(gitToggle,toggle)
  setHTML($('#git-pr'),summary)
  setHTML(treeList,worktrees(s.git,sessions,s.id,enabled))
}
gitToggle.onclick=()=>toggleTrees(treeList.hidden)
$('#git').onclick=e=>{
  const button=e.target.closest('button')
  if(!button||!detail?.git) return
  const {session,merge,expand}=button.dataset
  if(session) return choose(session)
  if(expand!=null) return toggleTrees(true)
  if(!merge||merging) return
  const tree=detail.git.trees.find(t=>t.pulls.some(p=>p.revision===merge))
  if(!tree) return
  const pr=tree.pulls.find(p=>p.revision===merge)
  const {id,tty,pane}=detail
  pendingMerge={id,tty,pane,revision:merge}
  const {body,options}=mergeInfo(tree,pr)
  $('#merge section').innerHTML=body
  $('#merge select').innerHTML=options
  $('#confirm-merge').textContent='Merge #'+pr.number
  mergeDialog.showModal()
}
$('#cancel-merge').onclick=$('#merge button').onclick=()=>mergeDialog.close()
$('#confirm-merge').onclick=async()=>{
  if(merging||!pendingMerge) return
  const request={...pendingMerge,method:$('#merge select').value}
  pendingMerge=null
  mergeDialog.close()
  merging=true
  if(detail) renderGit(detail,false)
  toast('Merging on GitHub…')
  try {
    await api('merge',request)
    toast('Pull request merged on GitHub')
  } catch(err) {
    toast(err.name==='Error'?err.message:'Merge unconfirmed. Check GitHub before retrying.')
  } finally {
    merging=false
    refresh()
  }
}

function stopTerminalPoll() {
  clearTimeout(terminalTimer)
  terminalTimer=null
  terminalGen++
  if(termFrame) {cancelAnimationFrame(termFrame);termFrame=0}
}
function empty(title,body='') {
  stopTerminalPoll()
  clearTerminalState($('#content'))
  cursorHint=null
  keyboard.blur()
  $('#thread').hidden=true
  $('#empty').hidden=false
  $('#empty h2').textContent=title
  $('#empty p').textContent=body
}
const reducedMotion=()=>matchMedia('(prefers-reduced-motion:reduce)').matches
function bottom(smooth=false) {
  stickyFollow=true
  if(smooth&&!reducedMotion()) scrollBox.scrollTo({top:scrollBox.scrollHeight,behavior:'smooth'})
  else scrollBox.scrollTop=scrollBox.scrollHeight
  lastScrollTop=scrollBox.scrollTop
  $('#latest').hidden=true
}
const nearEnd=()=>scrollBox.scrollHeight-scrollBox.scrollTop-scrollBox.clientHeight<64
scrollBox.onscroll=()=>{
  const top=scrollBox.scrollTop
  const gap=scrollBox.scrollHeight-top-scrollBox.clientHeight
  if(gap<=2) stickyFollow=true
  else if(top<lastScrollTop-2) stickyFollow=false
  else if(gap<=24&&top>lastScrollTop) stickyFollow=true
  lastScrollTop=top
  $('#latest').hidden=gap<64&&stickyFollow
}
$('#latest').onclick=()=>bottom(true)
// Leave unchanged articles in place during polling, including text selection
// and horizontal scroll inside tables and code blocks.
function renderMessages(s,reset) {
  const content=$('#content'), name=names[s.agent]
  clearTerminalState(content)
  content._html=null
  let index=0
  if (!reset) {
    for (const m of s.messages) {
      const article=content.children[index], old=article?.message
      if (!old || old.role!==m.role || old.time!==m.time || old.text!==m.text) break
      if (m.role==='tool' && (old.status!==m.status || old.target!==m.target || old.result!==m.result)) {
        article.message=m
        article.innerHTML=toolRow(m)+time(m.time)
      }
      index++
    }
  }
  while (content.children.length>index) content.lastElementChild.remove()
  for (const m of s.messages.slice(index)) {
    const article=document.createElement('article')
    article.message=m
    if (m.role==='tool') {
      article.className='tool-call'
      article.innerHTML=toolRow(m)+time(m.time)
      content.append(article)
      continue
    }
    const user=m.role==='user'
    article.className=user?'message user':'message'
    article.innerHTML=user ?
      `<div class="body">${esc(m.text)}</div>${time(m.time)}` :
      `<div class="byline">${logo(s.agent,false)}<span>${name}</span>${time(m.time)}</div><div class="body">${markdown(m.text)}</div>`
    content.append(article)
  }
  if (!s.messages.length) {
    const blank=document.createElement('div')
    blank.className='blank'
    blank.textContent=s.agent==='codex'&&!s.sid ?
      'No unique Codex thread match for this terminal. Messages and usage are unavailable.' :
      'No recent messages available. Open the terminal view for this session.'
    content.append(blank)
  }
  if (s.status==='working') content.insertAdjacentHTML('beforeend',
    `<div class="activity working"><i></i>${esc(s.activity||name+' is working')}…</div>`)
}
function charRatio() {
  if(termCharRatio) return termCharRatio
  try {
    const ctx=document.createElement('canvas').getContext('2d')
    const mono=getComputedStyle(document.documentElement).getPropertyValue('--mono').trim()||'monospace'
    ctx.font=`100px ${mono}`
    const w=ctx.measureText('0000000000').width
    if(w>0) termCharRatio=w/1000
  } catch {}
  return termCharRatio||0.605
}
function fitTerminal(s) {
  const cols=s?.cols||0
  const width=scrollBox.clientWidth
  const narrow=matchMedia('(max-width:760px)').matches
  const maxFont=narrow?12:13
  const pad=narrow?28:40
  const size=cols&&width>pad
    ? fitTerminalFont({containerWidth:width-pad,cols,charRatio:charRatio(),maxFont,minFont:9})
    : maxFont
  const key=size+'px'
  if(termFontKey===key) return
  termFontKey=key
  $('#thread').style.setProperty('--term-font-size',key)
}
function syncLatest() {
  const gap=scrollBox.scrollHeight-scrollBox.scrollTop-scrollBox.clientHeight
  if(gap<=2) stickyFollow=true
  $('#latest').hidden=gap<64&&stickyFollow
}
if(typeof ResizeObserver==='function') {
  new ResizeObserver(()=>{if(mode==='terminal'&&view==='sessions'&&detail) fitTerminal(detail)}).observe(scrollBox)
}
function renderTerminalChrome(s) {
  applyTerminalTheme($('#thread'),s.theme)
  fitTerminal(s)
  terminalMeta.textContent=s.cols&&s.rows?s.cols+'×'+s.rows:''
  terminalHint.classList.toggle('active',Boolean(sending||inFlight.length||keys.length||s.processing||s.status==='working'))
}
function renderTerminalScreen(s,reset=false) {
  if(termFrame) {cancelAnimationFrame(termFrame);termFrame=0}
  const follow=reset||(stickyFollow&&nearEnd())
  renderTerminalChrome(s)
  const pending=!reset&&!s.prompt?pendingOps():[]
  const prediction=pending.length?predictTerminal(s.screen,pending,cursorHint):null
  renderTerminal($('#content'),s.screen,reset,prediction)
  const echoText=prediction?.fallbackText||''
  terminalEcho.hidden=!echoText
  if(echoText) terminalEchoText.textContent=echoText
  if(follow) bottom(false)
  else syncLatest()
}
function scheduleTerminalPaint(s) {
  if(termFrame) return
  termFrame=requestAnimationFrame(()=>{
    termFrame=0
    if(mode==='terminal'&&view==='sessions'&&detail===s) renderTerminalScreen(s,false)
  })
}
function scheduleTerminalPoll(ms) {
  clearTimeout(terminalTimer)
  terminalTimer=null
  if(view!=='sessions'||mode!=='terminal'||!detail?.pane||!online||document.hidden||sending) return
  terminalTimer=setTimeout(pollTerminal,ms)
}
async function pollTerminal() {
  terminalTimer=null
  if(view!=='sessions'||mode!=='terminal'||!detail?.pane||!online||document.hidden||sending) return
  const s=detail
  const current=++terminalGen
  try {
    const query=`id=${encodeURIComponent(s.id)}&pane=${encodeURIComponent(s.pane)}&tty=${encodeURIComponent(s.tty)}&rev=${encodeURIComponent(s.revision||'')}`
    const data=await api('terminal?'+query)
    if(current!==terminalGen||view!=='sessions'||mode!=='terminal'||detail!==s||sending) return
    if(data.stale) {refresh();return}
    s.processing=Boolean(data.processing)
    if(data.cols) s.cols=data.cols
    if(data.rows) s.rows=data.rows
    if(data.theme) s.theme=data.theme
    if(!data.unchanged) {
      terminalSeq++
      terminalUnchanged=0
      const promptChanged=Boolean(s.prompt)!==Boolean(data.prompt)
      Object.assign(s,{screen:data.screen,revision:data.revision,prompt:data.prompt})
      scheduleTerminalPaint(s)
      if(promptChanged) {clearTimeout(pollTimer);pollTimer=setTimeout(refresh,400)}
    } else {
      terminalSeq++
      terminalUnchanged++
      renderTerminalChrome(s)
    }
    scheduleTerminalPoll(nextPollDelay(terminalUnchanged,s.processing||s.status==='working'))
  } catch {
    if(current===terminalGen) scheduleTerminalPoll(1200)
  }
}
function renderThread(reset=false) {
  const s=detail
  if (!s) return
  const follow=reset||(stickyFollow&&nearEnd())
  renderGit(s,reset)
  renderSubagents(s,reset)
  $('#thread').hidden=false
  $('#empty').hidden=true
  const terminal=mode==='terminal'
  const name=names[s.agent]
  const hostTerm=termName(s)
  const unit=s.terminal==='Terminal'||s.terminal==='Windows Terminal'?'tab':s.terminal==='Console'?'window':'pane'
  setHTML($('#identity'),`${logo(s.agent)}<div class="info">
    <div class="title-line"><h2 title="${esc(s.title)}">${esc(s.title)}</h2><span class="badge ${s.status}"><i></i>${groups[s.status]}</span></div>
    <div class="meta"><span>${name}</span>·<span title="${esc(s.cwd)}">${esc(s.cwd)}</span><span class="tty-dot">·</span><span class="tty">${esc(s.terminal?s.terminal+' · ':'')}${esc(s.tty.replace(/^\/dev\//,''))}</span></div></div>`)
  $$('[data-mode]').forEach(b=>{b.classList.toggle('active',mode===b.dataset.mode);b.setAttribute('aria-pressed',String(mode===b.dataset.mode))})
  const canSend=online&&s.pane&&s.status!=='shell'
  const lineMode=isLineMode(s)
  $('#focus').title='Show in '+hostTerm
  $('#focus').setAttribute('aria-label','Show in '+hostTerm)
  $('#kill').title=`End session and close its ${hostTerm} ${unit}`
  $('#kill').setAttribute('aria-label',`End session and close its ${hostTerm} ${unit}`)
  $('#focus').disabled=$('#kill').disabled=!online||!s.pane||sending
  setHTML($('#context'),s.prompt&&!terminal ? 'Review the current prompt before replying.<button>View prompt →</button>' : '')
  scrollBox.classList.toggle('terminal',terminal)
  if (terminal) {
    renderTerminalChrome(s)
    const pending=!reset&&!s.prompt&&!lineMode?pendingOps():[]
    const prediction=pending.length?predictTerminal(s.screen,pending,cursorHint):null
    renderTerminal($('#content'),s.screen,reset,prediction)
    const echoText=prediction?.fallbackText||''
    terminalEcho.hidden=!echoText
    if(echoText) terminalEchoText.textContent=echoText
  } else {
    terminalEcho.hidden=true
    renderMessages(s,reset)
  }
  if(reset||!terminal||!canSend||lineMode) {cursorHint=null;keyboard.blur()}
  if(reset||!terminal||!canSend||!lineMode) lineInput.blur()
  keyboard.hidden=!terminal||!canSend||lineMode
  lineForm.hidden=!terminal||!canSend||!lineMode
  lineSend.disabled=sending||!online
  if(lineMode) {
    lineInput.placeholder=s.prompt
      ?'Type response and press Enter, or press Enter alone to confirm…'
      :'Type a line and press Enter…'
    terminalHintText.textContent=`${hostTerm} sends complete lines on Enter · Use Show in ${hostTerm} for arrows, Esc or Ctrl`
  } else if(document.activeElement!==keyboard) {
    terminalHintText.textContent='Click the terminal or press R to type'
  }
  terminalHint.hidden=!terminal||!canSend
  $('#composer').hidden=terminal||!canSend||s.prompt
  $('#notice').hidden=!!canSend
  $('#notice').textContent=!online?'Disconnected. Reconnecting…':s.status==='shell'?
    `Claude is in shell mode. Return to chat in ${hostTerm} to reply.`:
    (serverError||'No matching terminal pane.')+' Read-only view.'
  reply.placeholder='Reply to '+name+'…'
  setHTML($('#target'),logo(s.agent,false)+'<span class="target-model">'+esc(modelName(s.model)||name)+modelBadge(s.model)+'</span>')
  if (reset) {reply.value=drafts.get(s.id)||'';lineInput.value=''}
  setSend()
  if (follow) bottom(false)
  else syncLatest()
}
function setMode(next) {
  mode=next
  cursorHint=null
  if(next==='terminal') {
    terminalUnchanged=0
    renderThread(true)
    scheduleTerminalPoll(220)
  } else {
    stopTerminalPoll()
    clearTerminalState($('#content'))
    renderThread(true)
  }
}
$$('[data-mode]').forEach(b=>b.onclick=()=>setMode(b.dataset.mode))
$('#context').onclick=e=>{if(e.target.closest('button'))setMode('terminal')}
$('#back').onclick=()=>{keyboard.blur();document.body.classList.remove('reading')}
function setSend() {
  $('#send').disabled=sending||!online||!reply.value.trim()
}
reply.oninput=()=>{
  if (detail) drafts.set(detail.id,reply.value)
  setSend()
}
reply.onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('#composer').requestSubmit()}
}
async function api(path,body) {
  const options={headers:{'X-Flagstop':'1'},cache:'no-store',signal:AbortSignal.timeout(body&&path==='unfinished'?170000:path==='merge'?45000:22000)}
  if(body) {
    options.method='POST'
    options.headers['Content-Type']='application/json'
    options.body=JSON.stringify(body)
  }
  const result=await fetch('/api/'+path,options)
  const data=await result.json()
  if(!result.ok) throw new Error(data.error||'Request failed')
  return data
}
async function act(action) {
  const s=detail, text=reply.value
  if(!s||sending||!online||!s.pane) return
  if(action==='reply'&&(!text.trim()||$('#composer').hidden)) return
  sending=true
  setSend()
  try {
    await api('action',{action,id:s.id,tty:s.tty,pane:s.pane,revision:s.revision,
      text:action==='reply'?text.replaceAll('\t','    '):''})
    if(action==='reply'){
      if(drafts.get(s.id)===text) drafts.delete(s.id)
      if(selected===s.id&&reply.value===text){reply.value='';bottom()}
      toast('Sent to '+names[s.agent])
    }
    if(action==='kill') toast('Session ended')
  } catch(err) {toast(err.message+` Check ${termName(s)} before retrying.`)}
  finally {sending=false;setSend();refresh()}
}
$('#composer').onsubmit=e=>{e.preventDefault();act('reply')}
$('#focus').onclick=()=>act('focus')
$('#kill').onclick=()=>{
  const hostTerm=termName(detail), unit=detail.terminal==='Terminal'||detail.terminal==='Windows Terminal'?'tab':detail.terminal==='Console'?'window':'pane'
  if(confirm(`End "${detail.title}" and close its ${hostTerm} ${unit}? Work in progress will be interrupted.`)) act('kill')
}
lineForm.onsubmit=async e=>{
  e.preventDefault()
  const s=detail
  if(!s||sending||!online||!s.pane) return
  const text=lineInput.value.replaceAll('\t','    ')
  sending=true
  lineSend.disabled=true
  setSend()
  clearTimeout(pollTimer)
  stopTerminalPoll()
  generation++
  try {
    const next=await api('action',{action:'line',id:s.id,tty:s.tty,pane:s.pane,revision:s.revision,text})
    if(detail===s) {
      lineInput.value=''
      if('screen' in next) {
        Object.assign(s,{screen:next.screen,revision:next.revision,prompt:next.prompt})
        if(next.cols) s.cols=next.cols
        if(next.rows) s.rows=next.rows
        terminalSeq++
        renderTerminalScreen(s,false)
      }
    }
  } catch(err) {
    toast(err.message+` Check ${termName(s)} before retrying.`)
  } finally {
    sending=false
    lineSend.disabled=!online
    setSend()
    if(detail&&mode==='terminal') {
      terminalUnchanged=0
      scheduleTerminalPoll(120)
      pollTimer=setTimeout(refresh,1500)
    } else refresh()
  }
}

// Replace the queue on blur so an in-flight send can't resume in a new pane.
let keys=[], inFlight=[], flushTimer=null, cursorHint=null
const pendingOps=()=>inFlight.length||keys.length?[...inFlight,...keys]:[]
const immediateKey=action=>
  action==='enter'||action==='escape'||action==='tab'||action==='backtab'
  ||action==='up'||action==='down'||action.startsWith('ctrl-')||Boolean(detail?.prompt)

scrollBox.onclick=()=>{
  if(window.getSelection().isCollapsed) {
    if(!keyboard.hidden) keyboard.focus({preventScroll:true})
    else if(!lineForm.hidden) lineInput.focus({preventScroll:true})
  }
}
terminalHint.onclick=()=>{
  if(!keyboard.hidden) keyboard.focus({preventScroll:true})
  else if(!lineForm.hidden) lineInput.focus({preventScroll:true})
}
keyboard.onfocus=()=>{
  if(sending) {keyboard.blur();return}
  terminalHintText.textContent=`Typing in ${termName(detail)} · Shift + Esc to leave`
}
keyboard.onblur=()=>{
  clearTimeout(flushTimer)
  flushTimer=null
  if(keys.length) toast(`Pending keys discarded. Check ${termName(detail)} before continuing.`)
  const hadPending=keys.length||inFlight.length
  keys=[]
  inFlight=[]
  cursorHint=null
  keyboard.value=''
  terminalEcho.hidden=true
  if(!isLineMode(detail)) terminalHintText.textContent='Click the terminal or press R to type'
  if(hadPending&&detail&&mode==='terminal') renderTerminalScreen(detail,false)
}
window.addEventListener('blur',()=>keyboard.blur())

function enqueue(action,text='') {
  if(document.activeElement!==keyboard||keyboard.hidden||!detail||!online) return
  foldKeyOp(keys,action,text)
  renderTerminalScreen(detail,false)
  if(sending) return
  if(immediateKey(action)) {
    clearTimeout(flushTimer)
    flushTimer=null
    sendKeys()
  } else if(!flushTimer) {
    // Leading-edge 30ms micro-batch lets fast typing coalesce while local echo renders at 0ms.
    flushTimer=setTimeout(()=>{
      flushTimer=null
      if(!sending&&keys.length) sendKeys()
    },30)
  }
}
async function sendKeys() {
  const queue=keys
  clearTimeout(flushTimer)
  flushTimer=null
  sending=true
  setSend()
  $('#focus').disabled=$('#kill').disabled=true
  // An older poll must not overwrite an echo or its revision.
  clearTimeout(pollTimer)
  stopTerminalPoll()
  generation++
  if(detail) renderTerminalChrome(detail)
  try {
    while(keys===queue && queue.length) {
      const s=detail
      if(!s||!s.pane) {keyboard.blur();return}
      const batch=takeKeyBatch(queue,Boolean(s.prompt))
      if(!batch) break
      inFlight=batch.ops
      const beforeScreen=s.screen
      const next=await api('action',{...batch.payload,id:s.id,tty:s.tty,pane:s.pane,revision:s.revision})
      if(keys!==queue) return
      inFlight=[]
      if(detail!==s) {keyboard.blur();return}
      const changedPrompt=(s.prompt||next.prompt)&&s.revision!==next.revision
      cursorHint=changedPrompt?null:locateCursorFromDiff(beforeScreen,next.screen,batch.ops)
      Object.assign(s,{screen:next.screen,revision:next.revision,prompt:next.prompt})
      if(next.cols) s.cols=next.cols
      if(next.rows) s.rows=next.rows
      terminalSeq++
      renderTerminalScreen(s,false)
      if(changedPrompt && queue.length) keyboard.blur()
    }
  } catch(err) {
    inFlight=[]
    if(keys===queue) {
      keys=[]
      cursorHint=null
      if(detail&&mode==='terminal') renderTerminalScreen(detail,false)
      keyboard.blur()
    }
    toast(err.message+` Syncing with ${termName(detail)}…`)
  } finally {
    inFlight=[]
    sending=false
    setSend()
    if(detail) renderTerminalChrome(detail)
    if(keys===queue) {
      $('#focus').disabled=$('#kill').disabled=false
      // Catch quick multi-frame TUI redraws without re-running full discovery immediately.
      terminalUnchanged=0
      scheduleTerminalPoll(100)
      pollTimer=setTimeout(refresh,1500)
    } else refresh()
  }
}

const terminalKeys={
  ArrowUp:'up',ArrowDown:'down',ArrowLeft:'left',ArrowRight:'right',
  Enter:'enter',Escape:'escape',Backspace:'backspace',Delete:'delete',Tab:'tab',
  Home:'home',End:'end',PageUp:'pageup',PageDown:'pagedown'
}
keyboard.onkeydown=e=>{
  e.stopPropagation()
  if(e.isComposing||e.keyCode===229||e.metaKey) return
  if(e.ctrlKey&&e.shiftKey&&(e.key==='V'||e.key==='v'||e.key==='C'||e.key==='c')) return
  if(e.repeat&&detail?.prompt) {e.preventDefault();return}
  let action=terminalKeys[e.key]
  if(e.ctrlKey && /^[a-z]$/i.test(e.key)) action='ctrl-'+e.key.toLowerCase()
  else if((e.altKey||e.ctrlKey)&&(action==='left'||action==='right')) action='word'+action
  else if(e.altKey||e.ctrlKey) return
  if(!action) return // The textarea receives printable text, including IME input.
  e.preventDefault()
  if(e.shiftKey&&action==='escape') {keyboard.blur();return}
  if(e.repeat&&(keys.length>=24||action==='enter'||action.startsWith('ctrl-'))) return
  if(e.shiftKey&&action==='enter') enqueue('paste','\n')
  else enqueue(e.shiftKey&&action==='tab'?'backtab':action)
}
keyboard.addEventListener('beforeinput',e=>{
  // Software keyboards can send an edit without a keydown.
  if(e.isComposing||!e.cancelable) return
  const action={insertLineBreak:'enter',deleteContentBackward:'backspace',deleteContentForward:'delete'}[e.inputType]
  if(action) {e.preventDefault();enqueue(action)}
})
function readKeyboard(e) {
  if(e.isComposing) return
  const text=keyboard.value
  keyboard.value=''
  if(text) enqueue('type',text)
}
keyboard.oninput=readKeyboard
keyboard.addEventListener('compositionend',readKeyboard)
keyboard.addEventListener('paste',e=>{
  e.preventDefault()
  const text=e.clipboardData.getData('text/plain').replace(/\r\n?/g,'\n').replaceAll('\t','    ')
  if(text) enqueue('paste',text)
})

function connection(up) {
  online=up
  $('#live').classList.toggle('online',up)
  $('#live span').textContent=up?'Live':'Offline'
}
async function refresh(refreshGit=false) {
  clearTimeout(pollTimer)
  const current=++generation
  const prevDetail=detail
  const snapTermSeq=terminalSeq
  let delay=2500
  try {
    const data=await api('sessions?id='+encodeURIComponent(selected)+(refreshGit?'&git=1':''))
    if(current!==generation) return
    if(data.gitLoading) delay=700
    connection(true)
    sessions=data.sessions
    serverError=data.error
    $('#machine span').textContent=data.host
    // Keep the view and draft when a new session receives its conversation ID.
    const adopted=prevDetail?.id.endsWith('-')&&data.detail?.id.startsWith(prevDetail.id)
    if(adopted&&drafts.has(prevDetail.id)) drafts.set(data.detail.id,drafts.get(prevDetail.id))
    const reset=!prevDetail||(prevDetail.id!==data.detail?.id&&!adopted)
    if(reset||prevDetail.pane!==data.detail?.pane||prevDetail.tty!==data.detail?.tty) keyboard.blur()
    // Don't let a slower full refresh overwrite a newer fast terminal poll for the same pane.
    if(!reset&&mode==='terminal'&&terminalSeq!==snapTermSeq&&prevDetail&&data.detail
        &&prevDetail.pane===data.detail.pane&&prevDetail.tty===data.detail.tty) {
      Object.assign(data.detail,{
        screen:prevDetail.screen,revision:prevDetail.revision,prompt:prevDetail.prompt,
        cols:prevDetail.cols??data.detail.cols,rows:prevDetail.rows??data.detail.rows,
        processing:prevDetail.processing??data.detail.processing,
        theme:prevDetail.theme??data.detail.theme,
      })
    }
    detail=data.detail
    if(detail) {
      selected=detail.id
      if(reset) mode=detail.prompt||(!detail.messages.length&&detail.pane)?'terminal':'chat'
      renderUsage(detail,reset)
      renderThread(reset)
      if(view==='sessions'&&mode==='terminal'&&detail.pane) {
        if(!data.gitLoading) delay=3500
        if(reset) {terminalUnchanged=0;scheduleTerminalPoll(220)}
        else if(!terminalTimer&&!sending) scheduleTerminalPoll(nextPollDelay(terminalUnchanged,detail.processing||detail.status==='working'))
      } else stopTerminalPoll()
    } else {
      empty(selected?'Session ended':'No active sessions',selected?'Choose another session to continue.':'Open Claude Code, Codex or agy in a terminal.')
      if(selected) document.body.classList.remove('reading')
      if(!sessions.length)selected=''
    }
    renderRail()
    selectStarted()
  } catch(err) {
    if(current!==generation)return
    connection(false)
    stopTerminalPoll()
    if(detail) renderThread()
    else empty('Unable to connect',err.message)
  } finally {
    if(current===generation)pollTimer=setTimeout(refresh,document.hidden?15000:delay)
  }
}
const launcher=$('#launcher'), form=$('#launcher form'), start=$('#start'), launchError=$('#launch-error')
const {cwd,model,effort,terminal:terminalSelect}=form.elements
const terminalChoice=$('#terminal-choice')
const option=(value,label)=>`<option value="${esc(value)}">${esc(label)}</option>`
const agent=()=>form.elements.agent.value
function showEfforts() {
  const choices=launchable.agents[agent()]
  const efforts=choices.models.find(m=>m.id===model.value)?.efforts??choices.efforts
  effort.innerHTML=option('','Default')+efforts.map(e=>option(e,e)).join('')
  effort.disabled=!efforts.length
}
function showModels() {
  localStorage.agent=agent()
  model.innerHTML=option('','Default')+launchable.agents[agent()].models.map(m=>option(m.id,m.label)).join('')
  showEfforts()
}
async function openLauncher(directory='') {
  if(launcher.open) return
  launcher.showModal()
  start.disabled=true
  launchError.hidden=true
  try {
    launchable=await api('launch')
  } catch(err) {
    launcher.close()
    toast(err.message)
    return
  }
  const last=localStorage.agent in names?localStorage.agent:'claude'
  $('#harness').innerHTML=Object.entries(names).map(([key,name])=>
    `<label><input type="radio" name="agent" value="${key}" ${key===last?'checked':''}>${logo(key,false)}${name}</label>`).join('')
  const terms=launchable.terminals||[]
  const savedTerm=localStorage.terminal
  const chosenTerm=terms.some(t=>t.id===savedTerm)?savedTerm:(terms[0]?.id||'')
  terminalSelect.innerHTML=terms.map(t=>option(t.id,t.label+(t.running?' (running)':''))).join('')
  terminalSelect.value=chosenTerm
  terminalChoice.hidden=terms.length<=1
  $('#recent').innerHTML=launchable.directories.map(path=>
    `<button type="button" title="${esc(path)}">${icon('folder',13)}<span>${esc(path)}</span></button>`).join('')
  cwd.value=directory||launchable.directories[0]||''
  showModels()
  start.disabled=false
  cwd.focus()
}
async function startSession(request,label) {
  const seen=new Set(sessions.map(s=>s.id))
  const {tty,terminal}=await api('launch',request)
  started={tty:tty||'',terminal:terminal||'',seen,deadline:Date.now()+30000}
  toast(label)
  refresh()
}
// Discovery takes a moment. Select the new terminal's session once it appears.
function selectStarted() {
  if(!started) return
  const session=started.tty
    ? sessions.find(s=>s.tty===started.tty)
    : sessions.find(s=>!started.seen.has(s.id))
  if(session) {
    started=null
    choose(session.id)
  } else if(Date.now()>started.deadline) {
    const label=started.terminal||'your terminal'
    started=null
    toast(`The new session has not appeared. Check ${label}.`)
  }
}
$('#new').onclick=()=>openLauncher()
$('#launcher button').onclick=()=>launcher.close()
$('#harness').onchange=showModels
model.onchange=showEfforts
terminalSelect.onchange=()=>{localStorage.terminal=terminalSelect.value}
$('#recent').onclick=e=>{
  const button=e.target.closest('button')
  if(button) cwd.value=button.title
}
form.onsubmit=async e=>{
  e.preventDefault()
  if(start.disabled) return
  start.disabled=true
  launchError.hidden=true
  try {
    const payload={agent:agent(),cwd:cwd.value.trim(),model:model.value,effort:effort.value}
    if(terminalSelect.value) {
      payload.terminal=terminalSelect.value
      localStorage.terminal=terminalSelect.value
    }
    await startSession(payload,'Starting '+names[agent()]+'…')
    launcher.close()
    setView('sessions')
  } catch(err) {
    launchError.textContent=err.message
    launchError.hidden=false
  }
  finally {start.disabled=false}
}

const tracker=$('#tracker')
const sum=(rows,i,key)=>rows.reduce((n,row)=>n+(row.counts[i][key]||0),0)
function renderShares(rows,day) {
  const total=sum(rows,day,'total'), labels=[]
  let x=0
  const bars=Object.keys(names).map(agent=>{
    const value=sum(rows.filter(row=>row.agent===agent),day,'total')
    if(!value) return ''
    const width=100*value/total, start=x
    x+=width
    labels.push(names[agent]+' '+(width<1?'<1':Math.round(width))+'%')
    return `<rect class="${agent}" x="${start}" width="${width}" height="8"/>`
  })
  const label=labels.length?'Last 24h: '+labels.join(', '):'No tokens in the last 24h'
  setHTML($('#shares'),bars.join(''))
  $('#shares').setAttribute('aria-label',label)
  $('#tracker summary').title=label
}
const usd=n=>{
  const digits=n<100?2:0
  return n&&n<.01?'<$0.01':'$'+n.toLocaleString('en-US',{minimumFractionDigits:digits,maximumFractionDigits:digits})
}
function renderTracker({periods,rows}) {
  const columns=[...periods.keys()], month=periods.length-1, day=periods.indexOf('24h')
  const cells=(values,costs)=>values.map((n,i)=>`<td title="${n.toLocaleString()} tokens">${n?compact.format(n):'-'}${
    costs?.[i]?`<small>${usd(costs[i])}</small>`:''}</td>`).join('')
  const line=(label,values,kind='',costs)=>`<tr class="${kind}"><th scope="row">${label}</th>${cells(values,costs)}</tr>`
  const totals=(group,key='total')=>columns.map(i=>sum(group,i,key))
  const priced=(label,group,kind)=>line(label,totals(group),kind,totals(group,'cost'))
  const unpriced=[...new Set(rows.filter(row=>row.counts[month].total&&row.counts[month].cost==null)
    .map(row=>modelName(row.model)))]
  const ranked=group=>group.sort((a,b)=>sum(b[1],month,'total')-sum(a[1],month,'total'))
  const agents=ranked(Object.keys(names).map(agent=>[agent,rows.filter(row=>row.agent===agent)])
    .filter(([,group])=>group.length))
  const bodies=agents.map(([agent,group])=>`<tbody>${priced(logo(agent,false)+names[agent],group,'agent')}
    ${ranked(group.map(row=>[row.model,[row]])).map(([model,row])=>priced(`<span class="model-cell">${esc(modelName(model))}${modelBadge(model)}</span>`,row)).join('')}</tbody>`)
  const split=[
    ['Cached input',i=>sum(rows,i,'cached')],
    ['Other input',i=>sum(rows,i,'input')-sum(rows,i,'cached')],
    ['Output',i=>sum(rows,i,'output')]
  ]
  renderShares(rows,day)
  setHTML($('#tracker summary span'),compact.format(sum(rows,day,'total'))+'<span class="unit"> tokens</span> · 24h')
  setHTML($('#totals'),rows.length?`<table><thead><tr><th scope="col">Harness / model</th>
    ${periods.map(p=>`<th scope="col">${p}</th>`).join('')}</tr></thead>${bodies.join('')}
    <tfoot>${priced('All',rows,'agent')}${split.map(([label,value])=>line(label,columns.map(value))).join('')}</tfoot></table>
    <p>Rolling windows from local logs, including subagents. Input includes repeated context.</p>
    <p>Costs are estimates at standard API list prices, not what your plan bills.${
    unpriced.length?' Not priced or included: '+esc(unpriced.join(', '))+'.':''}</p>
    <div class="tracker-foot"><button type="button" class="open-stats">Open full Stats dashboard →</button></div>`
    :'<p>No token usage recorded in the last 30 days.</p><div class="tracker-foot"><button type="button" class="open-stats">Open full Stats dashboard →</button></div>')
}
async function refreshTracker() {
  try {renderTracker(await api('usage'))}
  catch {setHTML($('#tracker summary span'),'Tokens unavailable')}
}
const statsView=$('#stats-view')
function drawStats() {
  if(!statsData) return
  const scrollTop=statsView.scrollTop
  renderStats(statsView,statsData,statsState,{
    names, logo, limits:limitsData,
    onChange:patch=>{
      const refetch=('period' in patch && patch.period!==statsState.period)
        || ('agent' in patch && patch.agent!==statsState.agent)
      Object.assign(statsState,patch)
      if(patch.period) localStorage.statsPeriod=patch.period
      if(refetch) refreshStats()
      else drawStats()
    },
    onCopy:async text=>{
      try {
        await navigator.clipboard.writeText(text)
        toast('Stats summary copied to clipboard')
      } catch {
        toast('Could not copy to clipboard')
      }
    }
  })
  statsView.scrollTop=scrollTop
}
async function refreshStats() {
  const current=++statsGen
  if(!statsData) statsView.innerHTML='<div class="stats-shell"><div class="stats-loading">Crunching local transcripts…</div></div>'
  try {
    const query=`stats?period=${encodeURIComponent(statsState.period)}&agent=${encodeURIComponent(statsState.agent)}`
    const data=await api(query)
    if(current!==statsGen) return
    statsData=data
    if(view==='stats') drawStats()
  } catch(err) {
    if(current!==statsGen) return
    if(!statsData) statsView.innerHTML=`<div class="stats-shell"><div class="stats-empty">Could not load statistics: ${esc(err.message)}</div></div>`
  }
}
const unfinishedView=$('#unfinished-view')
const dismissed=JSON.parse(localStorage.dismissed||'{}')
let unfinished=null, reviewing=false, showDismissed=false
function drawUnfinished(error='') {
  if(unfinished) {
    const count=splitDismissed(unfinished.items,dismissed).open.length
    $('#unfinished-count').textContent=count
    $('#unfinished-count').hidden=!count
  }
  if(view==='unfinished') setHTML(unfinishedView,unfinishedPage(unfinished,{dismissed,showDismissed,reviewing,error,ago}))
}
async function refreshUnfinished(force=false) {
  if(reviewing) return
  try {
    const data=await api('unfinished'+(force?'?refresh=1':''))
    if(reviewing) return
    unfinished=data
    drawUnfinished()
  } catch(err) {drawUnfinished(err.message)}
}
async function reviewConversations() {
  reviewing=true
  drawUnfinished()
  try {unfinished=await api('unfinished',{})}
  catch(err) {toast(err.message)}
  finally {reviewing=false;drawUnfinished()}
}
async function resumeSession(button) {
  button.disabled=true
  try {
    const pref=localStorage.terminal
    const payload={resume:button.dataset.resume}
    if(['terminal','iterm','wt','console','desktop'].includes(pref)||(pref&&sessions.some(s=>s.terminal?.toLowerCase()===pref))) payload.terminal=pref
    await startSession(payload,'Resuming session…')
    setView('sessions')
  } catch(err) {toast(err.message)}
  finally {button.disabled=false}
}
unfinishedView.onclick=e=>{
  const button=e.target.closest('button')
  if(!button) return
  const {resume,open,start,dismiss,restore}=button.dataset
  if(resume) resumeSession(button)
  else if(open) {
    const session=sessions.find(s=>s.sid===open)
    if(!session) return toast('That session has closed. Refresh to resume it.')
    setView('sessions')
    choose(session.id)
  } else if(start) openLauncher(start)
  else if(dismiss||restore) {
    if(restore) delete dismissed[restore]
    else dismissed[dismiss]=unfinished.items.find(item=>item.key===dismiss).stamp
    localStorage.dismissed=JSON.stringify(dismissed)
    drawUnfinished()
  } else if('review' in button.dataset) reviewConversations()
  else if('toggle' in button.dataset) {showDismissed=!showDismissed;drawUnfinished()}
}
setInterval(()=>{if(!document.hidden&&view==='unfinished')refreshUnfinished()},120000)
function setView(next) {
  if(next===view) return
  view=next
  tracker.open=false
  if(view!=='sessions') {
    stopTerminalPoll()
    keyboard.blur()
  }
  $('main').hidden=view!=='sessions'
  statsView.hidden=view!=='stats'
  unfinishedView.hidden=view!=='unfinished'
  $$('.tabs button').forEach(b=>{
    const active=b.dataset.view===view
    b.classList.toggle('active',active)
    if(active) b.setAttribute('aria-current','page')
    else b.removeAttribute('aria-current')
  })
  if(view==='stats') {
    if(statsData) drawStats()
    refreshStats()
  } else if(view==='unfinished') {
    drawUnfinished()
    refreshUnfinished()
  } else if(mode==='terminal'&&detail?.pane) {
    terminalUnchanged=0
    scheduleTerminalPoll(120)
  }
}
$$('.tabs button').forEach(b=>b.onclick=()=>setView(b.dataset.view))
tracker.addEventListener('click',e=>{if(e.target.closest('.open-stats'))setView('stats')})
setInterval(()=>{if(!document.hidden){refreshTracker();if(view==='stats')refreshStats()}},30000)

const level=left=>left<10?'out':left<25?'low':''
function renderLimits({asOf,agents}) {
  limitsData={asOf,agents}
  const when=ts=>typeof ts==='number'?new Date(ts).toLocaleString([], {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}):ts
  const found=Object.keys(names).filter(agent=>agents[agent])
  // The header shows each agent's tightest limit.
  setHTML($('#left'),found.filter(agent=>agents[agent].length).map(agent=>{
    const tight=agents[agent].reduce((a,b)=>b.left<a.left?b:a), left=Math.floor(tight.left)
    return `<span class="${level(left)}" title="${esc(names[agent]+': '+left+'% left ('+tight.label+')')}">${logo(agent,false)}${left}%</span>`
  }).join(''))
  setHTML($('#limits'),`<h3>Plan limits left<small>as of ${new Date(asOf).toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})}</small><button>Refresh</button></h3>
    <dl>${found.map(agent=>`<dt>${logo(agent,false)}${names[agent]}</dt>${agents[agent].map(l=>`<dd class="${level(l.left)}">
      <span>${esc(l.label)}</span><svg viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true"><rect width="${l.left}" height="6"/></svg>
      <b>${Math.floor(l.left)}%</b><small>${l.resets?'resets '+esc(when(l.resets)):''}</small></dd>`).join('')
      ||'<dd>Unavailable. Check that the CLI is signed in.</dd>'}`).join('')}</dl>`)
  if(view==='stats'&&statsData) drawStats()
}
async function refreshLimits(force) {
  try {renderLimits(await api('limits'+(force?'?refresh=1':'')))}
  catch {setHTML($('#limits'),'<p>Plan limits unavailable.</p>')}
}
$('#limits').onclick=async e=>{
  const button=e.target.closest('button')
  if(!button) return
  $('#limits')._html=null
  button.disabled=true
  button.textContent='Checking…'
  await refreshLimits(true)
}
// The server caches answers, so most of these polls run no commands.
setInterval(()=>{if(!document.hidden)refreshLimits()},60000)
document.addEventListener('click',e=>{if(!e.target.closest('#tracker'))tracker.open=false})

$('#refresh').onclick=()=>{refresh(true);refreshTracker();refreshLimits(true);if(view==='stats')refreshStats();refreshUnfinished(true)}
document.addEventListener('visibilitychange',()=>{
  if(document.hidden) stopTerminalPoll()
  else {refresh();refreshTracker();if(view==='stats')refreshStats()}
})
$('#help').onclick=()=>$('#shortcuts').showModal()
$('#shortcuts button').onclick=()=>$('#shortcuts').close()
document.addEventListener('keydown',e=>{
  if(e.ctrlKey||e.metaKey||e.altKey||e.isComposing||$('dialog[open]'))return
  if(e.key==='Escape'){
    if(tracker.open)tracker.open=false
    else if(view!=='sessions')setView('sessions')
    else if(!$('#providers').hidden)showFilters(false)
    else if(e.target===search||e.target===reply||e.target===lineInput)e.target.blur()
    else if(agents.open) agents.open=false
    else if(!treeList.hidden&&detail?.git)toggleTrees(false)
    else $('#back').click()
    return
  }
  if(e.target===search||e.target===reply||e.target===lineInput)return
  if(e.key==='/'){setView('sessions');$('#back').click();search.focus();e.preventDefault()}
  if(e.key==='?')$('#help').click()
  if(e.key==='s'){e.preventDefault();setView(view==='stats'?'sessions':'stats');return}
  if(e.key==='u'){e.preventDefault();setView(view==='unfinished'?'sessions':'unfinished');return}
  if(e.key==='n'){e.preventDefault();openLauncher()}
  if(view!=='sessions')return
  if(e.key==='r'&&detail){
    e.preventDefault()
    if(!keyboard.hidden) keyboard.focus({preventScroll:true})
    else if(!lineForm.hidden) lineInput.focus({preventScroll:true})
    else if(!$('#composer').hidden) reply.focus()
  }
  if(e.key==='t'&&detail)setMode(mode==='terminal'?'chat':'terminal')
  if((e.key==='j'||e.key==='k')&&visible.length){
    const i=visible.indexOf(selected)+(e.key==='j'?1:-1)
    choose(visible[(i+visible.length)%visible.length])
    $('.item.selected')?.scrollIntoView({block:'nearest'})
  }
})
refresh()
refreshTracker()
refreshLimits()
refreshUnfinished()

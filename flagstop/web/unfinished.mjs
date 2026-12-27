import {icon,esc} from './html.mjs'

const icons={pull:'pull',branch:'branch',changes:'folder',chat:'chat'}
const notices={
  missing:'Install GitHub CLI (gh) to include pull requests and recognize squash merges.',
  unavailable:'Some pull requests could not be read. Merged branches may still be listed. Check gh auth status.'
}

// A dismissal holds only while the work stays exactly as it was.
export function splitDismissed(items,dismissed) {
  const hidden=item=>dismissed[item.key]===item.stamp
  return {open:items.filter(item=>!hidden(item)),done:items.filter(hidden)}
}

function sessionButton(s,ago) {
  const label=`<span>${esc(s.title)}</span><time>${ago(s.at)}</time>`
  if(s.live) return `<button data-open="${esc(s.sid)}" title="Go to open session">${icon('chat',13)}${label}</button>`
  return `<button data-resume="${esc(s.sid)}" title="${s.resumable?'Resume in terminal':'Its directory no longer exists'}" ${
    s.resumable?'':'disabled'}>${icon('terminal',13)}${label}</button>`
}

export function unfinishedRow(item,ago,hidden=false) {
  const title=item.url?`<a href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.title)}</a>`:esc(item.title)
  const start=!item.sessions.length&&item.cwd
    ?`<button data-start="${esc(item.cwd)}">${icon('plus',13)}<span>New session here</span></button>`:''
  const [action,name,label]=hidden?['restore','refresh','Restore']:['dismiss','close','Dismiss until it changes']
  return `<li class="work">${icon(icons[item.kind],17)}<div>
    <h3>${title}${item.live?'<span class="badge working">Open now</span>':''}</h3>
    <p class="work-ref">${esc(item.ref)}</p>
    ${item.evidence.map(line=>`<p>${esc(line)}</p>`).join('')}
    ${item.next?`<p class="work-next"><strong>Next</strong> ${esc(item.next)}</p>`:''}
    <div class="work-sessions">${item.sessions.map(s=>sessionButton(s,ago)).join('')}${start}</div></div>
    <time title="${new Date(item.at).toLocaleString()}">${ago(item.at)}</time>
    <button data-${action}="${esc(item.key)}" title="${label}" aria-label="${label}: ${esc(item.title)}">${icon(name,15)}</button></li>`
}

const section=(title,body,extra='')=>`<section><header><h2>${title}</h2>${extra}</header>${body}</section>`

export function unfinishedPage(data,{dismissed,showDismissed,reviewing,error,ago}) {
  const shell=body=>`<div class="work-shell">${body}</div>`
  if(!data) return shell(`<p class="blank">${error?'Could not check for unfinished work: '+esc(error):'Checking branches, worktrees and pull requests…'}</p>`)
  const {open,done}=splitDismissed(data.items,dismissed)
  const list=(items,hidden)=>`<ul>${items.map(item=>unfinishedRow(item,ago,hidden)).join('')}</ul>`
  const chats=open.filter(item=>item.kind==='chat'), work=open.filter(item=>item.kind!=='chat')
  const count=data.pending+' conversation'+(data.pending===1?'':'s')
  const review=reviewing?'<button disabled>Claude is reading…</button>'
    :data.pending?`<button data-review title="Sends titles, last requests and final replies to Claude Haiku">Review ${count} with Claude</button>`:''
  const blank=data.pending?'Git cannot tell whether a conversation finished. Claude can read how each one ended. This uses plan tokens.'
    :'No conversations ended with work outstanding.'
  return shell((error?`<p class="work-notice">Could not refresh: ${esc(error)}</p>`:'')
    +(data.notice?`<p class="work-notice">${notices[data.notice]}</p>`:'')
    +section('Never landed',work.length?list(work):'<p class="blank">Everything from recent sessions has landed.</p>')
    +section('Left hanging',chats.length?list(chats):`<p class="blank">${blank}</p>`,review)
    +(done.length?section('Dismissed',showDismissed?list(done,true):'',
      `<button data-toggle aria-expanded="${showDismissed}">${showDismissed?'Hide':'Show'} ${done.length}</button>`):''))
}

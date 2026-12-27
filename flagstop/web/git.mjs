import {icon,esc} from './html.mjs'

const branch=t=>t.branch||'Detached '+t.head.slice(0,7)
const count=n=>n+' worktree'+(n===1?'':'s')
const label=p=>p.repo+'#'+p.number+' · '+p.title+' → '+p.base+' · '+(p.reason||'Ready')
const methodNames={MERGE:'Create a merge commit',SQUASH:'Squash and merge',REBASE:'Rebase and merge'}
const notices={
  loading:['Checking…','Checking GitHub…'],
  missing:['PRs unavailable','Install GitHub CLI (gh) to see pull requests.'],
  unavailable:['PRs unavailable','Check gh auth status, repository access and connectivity.'],
  partial:['Partial list','Showing matches in the 100 most recently updated open PRs per repository.']
}

export function railGit(t) {
  if(!t) return ''
  const tip=[t.linked?'Linked worktree':'Primary worktree',branch(t),count(t.count),...t.pulls.map(label)]
  const pr=t.pulls[0]
  return `<small class="rail-git" title="${esc(tip.join(' · '))}">${icon('branch',13)}<span>${esc(branch(t))}</span>
    ${t.linked||t.count>1?`<span class="tree-count ${t.linked?'linked':''}">${icon('trees',13)}${t.linked?'Linked · ':''}${t.count}</span>`:''}
    ${pr?`<span class="pr ${pr.reason?'pending':''}">${icon('pull',13)}#${pr.number}${t.pulls.length>1?' +'+(t.pulls.length-1):''}</span>`:''}</small>`
}

function link(p,full=false) {
  return `<a class="pr ${p.reason?'pending':''}" href="https://github.com/${esc(p.repo)}/pull/${p.number}" target="_blank" rel="noopener noreferrer" title="${esc(label(p))}">
    ${icon('pull',14)}#${p.number}${full?`<span>${esc(p.title)}</span>`:''}${icon('external',11)}</a>`
}

function action(p,enabled) {
  if(p.reason) return `<span class="pr-reason">${esc(p.reason)}</span>`
  return `<button class="merge-pr" data-merge="${esc(p.revision)}" aria-label="Review merge of PR #${p.number}" ${enabled?'':'disabled'}>Merge…</button>`
}

export function gitSummary({trees,repo,notice},enabled) {
  const [t]=trees, [p]=t.pulls
  const toggle=`${icon('branch',15)}<strong title="${esc(branch(t))}">${esc(branch(t))}</strong>
    <span class="tree-count ${t.linked?'linked':''}" title="${count(trees.length)}">${icon('trees',14)}${t.linked?'Linked · ':''}${trees.length}<span>${trees.length===1?'worktree':'worktrees'}</span></span>
    ${icon('chevron',14)}`
  let summary=''
  if(t.pulls.length===1) summary=link(p)+action(p,enabled)
  else if(t.pulls.length) summary=`<button data-expand>${t.pulls.length} open PRs</button>`
  else if(repo&&t.branch) {
    const other=trees.slice(1).reduce((n,tree)=>n+tree.pulls.length,0)
    if(other) summary=`<button data-expand>${other} PR${other===1?'':'s'} elsewhere</button>`
    else if(notice) {
      const [status,hint]=notices[notice]
      summary=`<button data-expand title="${hint}">${status}</button>`
    } else summary='No open PR'
  }
  return {toggle,summary}
}

export function worktrees({trees,repo,notice},sessions,selected,enabled) {
  const header=repo?`<a href="https://github.com/${esc(repo)}" target="_blank" rel="noopener noreferrer">${esc(repo)} ${icon('external',11)}</a>`:'Local Git'
  return `<div class="git-caption">${header} · ${count(trees.length)}</div>`+trees.map((t,i)=>{
    const others=sessions.filter(s=>s.id!==selected&&s.git?.path===t.path)
    const jumps=others.map(s=>`<button class="git-jump" data-session="${esc(s.id)}" title="Go to session · ${esc(s.title)}">${esc(s.title)} →</button>`).join('')
    const prs=t.pulls.map(p=>`<div class="tree-pr">${link(p,true)}<span class="pr-base" title="${esc(p.repo+' · '+p.base)}">→ ${esc(p.base)}</span>${action(p,enabled)}</div>`).join('')
    return `<div class="tree">
      <div class="tree-info">${icon('branch',14)}<strong>${esc(branch(t))}</strong>
      ${i===0?'<span class="here">Current</span>':''}${t.linked?'Linked':'Primary'}${t.locked?' · Locked':''}
      <code>${esc(t.head.slice(0,7))||'No commits'}</code></div>
      <div class="tree-path">${esc(t.path)}</div>${jumps}${prs}</div>`
  }).join('')+(notice?`<p>${notices[notice][1]}</p>`:'')
}

export function mergeInfo(t,p) {
  return {
    body:`<strong>${esc(p.repo)}</strong>${link(p,true)}
      <div class="merge-refs"><bdi>${esc(t.branch)}</bdi> → <bdi>${esc(p.base)}</bdi></div>
      <code>${esc(t.path)} · ${esc(p.head.slice(0,12))}</code>`,
    options:p.methods.map(m=>`<option value="${esc(m)}">${esc(methodNames[m])}</option>`).join('')
  }
}

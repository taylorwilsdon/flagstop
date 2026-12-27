import test from 'node:test'
import assert from 'node:assert/strict'
import {railGit,gitSummary,worktrees,mergeInfo} from '../flagstop/web/git.mjs'

const pr={repo:'org/demo',number:9,base:'main',head:'a'.repeat(40),title:'Fix <img src=x> & "quotes"',
  methods:['SQUASH','REBASE'],revision:'rev',reason:''}
const primary={branch:'main',head:pr.head,path:'/primary',linked:false,pulls:[]}
const linked={branch:'feature/<svg>',head:pr.head,path:'/topic & fix',linked:true,pulls:[pr]}
const git={repo:pr.repo,trees:[linked,primary],notice:''}

test('branch and worktree summary, PR links and confirmation escape all labels',()=>{
  const rail=railGit({...linked,count:2})
  assert.match(rail,/Linked · 2/)
  assert.match(rail,/#9/)
  const {toggle,summary}=gitSummary(git,true)
  assert.match(toggle,/feature\/?&lt;svg&gt;/)
  assert.match(summary,/href="https:\/\/github.com\/org\/demo\/pull\/9" target="_blank" rel="noopener noreferrer"/)
  assert.match(summary,/data-merge="rev"/)
  assert.match(gitSummary(git,false).summary,/disabled/)
  const {body,options}=mergeInfo(linked,pr)
  assert.match(body,/Fix &lt;img src=x&gt; &amp; &quot;quotes&quot;/)
  assert.match(body,/\/topic &amp; fix/)
  assert.match(options,/SQUASH/)
  assert.doesNotMatch(options,/value="MERGE"/)
  assert.doesNotMatch(rail+toggle+summary+body,/<img|<svg>/)
})

test('multiple worktrees expose sibling sessions and keep drafts read-only',()=>{
  const draft={...pr,reason:'Draft',methods:[],revision:undefined}
  const info={...git,trees:[primary,{...linked,pulls:[draft]}]}
  assert.match(gitSummary(info,true).summary,/1 PR elsewhere/)
  const html=worktrees(info,[{id:'other',title:'<script>',git:linked}],'current',true)
  assert.match(html,/data-session="other"/)
  assert.match(html,/&lt;script&gt;/)
  assert.match(html,/Draft/)
  assert.doesNotMatch(html,/data-merge/)
  assert.match(html,/Current.*Primary/)
  assert.match(html,/Linked/)
})

test('multiple matches require explicit selection, missing Git stays hidden',()=>{
  const info={...git,trees:[{...linked,pulls:[pr,{...pr,number:10,revision:'other'}]}]}
  assert.match(gitSummary(info,true).summary,/2 open PRs/)
  assert.doesNotMatch(gitSummary(info,true).summary,/data-merge/)
  assert.equal(worktrees(info,[],'',true).match(/data-merge=/g).length,2)
  assert.equal(railGit(null),'')
  assert.match(railGit({...primary,branch:'',count:1}),/Detached aaaaaaa/)
})

import test from 'node:test'
import assert from 'node:assert/strict'
import {splitDismissed,unfinishedPage} from '../flagstop/web/unfinished.mjs'

const item={key:'work:a',stamp:'1',kind:'branch',title:'<img src=x>',ref:'~/a & b',at:1,live:false,url:null,
  cwd:'~/a "b"',evidence:['1 <b>commit'],sessions:[]}
const state={dismissed:{},showDismissed:false,reviewing:false,error:'',ago:()=>'2d'}
const page=(items,changes={},data={})=>unfinishedPage({items,notice:'',pending:0,...data},{...state,...changes})

test('items escape every label and offer a new session when none match',()=>{
  const html=page([item])
  assert.doesNotMatch(html,/<img|<b>/)
  assert.match(html,/data-start="~\/a &quot;b&quot;"/)
  assert.match(html,/data-dismiss="work:a"/)
})

test('closed sessions resume, open ones are selected and missing directories are disabled',()=>{
  const s={sid:'one',title:'<script>',at:1,live:false,resumable:true}
  const html=page([{...item,live:true,sessions:[s,{...s,sid:'two',live:true},{...s,sid:'three',resumable:false}]}])
  assert.match(html,/data-resume="one" title="Resume in terminal" >/)
  assert.match(html,/data-open="two"/)
  assert.match(html,/data-resume="three"[^>]*disabled/)
  assert.doesNotMatch(html,/<script>|data-start/)
})

test('a dismissed item returns when its work changes',()=>{
  const dismissed={'work:a':'1'}
  assert.equal(splitDismissed([item],dismissed).open.length,0)
  assert.equal(splitDismissed([{...item,stamp:'2'}],dismissed).open.length,1)
  assert.doesNotMatch(page([item],{dismissed}),/class="work"/)
  assert.match(page([item],{dismissed,showDismissed:true}),/data-restore="work:a"/)
})

test('review is explicit, and loading and failures are visible',()=>{
  assert.match(page([],{},{pending:3}),/data-review.*Review 3 conversations with Claude/)
  assert.doesNotMatch(page([]),/data-review/)
  assert.doesNotMatch(page([],{reviewing:true},{pending:3}),/data-review/)
  assert.match(page([],{},{notice:'missing'}),/Install GitHub CLI/)
  assert.match(unfinishedPage(null,state),/Checking/)
  assert.match(unfinishedPage(null,{...state,error:'<x>'}),/&lt;x&gt;/)
})

import test from 'node:test'
import assert from 'node:assert/strict'
import {subagentSummary,subagentRow} from '../flagstop/web/html.mjs'

test('subagent summary previews active work and handles an empty session',()=>{
  assert.equal(subagentSummary([]),'')
  const summary=subagentSummary([{status:'done',task:'Earlier'},{status:'running',task:'Review <code>'}])
  assert.match(summary,/2 subagents/)
  assert.match(summary,/1 running/)
  assert.match(summary,/Review &lt;code&gt;/)
  assert.doesNotMatch(summary,/Earlier/)
})

test('child activity uses plain text and known status labels',()=>{
  const row=subagentRow({task:'Check <b>',name:'<img>',model:'a&b',status:'" onclick="x',
    tools:['Read <script>','Bash npm test']})
  assert.doesNotMatch(row,/<b>|<img|<script|onclick/)
  assert.match(row,/Unconfirmed/)
  assert.match(row,/a&amp;b/)
  assert.match(row,/Read &lt;script&gt;.*→.*Bash npm test/)
})

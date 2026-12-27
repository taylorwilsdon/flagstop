import test from 'node:test'
import assert from 'node:assert/strict'
import {toolRow} from '../flagstop/web/html.mjs'

test('chat rows pair each action with an explicit outcome',()=>{
  const command={text:'exec_command',target:'npm test'}
  const html=toolRow({...command,status:'failed',result:'Exit 1'})
  assert.match(html,/Run command/)
  assert.match(html,/npm test/)
  assert.match(html,/Failed · Exit 1/)
  assert.match(toolRow({...command,status:'unknown'}),/No result recorded/)
  assert.match(toolRow({text:'docs.lookup',status:'returned'}),/Result returned/)
})

test('tool data is plain text, even with malformed status and names',()=>{
  const html=toolRow({text:'<b>name</b>',target:'<img>',status:'" onclick="oops',result:'<script>'})
  assert.doesNotMatch(html,/<b>|<img|<script|onclick/)
  assert.match(html,/&lt;img&gt;/)
  assert.match(html,/No result recorded/)
})

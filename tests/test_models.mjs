import assert from 'node:assert/strict'
import test from 'node:test'
import {describeModel, modelName, modelDescriptor} from '../flagstop/web/models.mjs'
import {modelBadge, subagentRow} from '../flagstop/web/html.mjs'
import {buildMarkdownSummary} from '../flagstop/web/stats.mjs'

test('pretty-prints GGUF quantizations from any harness', () => {
  const qwen = describeModel('unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M')
  assert.equal(qwen.name, 'Qwen 4 35B A3B')
  assert.equal(qwen.badge, 'Local · GGUF Q4_K_M')
  assert.equal(qwen.descriptor, 'Local GGUF · 35B parameters, A3B active (MoE) · 4-bit Q4_K_M (Unsloth Dynamic) quantization')
  assert.equal(qwen.local, true)
  assert.equal(qwen.quant, 'Q4_K_M')
  assert.equal(qwen.total, '35B')
  assert.equal(qwen.active, 'A3B')
  assert.match(qwen.title, /unsloth\/Qwen4-35B-A3B-GGUF:UD-Q4_K_M$/)

  const glimmer = describeModel('meta-models/Claude-Glimmer-1.5-30B-GGUF:INT4-Q4_K')
  assert.equal(glimmer.name, 'Claude Glimmer 1.5 30B')
  assert.equal(glimmer.badge, 'Local · GGUF Q4_K')
  assert.equal(glimmer.descriptor, 'Local GGUF · 30B parameters · 4-bit Q4_K (INT4) quantization')
  assert.equal(modelName('meta-models/Claude-Glimmer-1.5-30B-GGUF:INT4-Q4_K'), 'Claude Glimmer 1.5 30B')
})

test('parses generic open models, Ollama tags and file extensions', () => {
  assert.equal(modelName('meta-llama/Llama-3.1-8B-Instruct'), 'Llama 3.1 8B Instruct')
  assert.equal(modelDescriptor('meta-llama/Llama-3.1-8B-Instruct'), 'Open weights · 8B parameters')
  assert.equal(modelName('Qwen2.5-7B-Q4_K_M.gguf'), 'Qwen 2.5 7B')
  assert.equal(modelName('qwen3:8b-q4_K_M'), 'Qwen 3 8B')
  assert.equal(modelName('llama3.1:8b'), 'Llama 3.1 8B')
  assert.equal(modelName('x/Qwen3-30B-A3B-GGUF:IQ4_XS'), 'Qwen 3 30B A3B')
  assert.match(describeModel('x/Qwen3-30B-A3B-GGUF:IQ4_XS').descriptor, /4-bit IQ4_XS/)
  assert.equal(modelName('unsloth/DeepSeek-R1-Distill-Qwen-32B-GGUF:Q6_K'), 'DeepSeek R1 Distill Qwen 32B')
})

test('leaves proprietary aliases and undecodable IDs alone', () => {
  assert.equal(modelName('claude-opus-5-5'), 'Claude Opus 5.5')
  assert.equal(modelName('gpt-6.3-astra'), 'GPT-6.3 Astra')
  assert.equal(modelName('gemini-4-argon'), 'Gemini 4 Argon')
  assert.equal(modelName('opus'), 'opus')
  assert.equal(modelName('my-custom-model'), 'my-custom-model')
  assert.equal(describeModel('claude-opus-5-5').badge, '')
  assert.equal(describeModel('').name, '')
})

test('badge carries the raw ID on hover and is absent for proprietary models', () => {
  const badge = modelBadge('unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M')
  assert.match(badge, /class="model-badge local"/)
  assert.match(badge, /Local · GGUF Q4_K_M/)
  assert.match(badge, /title="[^"]*unsloth\/Qwen4-35B-A3B-GGUF:UD-Q4_K_M"/)
  assert.equal(modelBadge('claude-opus-5-5'), '')
  const row = subagentRow({status: 'done', task: 'Fix it', name: 'Fix it',
    model: 'meta-models/Claude-Glimmer-1.5-30B-GGUF:INT4-Q4_K', tools: []})
  assert.match(row, /Claude Glimmer 1\.5 30B/)
  assert.match(row, /Local · GGUF Q4_K/)
  // The raw ID appears only in the hover title, not as visible text.
  assert.match(row, /title="[^"]*meta-models\/Claude-Glimmer-1\.5-30B-GGUF:INT4-Q4_K"/)
})

test('markdown summary includes the plain-English descriptor', () => {
  const md = buildMarkdownSummary({
    period: '30d', agent: '', totals: {total: 1000, input: 900, cached: 900, output: 100,
      cost: 0, saved: 0, requests: 2, sessions: 1, active_minutes: 5},
    streak: {current: 1, longest: 1, active_days: 1},
    agents: {claude: {total: 1000, cost: 0, requests: 2}, codex: {total: 0, cost: 0, requests: 0},
      agy: {total: 0, cost: 0, requests: 0}},
    models: [{agent: 'claude', model: 'unsloth/Qwen4-35B-A3B-GGUF:UD-Q4_K_M', total: 1000,
      input: 900, cached: 900, cost: 0, priced: false}]
  }, {claude: 'Claude Code', codex: 'Codex', agy: 'Antigravity'})
  assert.match(md, /\*\*Qwen 4 35B A3B\*\* \(Claude Code, Local GGUF/)
  assert.doesNotMatch(md, /unsloth\/Qwen4/)
})

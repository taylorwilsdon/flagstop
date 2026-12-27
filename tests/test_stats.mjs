import assert from 'node:assert/strict'
import test from 'node:test'
import {
  formatUsd, formatPct, formatDuration, formatDelta, chronotypeSummary, buildMarkdownSummary
} from '../flagstop/web/stats.mjs'

test('formats currency, percentages, durations and deltas', () => {
  assert.equal(formatUsd(0), '$0.00')
  assert.equal(formatUsd(0.004), '<$0.01')
  assert.equal(formatUsd(12.345), '$12.35')
  assert.equal(formatUsd(1234.5), '$1,235')
  assert.equal(formatPct(0), '0%')
  assert.equal(formatPct(0.0005), '<0.1%')
  assert.equal(formatPct(0.914), '91.4%')
  assert.equal(formatDuration(0), '0m')
  assert.equal(formatDuration(45), '45m')
  assert.equal(formatDuration(125), '2h 5m')
  assert.deepEqual(formatDelta(150, 100), {text:'↑ 50%', dir:'up'})
  assert.deepEqual(formatDelta(75, 100), {text:'↓ 25%', dir:'down'})
  assert.equal(formatDelta(10, null), null)
})

test('chronotype summary identifies peak window and time splits', () => {
  const grid = Array.from({length:7}, () => Array.from({length:24}, () => [0, 0, 0]))
  // Heavy afternoon coding on Thursday (day index 3, hours 14-16).
  grid[3][14] = [5000, 1.0, 10]
  grid[3][15] = [6000, 1.2, 12]
  grid[3][16] = [4000, 0.8, 8]
  grid[1][22] = [5000, 1.0, 10]
  const summary = chronotypeSummary(grid)
  assert.equal(summary.peakDay, 'Thu')
  assert.equal(summary.peakWindow, '2 PM–5 PM')
  const afternoon = summary.splits.find(s => s.label === 'Afternoon')
  const evening = summary.splits.find(s => s.label === 'Evening')
  assert.equal(afternoon.share, 0.75)
  assert.equal(evening.share, 0.25)
})

test('markdown summary includes key aggregates without private paths', () => {
  const data = {
    period: '7d',
    agent: '',
    totals: {total: 12_500_000, input: 11_000_000, cached: 9_900_000, output: 1_500_000,
             cost: 42.5, saved: 88.25, requests: 320, sessions: 14, active_minutes: 185},
    streak: {current: 6, longest: 10, active_days: 19},
    agents: {claude: {total: 10_000_000, cost: 35, requests: 250},
             codex: {total: 2_500_000, cost: 7.5, requests: 70}, agy: {total: 0, cost: 0, requests: 0}},
    models: [{agent: 'claude', model: 'claude-opus-5-5', total: 10_000_000, input: 9_000_000,
              cached: 8_100_000, cost: 35, priced: true}],
    projects: [{name: 'secret-repo', path: '~/private/secret-repo', total: 10_000_000}]
  }
  const md = buildMarkdownSummary(data, {claude:'Claude Code', codex:'Codex', agy:'Antigravity'}, m => m)
  assert.match(md, /Flagstop AI Stats — Last 7 days/)
  assert.match(md, /saved \$88\.25/)
  assert.match(md, /3h 5m/)
  assert.match(md, /Claude Code/)
  assert.doesNotMatch(md, /secret-repo/)
})

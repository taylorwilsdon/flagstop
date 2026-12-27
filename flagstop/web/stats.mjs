import {icon, esc, modelBadge} from './html.mjs'
import {modelName, modelDescriptor} from './models.mjs'

const compact = new Intl.NumberFormat('en', {notation:'compact', maximumSignificantDigits:3})
const intFmt = new Intl.NumberFormat('en')
const AGENTS = ['claude', 'codex', 'agy']
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const PERIOD_LABELS = {'1h':'Last hour', '24h':'Last 24 hours', '7d':'Last 7 days', '30d':'Last 30 days', '90d':'Last 90 days', all:'All time'}
const MODEL_CLASSES = ['m-c0', 'm-c1', 'm-c2', 'm-c3', 'm-c4', 'm-c5']
const TOKEN_SERIES = [
  {key:'cached', label:'Cache read', cls:'seg-cached'},
  {key:'written', label:'Cache write', cls:'seg-written'},
  {key:'fresh', label:'Fresh input', cls:'seg-fresh'},
  {key:'output', label:'Output', cls:'seg-output'}
]

function stackedBarSVG(segments, cls, height = 6) {
  let x = 0
  const rects = segments.filter(s => s.pct > 0).map(s => {
    const start = x
    x += s.pct
    const tip = s.title ? `<title>${esc(s.title)}</title>` : ''
    return `<rect class="${s.cls}" x="${start.toFixed(2)}" width="${s.pct.toFixed(2)}" height="${height}">${tip}</rect>`
  }).join('')
  return `<svg class="${cls}" viewBox="0 0 100 ${height}" preserveAspectRatio="none" aria-hidden="true">${rects}</svg>`
}

export function formatTokens(n) {
  if (!n) return '0'
  return compact.format(n)
}

export function formatUsd(n) {
  if (!n) return '$0.00'
  const abs = Math.abs(n)
  const sign = n < 0 ? '-' : ''
  if (abs < 0.01) return sign + '<$0.01'
  const digits = abs < 100 ? 2 : abs < 1000 ? 1 : 0
  return sign + '$' + abs.toLocaleString('en-US', {minimumFractionDigits:digits, maximumFractionDigits:digits})
}

export function formatPct(ratio, digits = 1) {
  if (!Number.isFinite(ratio) || ratio <= 0) return '0%'
  const pct = ratio * 100
  if (pct < 0.1) return '<0.1%'
  if (pct >= 99.95) return '100%'
  return pct.toFixed(digits).replace(/\.0$/, '') + '%'
}

export function formatDuration(minutes) {
  if (!minutes || minutes <= 0) return '0m'
  const h = Math.floor(minutes / 60)
  const m = Math.round(minutes % 60)
  if (!h) return `${m}m`
  if (!m) return `${h}h`
  return `${h}h ${m}m`
}

export function formatDelta(current, previous) {
  if (previous == null) return null
  if (!previous) return current > 0 ? {text:'New', dir:'up'} : null
  const pct = ((current - previous) / previous) * 100
  if (!Number.isFinite(pct) || Math.abs(pct) < 0.5) return {text:'0%', dir:'flat'}
  const arrow = pct > 0 ? '↑' : '↓'
  const val = Math.abs(pct) >= 100 ? Math.round(Math.abs(pct)) : Math.abs(pct).toFixed(0)
  return {text:`${arrow} ${val}%`, dir:pct > 0 ? 'up' : 'down'}
}

export function formatHour(h) {
  const hr = ((h % 24) + 24) % 24
  if (hr === 0) return '12 AM'
  if (hr === 12) return '12 PM'
  return hr < 12 ? `${hr} AM` : `${hr - 12} PM`
}

export function chronotypeSummary(grid) {
  const hourTotals = Array(24).fill(0)
  const dayTotals = Array(7).fill(0)
  let total = 0
  for (let d = 0; d < 7; d++) {
    for (let h = 0; h < 24; h++) {
      const v = grid?.[d]?.[h]?.[0] || 0
      hourTotals[h] += v
      dayTotals[d] += v
      total += v
    }
  }
  if (!total) return null
  // Best 3-hour sliding window
  let bestStart = 0, bestSum = -1
  for (let h = 0; h < 24; h++) {
    const s = hourTotals[h] + hourTotals[(h + 1) % 24] + hourTotals[(h + 2) % 24]
    if (s > bestSum) { bestSum = s; bestStart = h }
  }
  const bestDay = dayTotals.indexOf(Math.max(...dayTotals))
  const sumRange = (a, b) => {
    let s = 0
    for (let h = a; h < b; h++) s += hourTotals[h]
    return s
  }
  const splits = [
    {label:'Morning', range:'6a–12p', share:sumRange(6, 12) / total, cls:'morning'},
    {label:'Afternoon', range:'12p–6p', share:sumRange(12, 18) / total, cls:'afternoon'},
    {label:'Evening', range:'6p–12a', share:sumRange(18, 24) / total, cls:'evening'},
    {label:'Night', range:'12a–6a', share:sumRange(0, 6) / total, cls:'night'}
  ]
  return {
    peakWindow: `${formatHour(bestStart)}–${formatHour(bestStart + 3)}`,
    peakDay: DAYS[bestDay],
    splits
  }
}

export function buildMarkdownSummary(data, names, modelNameFn = modelName, descriptorFn = modelDescriptor) {
  const t = data.totals || {}
  const periodLabel = PERIOD_LABELS[data.period] || data.period
  const scope = data.agent ? names[data.agent] : 'All harnesses'
  const cacheRate = t.input ? formatPct(t.cached / t.input) : '0%'
  const lines = [
    `## Flagstop AI Stats — ${periodLabel} (${scope})`,
    `- **Tokens:** ${formatTokens(t.total)} (${intFmt.format(t.requests || 0)} requests across ${intFmt.format(t.sessions || 0)} sessions)`,
    `- **Est. API Value:** ${formatUsd(t.cost)}${t.saved > 0 ? ` (saved ${formatUsd(t.saved)} via ${cacheRate} cache hits)` : ''}`,
    `- **Active Time:** ${formatDuration(t.active_minutes)} · **Streak:** ${data.streak?.current || 0}d (${data.streak?.active_days || 0}/${data.streak?.window_days || 30} active days)`
  ]
  if (!data.agent) {
    const activeAgents = AGENTS
      .map(a => [a, data.agents?.[a]])
      .filter(([, v]) => v?.total)
      .sort((a, b) => b[1].total - a[1].total)
    if (activeAgents.length) {
      lines.push('', '### By Harness')
      for (const [a, v] of activeAgents) {
        const share = t.total ? formatPct(v.total / t.total, 0) : '0%'
        lines.push(`- **${names[a]}:** ${formatTokens(v.total)} (${share}) · ${formatUsd(v.cost)} · ${intFmt.format(v.requests)} reqs`)
      }
    }
  }
  const topModels = (data.models || []).slice(0, 5)
  if (topModels.length) {
    lines.push('', '### Top Models')
    for (const m of topModels) {
      const cPct = m.input ? formatPct(m.cached / m.input, 0) : '0%'
      const descriptor = descriptorFn(m.model)
      lines.push(`- **${modelNameFn(m.model)}** (${names[m.agent]}${descriptor ? ', ' + descriptor : ''}): ${formatTokens(m.total)} · ${m.priced ? formatUsd(m.cost) : 'unpriced'} · ${cPct} cached`)
    }
  }
  return lines.join('\n')
}

function metricValue(item, metric) {
  if (metric === 'cost') return item.cost || 0
  if (metric === 'requests') return item.requests || 0
  return item.total || 0
}

function formatMetric(value, metric) {
  if (metric === 'cost') return formatUsd(value)
  if (metric === 'requests') return compact.format(value)
  return formatTokens(value)
}

function sparklineSVG(buckets, metric) {
  const vals = buckets.map(b => metricValue(b, metric))
  const max = Math.max(...vals, 0)
  if (!max || vals.length < 2) return ''
  const w = 120, h = 30, pad = 2
  const step = (w - pad * 2) / (vals.length - 1)
  const pts = vals.map((v, i) => [pad + i * step, h - pad - (v / max) * (h - pad * 2)])
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
  const area = `${line} L${pts[pts.length - 1][0].toFixed(1)},${h} L${pts[0][0].toFixed(1)},${h} Z`
  return `<svg class="kpi-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
    <path class="spark-area" d="${area}"/><path class="spark-line" d="${line}"/></svg>`
}

function ringSVG(ratio) {
  const r = 17, c = 2 * Math.PI * r
  const clamped = Math.max(0, Math.min(1, ratio || 0))
  const dash = (clamped * c).toFixed(2)
  return `<svg class="kpi-ring" viewBox="0 0 44 44" width="44" height="44" aria-hidden="true">
    <circle class="ring-track" cx="22" cy="22" r="${r}"/>
    <circle class="ring-fill" cx="22" cy="22" r="${r}" stroke-dasharray="${dash} ${c.toFixed(2)}" transform="rotate(-90 22 22)"/></svg>`
}

function renderKPIs(data, state) {
  const t = data.totals || {}
  const prev = data.previous
  const cacheRate = t.input ? t.cached / t.input : 0
  const freshIn = Math.max(0, (t.input || 0) - (t.cached || 0) - (t.written || 0))
  const avgTurn = t.requests ? Math.round(t.total / t.requests) : 0
  const blended = t.total && t.cost ? (t.cost / t.total) * 1e6 : 0
  const turnsPerSession = t.sessions ? (t.requests / t.sessions).toFixed(1) : '0'
  const tokDelta = formatDelta(t.total, prev?.total)
  const costDelta = formatDelta(t.cost, prev?.cost)
  const prevLabel = data.period === '1h' ? 'prev 1h' : data.period === '24h' ? 'prev 24h' : 'prev 7d'
  const perDay = data.days ? formatTokens(Math.round(t.total / data.days)) + ' / day' : ''
  const subShare = t.total && data.subagents?.total ? formatPct(data.subagents.total / t.total, 0) + ' subagents' : formatTokens(t.output) + ' output'
  const peak = data.records?.busiest_day
  const streak = data.streak || {current:0, longest:0, active_days:0, window_days:30}

  return `<section class="stats-kpis" aria-label="Key metrics">
    <article class="stat-card kpi">
      <div class="kpi-head"><span>Total tokens</span>${tokDelta
        ? `<span class="delta ${tokDelta.dir}" title="Compared to ${prevLabel}">${tokDelta.text}</span>`
        : (perDay ? `<span class="kpi-pill">${perDay}</span>` : '')}</div>
      <div class="kpi-main">
        <strong title="${intFmt.format(t.total || 0)} tokens">${formatTokens(t.total)}</strong>
        ${sparklineSVG(data.buckets || [], 'tokens')}
      </div>
      <div class="kpi-foot">${intFmt.format(t.requests || 0)} turns · ${formatTokens(avgTurn)} avg/turn</div>
    </article>

    <article class="stat-card kpi">
      <div class="kpi-head"><span>Est. API value</span>${t.saved > 0.005
        ? `<span class="delta saved" title="Estimated API savings from prompt caching">Saved ${formatUsd(t.saved)}</span>`
        : (costDelta ? `<span class="delta ${costDelta.dir}">${costDelta.text}</span>` : '')}</div>
      <div class="kpi-main">
        <strong title="Estimated API list price: ${formatUsd(t.cost)}">${formatUsd(t.cost)}</strong>
        ${sparklineSVG(data.buckets || [], 'cost')}
      </div>
      <div class="kpi-foot">${t.cost_no_cache > 0
        ? `List ${formatUsd(t.cost_no_cache)} · ${formatUsd(blended)}/1M`
        : 'API list price estimate'}</div>
    </article>

    <article class="stat-card kpi kpi-ring-card">
      <div class="kpi-copy">
        <div class="kpi-head"><span>Cache hit rate</span></div>
        <div class="kpi-main"><strong>${formatPct(cacheRate)}</strong></div>
        <div class="kpi-foot">${formatTokens(t.cached)} cached · ${formatTokens(freshIn)} fresh</div>
      </div>
      ${ringSVG(cacheRate)}
    </article>

    <article class="stat-card kpi">
      <div class="kpi-head"><span>Sessions &amp; focus</span><span class="kpi-pill">${icon('clock', 12)}${formatDuration(t.active_minutes)}</span></div>
      <div class="kpi-main"><strong>${intFmt.format(t.sessions || 0)}</strong><span class="kpi-sub">sessions</span></div>
      <div class="kpi-foot">${turnsPerSession} turns/session · ${subShare}</div>
    </article>

    <article class="stat-card kpi">
      <div class="kpi-head"><span>Momentum</span><span class="kpi-pill">${streak.active_days}/${streak.window_days}d active</span></div>
      <div class="kpi-main"><span class="streak-flame">${icon('flame', 20)}</span><strong>${streak.current}d</strong><span class="kpi-sub">streak</span></div>
      <div class="kpi-foot">${peak ? `Peak: ${formatTokens(peak.tokens)} (${esc(peak.label.split(', ')[1] || peak.label)})` : `Best streak: ${streak.longest}d`}</div>
    </article>
  </section>`
}

function niceMax(value) {
  if (!value || value <= 0) return 1
  const exp = Math.pow(10, Math.floor(Math.log10(value)))
  const frac = value / exp
  const nice = frac <= 1.2 ? 1.2 : frac <= 1.5 ? 1.5 : frac <= 2 ? 2 : frac <= 3 ? 3 : frac <= 5 ? 5 : frac <= 8 ? 8 : 10
  return nice * exp
}

function renderTimeline(data, state, names) {
  const buckets = data.buckets || []
  const metric = state.metric
  const stack = metric === 'tokens' ? state.stack : 'agent'
  const values = buckets.map(b => metricValue(b, metric))
  const rawMax = Math.max(...values, 0)
  const yMax = niceMax(rawMax)
  const nonZero = values.filter(v => v > 0)
  const avg = nonZero.length ? values.reduce((a, b) => a + b, 0) / buckets.length : 0
  const peakIdx = rawMax > 0 ? values.indexOf(rawMax) : -1

  const W = 920, H = 250, padL = 56, padR = 18, padT = 22, padB = 30
  const plotW = W - padL - padR
  const plotH = H - padT - padB
  const colW = buckets.length ? plotW / buckets.length : plotW
  const barW = Math.max(4, Math.min(34, colW * 0.66))

  // Y gridlines (4 steps)
  const gridLines = [0, 0.25, 0.5, 0.75, 1].map(f => {
    const y = padT + plotH * (1 - f)
    const val = yMax * f
    return `<g class="grid-row">
      <line x1="${padL}" x2="${W - padR}" y1="${y.toFixed(1)}" y2="${y.toFixed(1)}"/>
      <text x="${padL - 10}" y="${(y + 4).toFixed(1)}" text-anchor="end">${esc(f === 0 ? '0' : formatMetric(val, metric))}</text>
    </g>`
  }).join('')

  // Average reference line
  let avgLine = ''
  if (avg > 0 && rawMax > 0) {
    const ay = padT + plotH * (1 - avg / yMax)
    avgLine = `<g class="avg-line">
      <line x1="${padL}" x2="${W - padR}" y1="${ay.toFixed(1)}" y2="${ay.toFixed(1)}"/>
      <rect x="${W - padR - 74}" y="${(ay - 10).toFixed(1)}" width="72" height="18" rx="5"/>
      <text x="${W - padR - 38}" y="${(ay + 3).toFixed(1)}" text-anchor="middle">Avg ${esc(formatMetric(avg, metric))}</text>
    </g>`
  }

  // X-axis label stride
  const labelEvery = buckets.length <= 12 ? 1 : buckets.length <= 24 ? 3 : buckets.length <= 30 ? 5 : Math.ceil(buckets.length / 6)
  const last = buckets.length - 1
  const cols = buckets.map((b, i) => {
    const cx = padL + i * colW + colW / 2
    const x = cx - barW / 2
    const total = metricValue(b, metric)
    let segments = []
    if (stack === 'type' && metric === 'tokens') {
      const fresh = Math.max(0, b.input - b.cached - b.written)
      segments = [
        {cls:'seg-cached', val:b.cached},
        {cls:'seg-written', val:b.written},
        {cls:'seg-fresh', val:fresh},
        {cls:'seg-output', val:b.output}
      ].filter(s => s.val > 0)
    } else {
      segments = AGENTS.map(a => ({cls:`seg-${a}`, val:metricValue(b.agents[a] || {}, metric)})).filter(s => s.val > 0)
    }
    let yCursor = padT + plotH
    const rects = segments.map((seg, si) => {
      const sh = Math.max(1.5, (seg.val / yMax) * plotH)
      yCursor -= sh
      const topSeg = si === segments.length - 1
      const rx = topSeg ? Math.min(4, barW / 3) : 0
      return `<rect class="bar-seg ${seg.cls}" x="${x.toFixed(1)}" y="${Math.max(padT, yCursor).toFixed(1)}" width="${barW.toFixed(1)}" height="${sh.toFixed(1)}" rx="${rx}"/>`
    }).join('')

    // Skip a regular label that would collide with the final one.
    const showLabel = i === last || (i % labelEvery === 0 && last - i >= labelEvery / 2)
    const peakDot = i === peakIdx && rawMax > 0
      ? `<circle class="peak-dot" cx="${cx.toFixed(1)}" cy="${Math.max(8, padT + plotH * (1 - total / yMax) - 7).toFixed(1)}" r="3"/>`
      : ''

    return `<g class="bar-col" data-idx="${i}">
      <rect class="bar-focus" x="${(padL + i * colW + 1).toFixed(1)}" y="${padT}" width="${Math.max(2, colW - 2).toFixed(1)}" height="${plotH}" rx="4"/>
      ${rects}${peakDot}
      ${showLabel ? `<text class="x-label" x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle">${esc(b.label)}</text>` : ''}
      <rect class="bar-hit" data-bucket="${i}" x="${(padL + i * colW).toFixed(1)}" y="${padT}" width="${colW.toFixed(1)}" height="${plotH + 20}"/>
    </g>`
  }).join('')

  const legend = stack === 'type' && metric === 'tokens'
    ? TOKEN_SERIES.map(s => `<span class="leg"><i class="${s.cls}"></i>${s.label}</span>`).join('')
    : AGENTS.filter(a => !data.agent || data.agent === a)
        .map(a => `<span class="leg"><i class="dot-${a}"></i>${esc(names[a])}</span>`).join('')

  return `<section class="stat-card timeline-card" aria-label="Usage over time">
    <div class="card-head">
      <div>
        <h2>Usage over time</h2>
        <div class="legend">${legend}</div>
      </div>
      <div class="chart-controls">
        ${metric === 'tokens' ? `<div class="seg" role="group" aria-label="Stack by">
          <button data-stack="agent" class="${stack === 'agent' ? 'active' : ''}">Harness</button>
          <button data-stack="type" class="${stack === 'type' ? 'active' : ''}">Token type</button>
        </div>` : ''}
        <div class="seg" role="group" aria-label="Chart metric">
          <button data-metric="tokens" class="${metric === 'tokens' ? 'active' : ''}">Tokens</button>
          <button data-metric="cost" class="${metric === 'cost' ? 'active' : ''}">API Value</button>
          <button data-metric="requests" class="${metric === 'requests' ? 'active' : ''}">Turns</button>
        </div>
      </div>
    </div>
    <div class="chart-wrap" id="timeline-wrap">
      ${rawMax > 0 ? `<svg class="timeline-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Stacked usage over time">
        ${gridLines}${cols}${avgLine}
      </svg><div class="chart-tip" id="timeline-tip" hidden></div>`
      : `<div class="stats-empty">No recorded activity in ${esc(PERIOD_LABELS[data.period] || data.period).toLowerCase()}.</div>`}
    </div>
  </section>`
}

function renderShare(data, state, names, logo) {
  const metric = state.metric
  const byModel = !!data.agent
  let slices = []

  if (!byModel) {
    slices = AGENTS.map(a => {
      const info = data.agents?.[a] || {total:0, cost:0, requests:0, sessions:0}
      const modelsFor = (data.models || []).filter(m => m.agent === a)
      const inp = modelsFor.reduce((s, m) => s + m.input, 0)
      const cached = modelsFor.reduce((s, m) => s + m.cached, 0)
      return {
        key: a,
        label: names[a],
        sub: `${intFmt.format(info.sessions)} sessions · ${inp ? formatPct(cached / inp, 0) + ' cached' : 'no cache'}`,
        value: metricValue(info, metric),
        tokens: info.total,
        cost: info.cost,
        requests: info.requests,
        colorClass: `dot-${a}`,
        strokeClass: `seg-${a}`,
        iconHtml: logo(a, false),
        clickable: true
      }
    }).filter(s => s.value > 0).sort((a, b) => b.value - a.value)
  } else {
    const models = [...(data.models || [])].sort((a, b) => metricValue(b, metric) - metricValue(a, metric))
    const top = models.slice(0, 5)
    const rest = models.slice(5)
    slices = top.map((m, i) => ({
      key: m.model,
      model: m.model,
      label: modelName(m.model),
      sub: `${intFmt.format(m.requests)} turns · ${m.input ? formatPct(m.cached / m.input, 0) + ' cached' : '0% cached'}`,
      value: metricValue(m, metric),
      tokens: m.total,
      cost: m.cost,
      requests: m.requests,
      colorClass: MODEL_CLASSES[i % MODEL_CLASSES.length],
      strokeClass: MODEL_CLASSES[i % MODEL_CLASSES.length],
      clickable: false
    })).filter(s => s.value > 0)
    if (rest.length) {
      const restVal = rest.reduce((s, m) => s + metricValue(m, metric), 0)
      if (restVal > 0) {
        slices.push({
          key: '__other__',
          label: `${rest.length} other models`,
          sub: `${intFmt.format(rest.reduce((s, m) => s + m.requests, 0))} turns`,
          value: restVal,
          tokens: rest.reduce((s, m) => s + m.total, 0),
          cost: rest.reduce((s, m) => s + m.cost, 0),
          requests: rest.reduce((s, m) => s + m.requests, 0),
          colorClass: MODEL_CLASSES[5],
          strokeClass: MODEL_CLASSES[5],
          clickable: false
        })
      }
    }
  }

  const total = slices.reduce((s, x) => s + x.value, 0)
  const r = 64, C = 2 * Math.PI * r
  let offset = 0
  const arcs = slices.map((s, i) => {
    const frac = total ? s.value / total : 0
    const gap = slices.length > 1 ? 2.5 : 0
    const len = Math.max(0, frac * C - gap)
    const el = `<circle class="donut-seg ${s.strokeClass || ''}" data-slice="${i}" cx="84" cy="84" r="${r}"
      stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}"
      stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 84 84)"/>`
    offset += frac * C
    return el
  }).join('')

  const list = slices.map((s, i) => {
    const share = total ? s.value / total : 0
    const pct = formatPct(share, 0)
    const swatch = s.iconHtml
      ? `<span class="share-logo">${s.iconHtml}</span>`
      : `<i class="swatch ${s.colorClass || ''}"></i>`
    const tag = s.clickable ? 'button' : 'div'
    const attrs = s.clickable ? `data-filter-agent="${esc(s.key)}" title="Filter dashboard to ${esc(s.label)}"` : ''
    return `<${tag} class="share-row" data-slice="${i}" ${attrs}>
      <div class="share-top">
        ${swatch}
        <span class="share-name">${esc(s.label)}</span>${s.model ? modelBadge(s.model) : ''}
        <span class="share-val">${esc(formatMetric(s.value, metric))}</span>
        <span class="share-pct">${pct}</span>
      </div>
      ${stackedBarSVG([{cls: s.strokeClass || '', pct: share * 100}], 'share-bar', 5)}
      <div class="share-sub">${esc(s.sub)} · ${esc(formatUsd(s.cost))}</div>
    </${tag}>`
  }).join('')

  const centerTitle = total ? formatMetric(total, metric) : '0'
  const centerSub = byModel ? names[data.agent] : 'All harnesses'

  return `<section class="stat-card share-card" aria-label="Harness and model share">
    <div class="card-head">
      <div>
        <h2>${byModel ? 'Model mix' : 'Harness share'}</h2>
        <p class="card-sub">${byModel ? `Breakdown inside ${esc(names[data.agent])}` : 'Click a harness to filter the dashboard'}</p>
      </div>
    </div>
    ${total > 0 ? `<div class="share-body">
      <div class="donut-box" data-default-val="${esc(centerTitle)}" data-default-sub="${esc(centerSub)}">
        <svg viewBox="0 0 168 168" width="168" height="168" role="img" aria-label="Share donut chart">
          <circle class="donut-track" cx="84" cy="84" r="${r}"/>
          ${arcs}
        </svg>
        <div class="donut-center">
          <strong>${esc(centerTitle)}</strong>
          <span>${esc(centerSub)}</span>
        </div>
      </div>
      <div class="share-list">${list}</div>
    </div>` : '<div class="stats-empty">No usage recorded for this selection.</div>'}
  </section>`
}

function renderHeatmap(data) {
  const hm = data.heatmap || {period:'30d', grid:[]}
  const grid = hm.grid || []
  const flat = grid.flat().map(c => c[0]).filter(v => v > 0)
  const max = flat.length ? Math.max(...flat) : 0
  const level = v => {
    if (!v || !max) return 0
    const norm = Math.sqrt(v / max)
    if (norm < 0.25) return 1
    if (norm < 0.5) return 2
    if (norm < 0.78) return 3
    return 4
  }
  const rows = DAYS.map((day, d) => {
    const cells = Array.from({length:24}, (_, h) => {
      const [tok, cost, req] = grid[d]?.[h] || [0, 0, 0]
      return `<span class="hm-cell lvl-${level(tok)}" data-day="${d}" data-hour="${h}" tabindex="0"
        aria-label="${day} ${formatHour(h)}: ${formatTokens(tok)} tokens"></span>`
    }).join('')
    return `<div class="hm-row"><span class="hm-day">${day}</span><div class="hm-cells">${cells}</div></div>`
  }).join('')

  const hours = [0, 3, 6, 9, 12, 15, 18, 21].map(h =>
    `<span>${h === 0 ? '12a' : h === 12 ? '12p' : h < 12 ? h + 'a' : (h - 12) + 'p'}</span>`
  ).join('')

  const rhythm = chronotypeSummary(grid)
  const tintClass = data.agent ? `hm-${data.agent}` : 'hm-all'

  return `<section class="stat-card heatmap-card ${tintClass}" aria-label="Coding rhythm heatmap">
    <div class="card-head">
      <div>
        <h2>Coding rhythm</h2>
        <p class="card-sub">${PERIOD_LABELS[hm.period]} · local time by weekday &amp; hour</p>
      </div>
      <div class="hm-legend" aria-hidden="true"><span>Less</span>${[0, 1, 2, 3, 4].map(l => `<i class="hm-cell lvl-${l}"></i>`).join('')}<span>More</span></div>
    </div>
    <div class="hm-wrap" id="heatmap-wrap">
      <div class="hm-axis"><span class="hm-day"></span><div class="hm-hours">${hours}</div></div>
      ${rows}
      <div class="chart-tip" id="heatmap-tip" hidden></div>
    </div>
    ${rhythm ? `<div class="rhythm-foot">
      <div class="rhythm-meta">
        <span><strong>Peak focus:</strong> ${esc(rhythm.peakDay)} · ${esc(rhythm.peakWindow)}</span>
      </div>
      <div class="rhythm-bar-wrap" title="${rhythm.splits.map(s => `${s.label} (${s.range}): ${formatPct(s.share, 0)}`).join(' · ')}">
        ${stackedBarSVG(rhythm.splits.map(s => ({cls:`rb-${s.cls}`, pct:s.share * 100, title:`${s.label} (${s.range}): ${formatPct(s.share, 0)}`})), 'rhythm-bar', 7)}
      </div>
      <div class="rhythm-splits">
        ${rhythm.splits.map(s => `<span><i class="rb-${s.cls}"></i>${s.label} <b>${formatPct(s.share, 0)}</b></span>`).join('')}
      </div>
    </div>` : '<div class="rhythm-foot"><span class="card-sub">Activity patterns appear as you run sessions.</span></div>'}
  </section>`
}

function renderAnatomy(data) {
  const t = data.totals || {}
  const fresh = Math.max(0, (t.input || 0) - (t.cached || 0) - (t.written || 0))
  const parts = [
    {label:'Cache read', cls:'cached', tokens:t.cached || 0, cost:t.cost_cached || 0},
    {label:'Cache write', cls:'written', tokens:t.written || 0, cost:t.cost_written || 0},
    {label:'Fresh input', cls:'fresh', tokens:fresh, cost:t.cost_input || 0},
    {label:'Output', cls:'output', tokens:t.output || 0, cost:t.cost_output || 0}
  ]
  const tokTotal = t.total || 0
  const costTotal = t.cost || 0
  const savingsPct = t.cost_no_cache > 0 ? Math.max(0, t.saved / t.cost_no_cache) : 0
  const outRatio = fresh > 0 ? (t.output / fresh).toFixed(2) : null

  const bar = (key, denom) => stackedBarSVG(parts.map(p => ({
    cls: `seg-${p.cls}`,
    pct: denom > 0 ? (p[key] / denom) * 100 : 0,
    title: `${p.label}: ${formatPct(denom > 0 ? p[key] / denom : 0)}`
  })), 'anat-bar', 10)

  return `<section class="stat-card anatomy-card" aria-label="Token and cost anatomy">
    <div class="card-head">
      <div>
        <h2>Token &amp; cost anatomy</h2>
        <p class="card-sub">Volume vs. estimated API spend</p>
      </div>
    </div>
    ${tokTotal > 0 ? `
      <div class="anat-bars">
        <div class="anat-bar-row"><div class="anat-lbl"><span>Token volume</span><b>${formatTokens(tokTotal)}</b></div>${bar('tokens', tokTotal)}</div>
        ${costTotal > 0 ? `<div class="anat-bar-row"><div class="anat-lbl"><span>API value</span><b>${formatUsd(costTotal)}</b></div>${bar('cost', costTotal)}</div>` : ''}
      </div>
      <div class="anat-table">
        ${parts.map(p => `<div class="anat-row">
          <span class="anat-name"><i class="seg-${p.cls}"></i>${p.label}</span>
          <span class="anat-num">${formatTokens(p.tokens)} <small>${formatPct(tokTotal ? p.tokens / tokTotal : 0, 0)}</small></span>
          <span class="anat-num">${costTotal > 0 ? `${formatUsd(p.cost)} <small>${formatPct(p.cost / costTotal, 0)}</small>` : '—'}</span>
        </div>`).join('')}
      </div>
      ${t.cost_no_cache > 0 ? `<div class="savings-box">
        <div class="savings-top">
          <span>${icon('zap', 14)} Cache savings</span>
          <strong>${t.saved >= 0 ? formatUsd(t.saved) : formatUsd(0)} <small>(${formatPct(savingsPct, 0)} off list)</small></strong>
        </div>
        <div class="savings-sub">Without cache: ${formatUsd(t.cost_no_cache)} → With cache: ${formatUsd(t.cost)}${outRatio ? ` · ${outRatio}× out/fresh` : ''}</div>
      </div>` : ''}
    ` : '<div class="stats-empty">No token breakdown yet.</div>'}
  </section>`
}

function renderProjects(data, names) {
  const projects = data.projects || []
  const maxTok = projects.length ? Math.max(...projects.map(p => p.total), 1) : 1
  return `<section class="stat-card projects-card" aria-label="Top workspaces">
    <div class="card-head">
      <div>
        <h2>Top workspaces</h2>
        <p class="card-sub">${projects.length ? `${projects.length} active repositories &amp; folders` : 'Workspace attribution from transcripts'}</p>
      </div>
    </div>
    ${projects.length ? `<div class="proj-list">${projects.slice(0, 8).map(p => {
      const width = (p.total / maxTok) * 100
      const cachePct = p.input ? formatPct(p.cached / p.input, 0) : '0%'
      const segs = AGENTS.filter(a => p.agents?.[a]).map(a => ({
        cls: `seg-${a}`,
        pct: width * (p.agents[a] / p.total),
        title: `${names[a]}: ${formatTokens(p.agents[a])}`
      }))
      return `<div class="proj-row" title="${esc(p.path)}">
        <div class="proj-top">
          <span class="proj-name">${icon('folder', 14)}<strong>${esc(p.name)}</strong></span>
          <span class="proj-val">${formatTokens(p.total)}</span>
        </div>
        ${stackedBarSVG(segs, 'proj-track', 6)}
        <div class="proj-meta">
          <span>${intFmt.format(p.sessions)} ${p.sessions === 1 ? 'session' : 'sessions'} · ${intFmt.format(p.requests)} turns</span>
          <span>${formatUsd(p.cost)} · ${cachePct} cached</span>
        </div>
      </div>`
    }).join('')}</div>` : '<div class="stats-empty">No workspace paths recorded in this period.</div>'}
  </section>`
}

function renderRecords(data, names, logo) {
  const r = data.records || {}
  const sub = data.subagents || {}
  const t = data.totals || {}
  const items = []

  if (r.heaviest_session) {
    const s = r.heaviest_session
    items.push({
      icon: 'trophy',
      tone: 'accent',
      label: 'Heaviest session',
      value: formatTokens(s.tokens),
      sub: `${s.project ? esc(s.project) + ' · ' : ''}${esc(names[s.agent])} · ${intFmt.format(s.requests)} turns · ${formatUsd(s.cost)}`
    })
  }
  if (r.busiest_day) {
    const d = r.busiest_day
    items.push({
      icon: 'flame',
      tone: 'amber',
      label: `Busiest day (${data.period === 'all' ? 'all time' : `${data.streak.window_days}d`})`,
      value: formatTokens(d.tokens),
      sub: `${esc(d.label)} · ${intFmt.format(d.sessions)} sessions · ${formatUsd(d.cost)}`
    })
  }
  if (r.max_context) {
    const c = r.max_context
    items.push({
      icon: 'layers',
      tone: 'blue',
      label: 'Largest context turn',
      value: formatTokens(c.tokens),
      sub: `${esc(modelName(c.model))}${modelBadge(c.model)}${r.long_requests ? ` · ${intFmt.format(r.long_requests)} long-ctx turns` : ''}`
    })
  }
  if (r.most_cached) {
    const m = r.most_cached
    items.push({
      icon: 'zap',
      tone: 'green',
      label: 'Cache champion',
      value: formatPct(m.rate),
      sub: `${esc(modelName(m.model))}${modelBadge(m.model)}${m.saved > 0 ? ` · saved ${formatUsd(m.saved)}` : ''}`
    })
  }
  if (t.total > 0) {
    const subPct = sub.total ? formatPct(sub.total / t.total, 0) : '0%'
    items.push({
      icon: 'chart',
      tone: 'muted',
      label: 'Subagent workload',
      value: sub.total ? subPct : 'Direct only',
      sub: sub.total
        ? `${formatTokens(sub.total)} across ${intFmt.format(sub.sessions)} subagent runs · ${formatUsd(sub.cost)}`
        : 'All recorded turns came from primary sessions'
    })
  }

  return `<section class="stat-card records-card" aria-label="Highlights and records">
    <div class="card-head">
      <div>
        <h2>Highlights &amp; records</h2>
        <p class="card-sub">Standout moments from your local logs</p>
      </div>
    </div>
    ${items.length ? `<div class="rec-list">${items.map(it => `<div class="rec-row">
      <span class="rec-ico tone-${it.tone}">${icon(it.icon, 16)}</span>
      <div class="rec-body">
        <div class="rec-top"><span>${it.label}</span><strong>${esc(it.value)}</strong></div>
        <div class="rec-sub">${it.sub}</div>
      </div>
    </div>`).join('')}</div>` : '<div class="stats-empty">Records unlock once activity is recorded.</div>'}
  </section>`
}

function renderModelTable(data, state, names, logo) {
  const models = [...(data.models || [])]
  const t = data.totals || {}
  const maxTok = models.length ? Math.max(...models.map(m => m.total), 1) : 1
  const {sortKey, sortDir} = state

  const metricFor = (m, key) => {
    switch (key) {
      case 'model': return modelName(m.model).toLowerCase()
      case 'requests': return m.requests
      case 'total': return m.total
      case 'fresh': return Math.max(0, m.input - m.cached - m.written)
      case 'cached': return m.cached
      case 'output': return m.output
      case 'cacheRate': return m.input ? m.cached / m.input : -1
      case 'avgCtx': return m.requests ? m.input / m.requests : 0
      case 'cost': return m.priced ? m.cost : -1
      case 'saved': return m.priced ? m.saved : -1
      case 'blended': return m.priced && m.total ? (m.cost / m.total) * 1e6 : -1
      default: return m.total
    }
  }
  models.sort((a, b) => {
    const va = metricFor(a, sortKey), vb = metricFor(b, sortKey)
    const cmp = typeof va === 'string' ? va.localeCompare(vb) : va - vb
    return sortDir === 'asc' ? cmp : -cmp
  })

  const cols = [
    ['model', 'Harness & model', 'left'],
    ['requests', 'Turns', 'right'],
    ['total', 'Total tokens', 'right'],
    ['fresh', 'Fresh in', 'right'],
    ['cached', 'Cached', 'right'],
    ['output', 'Output', 'right'],
    ['cacheRate', 'Cache %', 'right'],
    ['avgCtx', 'Avg ctx', 'right'],
    ['cost', 'Est. value', 'right'],
    ['saved', 'Saved', 'right'],
    ['blended', '$/1M', 'right']
  ]

  const header = cols.map(([key, label, align]) => {
    const active = sortKey === key
    const arrow = active ? (sortDir === 'asc' ? ' ↑' : ' ↓') : ''
    return `<th scope="col" class="${align} ${active ? 'sorted' : ''}"><button data-sort="${key}">${label}${arrow}</button></th>`
  }).join('')

  const rows = models.map(m => {
    const fresh = Math.max(0, m.input - m.cached - m.written)
    const rate = m.input ? m.cached / m.input : 0
    const avgCtx = m.requests ? Math.round(m.input / m.requests) : 0
    const blended = m.priced && m.total ? (m.cost / m.total) * 1e6 : null
    const rateClass = rate >= 0.8 ? 'good' : rate >= 0.5 ? 'mid' : 'low'
    const shareW = (m.total / maxTok) * 100
    return `<tr>
      <th scope="row" class="left">
        <div class="tbl-model">
          ${logo(m.agent, false)}
          <div><strong>${esc(modelName(m.model))}${modelBadge(m.model)}</strong><span class="tbl-sub">${esc(names[m.agent])} · ${intFmt.format(m.sessions)} ${m.sessions === 1 ? 'session' : 'sessions'}</span></div>
        </div>
      </th>
      <td>${intFmt.format(m.requests)}</td>
      <td title="${intFmt.format(m.total)} tokens">
        <div class="tbl-bar-cell">
          <strong>${formatTokens(m.total)}</strong>
          ${stackedBarSVG([{cls:`seg-${m.agent}`, pct:shareW}], 'tbl-bar', 4)}
        </div>
      </td>
      <td title="${intFmt.format(fresh)} tokens">${formatTokens(fresh)}</td>
      <td title="${intFmt.format(m.cached)} tokens">${formatTokens(m.cached)}</td>
      <td title="${intFmt.format(m.output)} tokens">${formatTokens(m.output)}</td>
      <td><span class="rate-pill ${rateClass}">${formatPct(rate, 0)}</span></td>
      <td title="${intFmt.format(avgCtx)} avg input tokens/turn">${formatTokens(avgCtx)}</td>
      <td>${m.priced ? `<strong>${formatUsd(m.cost)}</strong>` : '<span class="muted">—</span>'}</td>
      <td class="${m.priced && m.saved > 0 ? 'saved-col' : 'muted'}">${m.priced && m.saved > 0 ? formatUsd(m.saved) : '—'}</td>
      <td>${blended != null ? formatUsd(blended) : '<span class="muted">—</span>'}</td>
    </tr>`
  }).join('')

  const allFresh = Math.max(0, (t.input || 0) - (t.cached || 0) - (t.written || 0))
  const allRate = t.input ? t.cached / t.input : 0
  const allAvgCtx = t.requests ? Math.round(t.input / t.requests) : 0
  const allBlended = t.total && t.cost ? (t.cost / t.total) * 1e6 : 0
  const unpriced = (data.unpriced || []).map(modelName)

  return `<section class="stat-card table-card" aria-label="Model breakdown">
    <div class="card-head">
      <div>
        <h2>Model telemetry</h2>
        <p class="card-sub">Click any column to sort · ${models.length} ${models.length === 1 ? 'model' : 'models'} recorded</p>
      </div>
    </div>
    ${models.length ? `<div class="stats-table-wrap"><table class="stats-table">
      <thead><tr>${header}</tr></thead>
      <tbody>${rows}</tbody>
      <tfoot><tr>
        <th scope="row" class="left">All models</th>
        <td>${intFmt.format(t.requests || 0)}</td>
        <td><strong>${formatTokens(t.total)}</strong></td>
        <td>${formatTokens(allFresh)}</td>
        <td>${formatTokens(t.cached)}</td>
        <td>${formatTokens(t.output)}</td>
        <td><span class="rate-pill ${allRate >= 0.8 ? 'good' : allRate >= 0.5 ? 'mid' : 'low'}">${formatPct(allRate, 0)}</span></td>
        <td>${formatTokens(allAvgCtx)}</td>
        <td><strong>${formatUsd(t.cost)}</strong></td>
        <td class="saved-col">${t.saved > 0 ? formatUsd(t.saved) : '—'}</td>
        <td>${allBlended ? formatUsd(allBlended) : '—'}</td>
      </tr></tfoot>
    </table></div>` : '<div class="stats-empty">No models recorded in this window.</div>'}
    <p class="stats-footnote">Estimated API values use standard list prices from local <code>prices.json</code> (including cache tiers and long-prompt surcharges), not subscription billing. Includes closed sessions and subagents from local transcripts.${
      unpriced.length ? ' Unpriced models excluded from dollar totals: ' + esc(unpriced.join(', ')) + '.' : ''
    }</p>
  </section>`
}

function renderQuotas(limits, activeAgent, names, logo) {
  if (!limits?.agents) return ''
  const when = ts => typeof ts === 'number'
    ? new Date(ts).toLocaleString([], {month:'short', day:'numeric', hour:'numeric', minute:'2-digit'})
    : ts
  const entries = AGENTS
    .filter(a => (!activeAgent || activeAgent === a) && limits.agents[a]?.length)
    .map(a => ({agent: a, items: limits.agents[a]}))
  if (!entries.length) return ''
  return `<section class="stat-card quotas-strip" aria-label="Live plan quotas">
    <div class="quotas-head">
      <span class="quotas-title">Live plan runway</span>
      <span class="card-sub">as of ${esc(new Date(limits.asOf).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'}))}</span>
    </div>
    <div class="quotas-grid">
      ${entries.map(({agent, items}) => `<div class="quota-agent">
        <div class="quota-who">${logo(agent, false)}<strong>${esc(names[agent])}</strong></div>
        <div class="quota-bars">${items.map(l => {
          const pct = Math.max(0, Math.min(100, Math.floor(l.left)))
          const lvl = pct < 10 ? 'out' : pct < 25 ? 'low' : 'ok'
          return `<div class="quota-item ${lvl}">
            <div class="quota-meta"><span>${esc(l.label)}</span><b>${pct}% left</b></div>
            ${stackedBarSVG([{cls:'quota-bar', pct}], 'quota-track', 5)}
            ${l.resets ? `<small>resets ${esc(when(l.resets))}</small>` : ''}
          </div>`
        }).join('')}</div>
      </div>`).join('')}
    </div>
  </section>`
}

export function renderStats(container, data, state, {names, logo, limits, onChange, onCopy}) {
  const periods = data.periods || Object.keys(PERIOD_LABELS)
  const totalAllAgents = AGENTS.reduce((s, a) => s + (data.agents?.[a]?.total || 0), 0)
  const updated = data.generated_at
    ? new Date(data.generated_at).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'})
    : ''

  const agentPills = [
    `<button class="agent-pill ${!data.agent ? 'active' : ''}" data-filter-agent="">
      <span>All</span><small>${formatTokens(totalAllAgents)}</small>
    </button>`,
    ...AGENTS.map(a => {
      const val = data.agents?.[a]?.total || 0
      return `<button class="agent-pill pill-${a} ${data.agent === a ? 'active' : ''} ${!val ? 'zero' : ''}" data-filter-agent="${a}">
        ${logo(a, false)}<span>${esc(names[a])}</span><small>${formatTokens(val)}</small>
      </button>`
    })
  ].join('')

  const periodPills = periods.map(p =>
    `<button data-period="${p}" class="${data.period === p ? 'active' : ''}" title="${PERIOD_LABELS[p]}">${p === 'all' ? 'All' : p}</button>`
  ).join('')

  container.innerHTML = `<div class="stats-shell">
    <header class="stats-top">
      <div class="stats-title">
        <h1>Usage &amp; Analytics</h1>
        <p>${esc(PERIOD_LABELS[data.period] || data.period)} · ${data.agent ? esc(names[data.agent]) : 'All harnesses'}${updated ? ` · synced ${esc(updated)}` : ''}</p>
      </div>
      <div class="stats-bar">
        <div class="agent-pills" role="group" aria-label="Filter by harness">${agentPills}</div>
        <div class="seg period-seg" role="group" aria-label="Time period">${periodPills}</div>
        <button class="copy-stats" id="copy-stats" title="Copy Markdown summary">${icon('copy', 15)}<span>Copy summary</span></button>
      </div>
    </header>
    ${renderKPIs(data, state)}
    ${renderQuotas(limits, data.agent, names, logo)}
    ${renderTimeline(data, state, names)}
    <div class="stats-bento two">
      ${renderShare(data, state, names, logo)}
      ${renderHeatmap(data)}
    </div>
    <div class="stats-bento three">
      ${renderAnatomy(data)}
      ${renderProjects(data, names)}
      ${renderRecords(data, names, logo)}
    </div>
    ${renderModelTable(data, state, names, logo)}
  </div>`

  wireInteractions(container, data, state, {names, onChange, onCopy})
}

function positionTip(wrap, tip, clientX, clientY) {
  const rect = wrap.getBoundingClientRect()
  const tipRect = tip.getBoundingClientRect()
  let left = clientX - rect.left + 14
  if (left + tipRect.width > rect.width - 8) left = clientX - rect.left - tipRect.width - 14
  left = Math.max(8, left)
  let top = clientY - rect.top - tipRect.height / 2
  top = Math.max(6, Math.min(rect.height - tipRect.height - 6, top))
  tip.style.left = `${left}px`
  tip.style.top = `${top}px`
}

function wireInteractions(container, data, state, {names, onChange, onCopy}) {
  // Click controls
  container.onclick = e => {
    const btn = e.target.closest('button')
    if (!btn) return
    if (btn.id === 'copy-stats') {
      onCopy(buildMarkdownSummary(data, names))
      return
    }
    if (btn.dataset.period && btn.dataset.period !== state.period) {
      onChange({period: btn.dataset.period})
      return
    }
    if (btn.dataset.filterAgent !== undefined) {
      const next = btn.dataset.filterAgent === state.agent ? '' : btn.dataset.filterAgent
      onChange({agent: next})
      return
    }
    if (btn.dataset.metric && btn.dataset.metric !== state.metric) {
      onChange({metric: btn.dataset.metric})
      return
    }
    if (btn.dataset.stack && btn.dataset.stack !== state.stack) {
      onChange({stack: btn.dataset.stack})
      return
    }
    if (btn.dataset.sort) {
      const key = btn.dataset.sort
      const dir = state.sortKey === key && state.sortDir === 'desc' ? 'asc' : 'desc'
      onChange({sortKey: key, sortDir: dir})
    }
  }

  // Timeline hover tooltip
  const tlWrap = container.querySelector('#timeline-wrap')
  const tlTip = container.querySelector('#timeline-tip')
  if (tlWrap && tlTip) {
    const buckets = data.buckets || []
    let activeCol = null
    tlWrap.onmousemove = e => {
      const hit = e.target.closest('[data-bucket]')
      if (!hit) {
        if (activeCol) { activeCol.classList.remove('hovered'); activeCol = null }
        tlWrap.classList.remove('has-hover')
        tlTip.hidden = true
        return
      }
      const idx = Number(hit.dataset.bucket)
      const b = buckets[idx]
      if (!b) return
      const col = hit.closest('.bar-col')
      if (col !== activeCol) {
        activeCol?.classList.remove('hovered')
        col?.classList.add('hovered')
        activeCol = col
      }
      tlWrap.classList.add('has-hover')
      const cachePct = b.input ? formatPct(b.cached / b.input, 0) : '0%'
      const breakdown = state.metric === 'tokens' && state.stack === 'type'
        ? [
            ['Cache read', 'seg-cached', b.cached],
            ['Cache write', 'seg-written', b.written],
            ['Fresh input', 'seg-fresh', Math.max(0, b.input - b.cached - b.written)],
            ['Output', 'seg-output', b.output]
          ].filter(([,, v]) => v > 0)
           .map(([l, cls, v]) => `<div class="tip-row"><span><i class="${cls}"></i>${l}</span><b>${formatTokens(v)}</b></div>`).join('')
        : AGENTS.map(a => [a, b.agents?.[a]]).filter(([, v]) => v?.total)
            .sort((a, b2) => metricValue(b2[1], state.metric) - metricValue(a[1], state.metric))
            .map(([a, v]) => `<div class="tip-row"><span><i class="dot-${a}"></i>${esc(names[a])}</span><b>${formatTokens(v.total)} · ${formatUsd(v.cost)}</b></div>`).join('')

      tlTip.innerHTML = `<div class="tip-title">${esc(b.full)}</div>
        <div class="tip-main"><strong>${formatTokens(b.total)} tokens</strong><span>${formatUsd(b.cost)}</span></div>
        <div class="tip-meta">${intFmt.format(b.requests)} turns · ${intFmt.format(b.sessions)} ${b.sessions === 1 ? 'session' : 'sessions'} · ${cachePct} cached</div>
        ${breakdown ? `<div class="tip-rows">${breakdown}</div>` : ''}`
      tlTip.hidden = false
      positionTip(tlWrap, tlTip, e.clientX, e.clientY)
    }
    tlWrap.onmouseleave = () => {
      activeCol?.classList.remove('hovered')
      activeCol = null
      tlWrap.classList.remove('has-hover')
      tlTip.hidden = true
    }
  }

  // Donut <-> list hover synchronization
  const shareBody = container.querySelector('.share-body')
  if (shareBody) {
    const donutBox = shareBody.querySelector('.donut-box')
    const centerVal = donutBox?.querySelector('.donut-center strong')
    const centerSub = donutBox?.querySelector('.donut-center span')
    const setHighlight = idx => {
      shareBody.classList.toggle('has-hover', idx != null)
      shareBody.querySelectorAll('[data-slice]').forEach(el => {
        el.classList.toggle('hovered', idx != null && Number(el.dataset.slice) === idx)
      })
      if (!centerVal || !centerSub || !donutBox) return
      if (idx == null) {
        centerVal.textContent = donutBox.dataset.defaultVal
        centerSub.textContent = donutBox.dataset.defaultSub
      } else {
        const row = shareBody.querySelector(`.share-row[data-slice="${idx}"]`)
        if (row) {
          centerVal.textContent = row.querySelector('.share-pct')?.textContent || ''
          centerSub.textContent = row.querySelector('.share-name')?.textContent || ''
        }
      }
    }
    shareBody.onmouseover = e => {
      const target = e.target.closest('[data-slice]')
      setHighlight(target ? Number(target.dataset.slice) : null)
    }
    shareBody.onmouseleave = () => setHighlight(null)
  }

  // Heatmap hover tooltip
  const hmWrap = container.querySelector('#heatmap-wrap')
  const hmTip = container.querySelector('#heatmap-tip')
  if (hmWrap && hmTip) {
    const grid = data.heatmap?.grid || []
    const showCell = (cell, x, y) => {
      const d = Number(cell.dataset.day), h = Number(cell.dataset.hour)
      const [tok, cost, req] = grid[d]?.[h] || [0, 0, 0]
      hmTip.innerHTML = `<div class="tip-title">${DAYS[d]} · ${formatHour(h)} – ${formatHour(h + 1)}</div>
        <div class="tip-main"><strong>${formatTokens(tok)} tokens</strong><span>${formatUsd(cost)}</span></div>
        <div class="tip-meta">${intFmt.format(req)} ${req === 1 ? 'turn' : 'turns'}</div>`
      hmTip.hidden = false
      positionTip(hmWrap, hmTip, x, y)
    }
    hmWrap.onmousemove = e => {
      const cell = e.target.closest('.hm-cell[data-day]')
      if (!cell) { hmTip.hidden = true; return }
      showCell(cell, e.clientX, e.clientY)
    }
    hmWrap.onmouseleave = () => { hmTip.hidden = true }
    hmWrap.onfocusin = e => {
      const cell = e.target.closest('.hm-cell[data-day]')
      if (!cell) return
      const r = cell.getBoundingClientRect()
      showCell(cell, r.left + r.width / 2, r.top + r.height / 2)
    }
    hmWrap.onfocusout = () => { hmTip.hidden = true }
  }
}

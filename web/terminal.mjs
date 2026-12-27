const HEX = /^#[0-9a-f]{6}$/i

export const SOLARIZED_DARK = Object.freeze({
  bg: '#002b36',
  surface: '#073642',
  fg: '#839496',
  bright: '#93a1a1',
  muted: '#586e75',
  border: '#12414d',
  selection: '#0e4756',
  selectedText: '#93a1a1',
  cursor: '#93a1a1',
  accent: '#2aa198',
  blue: '#268bd2',
  green: '#859900',
  yellow: '#b58900',
  red: '#dc322f',
})

const validHex = value => typeof value === 'string' && HEX.test(value) ? value.toLowerCase() : ''

function parseHex(hex) {
  return [
    parseInt(hex.slice(1, 3), 16),
    parseInt(hex.slice(3, 5), 16),
    parseInt(hex.slice(5, 7), 16),
  ]
}

export function mixHex(a, b, weightA) {
  const [ar, ag, ab] = parseHex(a)
  const [br, bg, bb] = parseHex(b)
  const w = Math.max(0, Math.min(1, weightA))
  const mix = (x, y) => Math.round(x * w + y * (1 - w)).toString(16).padStart(2, '0')
  return '#' + mix(ar, br) + mix(ag, bg) + mix(ab, bb)
}

function colorDistance(a, b) {
  const [ar, ag, ab] = parseHex(a)
  const [br, bg, bb] = parseHex(b)
  return Math.abs(ar - br) + Math.abs(ag - bg) + Math.abs(ab - bb)
}

function luminance(hex) {
  const [r, g, b] = parseHex(hex).map(v => {
    const n = v / 255
    return n <= 0.03928 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

export function terminalThemeVars(theme) {
  const src = theme && typeof theme === 'object' ? theme : null
  const bg = validHex(src?.bg) || SOLARIZED_DARK.bg
  const fg = validHex(src?.fg) || SOLARIZED_DARK.fg
  const hasCustom = Boolean(validHex(src?.bg) || validHex(src?.fg))
  const dark = luminance(bg) <= 0.5
  const accentRaw = validHex(src?.accent)
  const blueRaw = validHex(src?.blue)
  const accent = (accentRaw && colorDistance(accentRaw, bg) > 45)
    ? accentRaw
    : (blueRaw && colorDistance(blueRaw, bg) > 45)
      ? blueRaw
      : SOLARIZED_DARK.accent
  const green = validHex(src?.green) || SOLARIZED_DARK.green
  const yellow = validHex(src?.yellow) || SOLARIZED_DARK.yellow
  const red = validHex(src?.red) || SOLARIZED_DARK.red
  const boldRaw = validHex(src?.bold)
  const bright = (boldRaw && colorDistance(boldRaw, bg) > 40)
    ? boldRaw
    : (hasCustom ? mixHex(fg, dark ? '#ffffff' : '#000000', 0.8) : SOLARIZED_DARK.bright)
  const surface = hasCustom ? mixHex(bg, fg, 0.91) : SOLARIZED_DARK.surface
  const border = hasCustom ? mixHex(bg, fg, 0.82) : SOLARIZED_DARK.border
  const muted = hasCustom ? mixHex(fg, bg, 0.68) : SOLARIZED_DARK.muted
  const selRaw = validHex(src?.selection)
  const selection = (selRaw && colorDistance(selRaw, bg) > 20)
    ? selRaw
    : (hasCustom ? mixHex(bg, accent, 0.76) : SOLARIZED_DARK.selection)
  const selTextRaw = validHex(src?.selectedText)
  const selectedText = (selTextRaw && colorDistance(selTextRaw, selection) > 30)
    ? selTextRaw
    : bright
  const cursorRaw = validHex(src?.cursor)
  const cursor = (cursorRaw && colorDistance(cursorRaw, bg) > 30) ? cursorRaw : bright

  return {
    scheme: dark ? 'dark' : 'light',
    vars: {
      '--term-bg': bg,
      '--term-surface': surface,
      '--term-fg': fg,
      '--term-bright': bright,
      '--term-muted': muted,
      '--term-border': border,
      '--term-selection-bg': selection,
      '--term-selection-fg': selectedText,
      '--term-cursor': cursor,
      '--term-accent': accent,
      '--term-green': green,
      '--term-yellow': yellow,
      '--term-red': red,
    },
  }
}

export function applyTerminalTheme(target, theme) {
  if (!target) return false
  const key = theme ? JSON.stringify(theme) : ''
  if (target._termThemeKey === key) return false
  target._termThemeKey = key
  const {scheme, vars} = terminalThemeVars(theme)
  target.dataset.termScheme = scheme
  for (const [prop, value] of Object.entries(vars)) target.style.setProperty(prop, value)
  return true
}

export function parseLines(screen) {
  if (!screen) return []
  const lines = String(screen).replace(/\r\n?/g, '\n').split('\n')
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop()
  return lines
}

export function detectScrollShift(prev, next, maxShift = 16) {
  if (prev.length < 6 || next.length < 6) return 0
  const limit = Math.min(maxShift, prev.length - 4)
  if (limit < 1) return 0

  const matchRatio = (shift, overlap) => {
    const step = Math.max(1, Math.floor(overlap / 128))
    let checked = 0, matches = 0
    for (let i = 0; i < overlap; i += step) {
      checked++
      if (prev[shift + i] === next[i]) matches++
    }
    return checked ? matches / checked : 0
  }

  const baseRatio = matchRatio(0, Math.min(prev.length, next.length))
  // If most lines already align in place, don't shift.
  if (baseRatio >= 0.6) return 0

  let bestShift = 0
  let bestRatio = baseRatio
  for (let shift = 1; shift <= limit; shift++) {
    const overlap = Math.min(prev.length - shift, next.length)
    if (overlap < 4) break
    if (prev[shift] !== next[0]) continue
    const ratio = matchRatio(shift, overlap)
    if (ratio > bestRatio && ratio >= 0.65) {
      bestRatio = ratio
      bestShift = shift
    }
  }
  return bestShift
}

function setLineNode(node, text, doc) {
  if (!node._hasOverlay && node._text === text) return false
  node._hasOverlay = false
  node._overlayKey = ''
  node._text = text
  if (text === '') {
    node.textContent = ''
    node.append(doc.createElement('br'))
  } else {
    node.textContent = text
  }
  return true
}

function setOverlayNode(node, overlay, doc) {
  const key = `${overlay.before}\0${overlay.pending}\0${overlay.cursorChar}\0${overlay.after}\0${overlay.committed ? 1 : 0}`
  if (node._hasOverlay && node._overlayKey === key) return false
  node._hasOverlay = true
  node._overlayKey = key
  node._text = null
  node.textContent = ''
  if (overlay.before) node.append(doc.createTextNode(overlay.before))
  if (overlay.pending) {
    const span = doc.createElement('span')
    span.className = overlay.committed ? 'term-pending committed' : 'term-pending'
    span.textContent = overlay.pending
    node.append(span)
  }
  const caret = doc.createElement('span')
  caret.className = overlay.committed
    ? 'term-caret committed'
    : (overlay.cursorChar ? 'term-caret block' : 'term-caret')
  caret.textContent = overlay.cursorChar || ''
  node.append(caret)
  if (overlay.after) node.append(doc.createTextNode(overlay.after))
  return true
}

function makeLineNode(text, doc) {
  const el = doc.createElement('div')
  el.className = 'term-line'
  setLineNode(el, text, doc)
  return el
}

const BOXED_PROMPT = /^(\s*│\s*[❯›>]\s?)(.*?)(\s*│\s*)$/
const AGENT_PROMPT = /^(\s*[❯›>]\s)(.*)$/
const BARE_PROMPT = /^(\s*[❯›>])$/
const SHELL_PROMPT = /^(\s*(?:[^\s│╭╰─━]{1,48})?[$%#]\s)(.*)$/
const MENU_ITEM = /^\s*(?:│\s*)?[❯›>]\s*\d+\.\s/
const RIGHT_BOX = /(\s*│\s*)$/
const BOUNDARY_KEYS = new Set(['enter', 'escape'])

export function foldKeyOp(queue, action, text = '') {
  const last = queue[queue.length - 1]
  if (action === 'type' && last?.action === 'type') {
    last.text += text
    return queue
  }
  if (action === 'backspace' && last?.action === 'type' && last.text.length) {
    const chars = [...last.text]
    chars.pop()
    if (chars.length) last.text = chars.join('')
    else queue.pop()
    return queue
  }
  queue.push({action, text})
  return queue
}

export function takeKeyBatch(queue, promptActive = false) {
  if (!queue.length) return null
  if (promptActive || queue.length === 1) {
    const single = queue.shift()
    return {payload: single, ops: [single]}
  }
  const ops = []
  while (queue.length && ops.length < 32) {
    const item = queue.shift()
    ops.push(item)
    if (BOUNDARY_KEYS.has(item.action) || item.action.startsWith('ctrl-')) break
  }
  if (ops.length === 1) return {payload: ops[0], ops}
  return {
    payload: {
      action: 'keys',
      steps: ops.map(({action, text}) => text ? {action, text} : {action}),
    },
    ops,
  }
}

function promptPrefixLength(line) {
  if (MENU_ITEM.test(line)) return 0
  let m = BOXED_PROMPT.exec(line)
  if (m) return m[1].length
  m = AGENT_PROMPT.exec(line)
  if (m) return m[1].length
  m = BARE_PROMPT.exec(line)
  if (m) return m[1].length + 1
  m = SHELL_PROMPT.exec(line)
  if (m) return m[1].length
  return 0
}

function trimPromptPadding(prefix, body) {
  if (!body.trim()) return prefix
  if (/ {2,}$/.test(body)) return prefix + body.replace(/ +$/, '')
  return prefix + body
}

export function detectPromptAnchor(lines) {
  const start = Math.max(0, lines.length - 14)
  for (let row = lines.length - 1; row >= start; row--) {
    const line = lines[row]
    if (!line || MENU_ITEM.test(line)) continue
    let m = BOXED_PROMPT.exec(line)
    if (m) {
      const inner = (m[1] + m[2]).replace(/ +$/, s => (m[1].length + m[2].length - s.length < m[1].length ? ' '.repeat(m[1].length - (m[1].length + m[2].length - s.length)) : ''))
      const rightBorder = m[3]
      const boxBorder = rightBorder.trimStart()
      const innerWidth = line.length - boxBorder.length
      return {row, col: inner.length, minCol: m[1].length, rightBorder: boxBorder, innerWidth, padSpace: false, trimmed: false, lineSnapshot: line}
    }
    m = AGENT_PROMPT.exec(line)
    if (m) {
      const trimmedLine = trimPromptPadding(m[1], m[2])
      return {row, col: trimmedLine.length, minCol: m[1].length, rightBorder: '', innerWidth: 0, padSpace: false, trimmed: trimmedLine.length < line.length, lineSnapshot: line}
    }
    m = BARE_PROMPT.exec(line)
    if (m) {
      return {row, col: line.length + 1, minCol: line.length + 1, rightBorder: '', innerWidth: 0, padSpace: true, trimmed: false, lineSnapshot: line}
    }
    m = SHELL_PROMPT.exec(line)
    if (m) {
      const trimmedLine = trimPromptPadding(m[1], m[2])
      return {row, col: trimmedLine.length, minCol: m[1].length, rightBorder: '', innerWidth: 0, padSpace: false, trimmed: trimmedLine.length < line.length, lineSnapshot: line}
    }
  }
  return null
}

function splitBoxRight(line) {
  const m = RIGHT_BOX.exec(line)
  if (!m || !/^\s*│/.test(line)) return {inner: line, rightBorder: '', innerWidth: 0}
  const boxBorder = m[1].trimStart()
  const rawInner = line.slice(0, line.length - boxBorder.length)
  return {inner: rawInner.replace(/ +$/, ''), rightBorder: boxBorder, innerWidth: rawInner.length}
}

export function locateCursorFromDiff(beforeScreen, afterScreen, ops) {
  if (!ops?.length) return null
  if (ops.some(op => op.action === 'enter' || op.action === 'escape' || op.action.startsWith('ctrl-') || op.action === 'up' || op.action === 'down' || op.action === 'tab')) {
    return null
  }
  const before = parseLines(beforeScreen)
  const after = parseLines(afterScreen)
  const lastTyped = [...ops].reverse().find(op => op.action === 'type' && op.text)?.text || ''
  const start = Math.max(0, after.length - 18)
  let fallback = null

  for (let row = after.length - 1; row >= start; row--) {
    const newLine = after[row]
    const oldLine = before[row] ?? ''
    if (newLine === oldLine) continue
    const oldBox = splitBoxRight(oldLine)
    const newBox = splitBoxRight(newLine)
    const a = oldBox.inner
    const b = newBox.inner
    let p = 0
    while (p < a.length && p < b.length && a[p] === b[p]) p++
    let s = 0
    while (s < a.length - p && s < b.length - p && a[a.length - 1 - s] === b[b.length - 1 - s]) s++
    const col = b.length - s
    const minCol = promptPrefixLength(newLine)
    const candidate = {
      row,
      col: Math.max(minCol, col),
      minCol,
      rightBorder: newBox.rightBorder,
      innerWidth: newBox.innerWidth,
      padSpace: false,
      lineSnapshot: newLine,
    }
    if (lastTyped && col >= lastTyped.length && b.slice(col - lastTyped.length, col) === lastTyped) {
      return candidate
    }
    if (!fallback && (minCol > 0 || !lastTyped)) fallback = candidate
  }
  return fallback
}

function prevCodepointIndex(str, index) {
  if (index <= 0) return 0
  const chars = [...str.slice(0, index)]
  chars.pop()
  return chars.join('').length
}

function nextCodepointIndex(str, index) {
  if (index >= str.length) return str.length
  const rest = [...str.slice(index)]
  return index + (rest[0]?.length || 0)
}

function wordLeftIndex(str, index, minCol) {
  let i = index
  while (i > minCol && /\s/.test(str[i - 1])) i--
  while (i > minCol && !/\s/.test(str[i - 1])) i--
  return i
}

function wordRightIndex(str, index) {
  let i = index
  while (i < str.length && !/\s/.test(str[i])) i++
  while (i < str.length && /\s/.test(str[i])) i++
  return i
}

function rebuildBoxedLine(inner, rightBorder, innerWidth) {
  if (!rightBorder) return {line: inner, suffix: ''}
  const pad = Math.max(1, innerWidth - inner.length)
  const suffix = ' '.repeat(pad) + rightBorder
  return {line: inner + suffix, suffix}
}

export function predictTerminal(screen, pendingOps, cursorHint = null) {
  const baseLines = parseLines(screen)
  if (!pendingOps?.length) return {lines: baseLines, overlay: null, fallbackText: ''}

  let anchor = null
  if (cursorHint && baseLines[cursorHint.row] === cursorHint.lineSnapshot) {
    anchor = cursorHint
  } else {
    anchor = detectPromptAnchor(baseLines)
  }

  if (!anchor) {
    let buf = '', col = 0
    for (const op of pendingOps) {
      if (op.action === 'type' || op.action === 'paste') {
        const piece = op.text.replace(/\n/g, ' ↵ ')
        buf = buf.slice(0, col) + piece + buf.slice(col)
        col += piece.length
      } else if (op.action === 'backspace' && col > 0) {
        const prev = prevCodepointIndex(buf, col)
        buf = buf.slice(0, prev) + buf.slice(col)
        col = prev
      } else if (op.action === 'delete' && col < buf.length) {
        const next = nextCodepointIndex(buf, col)
        buf = buf.slice(0, col) + buf.slice(next)
      } else if (op.action === 'left') col = prevCodepointIndex(buf, col)
      else if (op.action === 'right') col = nextCodepointIndex(buf, col)
      else if (op.action === 'home') col = 0
      else if (op.action === 'end') col = buf.length
      else if (op.action === 'wordleft') col = wordLeftIndex(buf, col, 0)
      else if (op.action === 'wordright') col = wordRightIndex(buf, col)
    }
    return {lines: baseLines, overlay: null, fallbackText: buf}
  }

  const lines = baseLines.slice()
  let row = anchor.row
  let {rightBorder, innerWidth, minCol} = anchor
  let inner = rightBorder ? splitBoxRight(lines[row]).inner : lines[row]
  let col = anchor.col
  if (!rightBorder && anchor.trimmed && inner.length > col) inner = inner.slice(0, col)
  let padNeeded = anchor.padSpace
  let pendingStart = col
  let committed = false
  let touched = false

  const ensurePad = () => {
    if (padNeeded) {
      inner += ' '
      padNeeded = false
    }
  }

  for (const op of pendingOps) {
    if (op.action === 'type' && op.text) {
      ensurePad()
      inner = inner.slice(0, col) + op.text + inner.slice(col)
      pendingStart = Math.min(pendingStart, col)
      col += op.text.length
      touched = true
    } else if (op.action === 'paste' && op.text) {
      ensurePad()
      const parts = op.text.replace(/\r\n?/g, '\n').split('\n')
      if (parts.length === 1) {
        inner = inner.slice(0, col) + parts[0] + inner.slice(col)
        pendingStart = Math.min(pendingStart, col)
        col += parts[0].length
      } else {
        const head = inner.slice(0, col) + parts[0]
        const tail = inner.slice(col)
        lines[row] = rebuildBoxedLine(head, rightBorder, innerWidth).line
        const indent = ' '.repeat(Math.min(minCol, 4))
        const inserted = parts.slice(1).map((part, idx) =>
          indent + part + (idx === parts.length - 2 ? tail : ''))
        lines.splice(row + 1, 0, ...inserted)
        row += parts.length - 1
        rightBorder = ''
        innerWidth = 0
        minCol = indent.length
        inner = lines[row]
        col = indent.length + parts[parts.length - 1].length
        pendingStart = indent.length
      }
      touched = true
    } else if (op.action === 'backspace') {
      ensurePad()
      if (col > minCol) {
        const prev = prevCodepointIndex(inner, col)
        inner = inner.slice(0, prev) + inner.slice(col)
        col = prev
        pendingStart = Math.min(pendingStart, col)
        touched = true
      }
    } else if (op.action === 'delete') {
      ensurePad()
      if (col < inner.length) {
        const next = nextCodepointIndex(inner, col)
        inner = inner.slice(0, col) + inner.slice(next)
        touched = true
      }
    } else if (op.action === 'left') {
      ensurePad()
      col = Math.max(minCol, prevCodepointIndex(inner, col))
      touched = true
    } else if (op.action === 'right') {
      ensurePad()
      col = nextCodepointIndex(inner, col)
      touched = true
    } else if (op.action === 'home') {
      ensurePad()
      col = minCol
      touched = true
    } else if (op.action === 'end') {
      ensurePad()
      col = inner.length
      touched = true
    } else if (op.action === 'wordleft') {
      ensurePad()
      col = wordLeftIndex(inner, col, minCol)
      touched = true
    } else if (op.action === 'wordright') {
      ensurePad()
      col = wordRightIndex(inner, col)
      touched = true
    } else if (op.action === 'enter') {
      committed = true
      touched = true
    }
  }

  if (!touched) return {lines: baseLines, overlay: null, fallbackText: ''}

  const rebuilt = rebuildBoxedLine(inner, rightBorder, innerWidth)
  lines[row] = rebuilt.line
  const safeStart = Math.max(0, Math.min(pendingStart, col))
  const before = inner.slice(0, safeStart)
  const pending = inner.slice(safeStart, col)
  const rest = inner.slice(col)
  const cursorChar = rest ? ([...rest][0] || '') : ''
  const after = (rest ? rest.slice(cursorChar.length) : '') + rebuilt.suffix
  return {
    lines,
    overlay: {row, before, pending, after, cursorChar, committed},
    fallbackText: '',
  }
}

export function clearTerminalState(container) {
  if (!container) return
  container._termScreen = null
  container._termRaw = null
  container._termLines = null
  container._termOverlayRow = -1
}

export function renderTerminal(container, screen, reset = false, prediction = null) {
  const doc = container.ownerDocument
  const raw = screen ?? ''
  const hasPrediction = Boolean(prediction && (prediction.overlay || prediction.lines))
  if (reset || !container._termScreen || container._termScreen.parentNode !== container) {
    container._html = null
    container.textContent = ''
    const screenEl = doc.createElement('div')
    screenEl.className = 'term-screen'
    screenEl.setAttribute('role', 'log')
    screenEl.setAttribute('aria-live', 'off')
    container.append(screenEl)
    container._termScreen = screenEl
    container._termRaw = null
    container._termLines = []
    container._termOverlayRow = -1
  }
  if (!reset && !hasPrediction && container._termOverlayRow === -1 && container._termRaw === raw) {
    return {changed: false, mutations: 0, shift: 0}
  }
  container._termRaw = hasPrediction ? null : raw
  const screenEl = container._termScreen
  const next = hasPrediction ? prediction.lines : parseLines(raw)
  const overlay = prediction?.overlay || null

  if (!next.length) {
    const hadEmpty = screenEl.children.length === 1 && screenEl.firstElementChild?.className === 'term-empty'
    if (!hadEmpty) {
      screenEl.textContent = ''
      const empty = doc.createElement('div')
      empty.className = 'term-empty'
      empty.textContent = 'No terminal contents available.'
      screenEl.append(empty)
    }
    container._termLines = []
    container._termOverlayRow = -1
    return {changed: !hadEmpty, mutations: hadEmpty ? 0 : 1, shift: 0}
  }

  if (screenEl.children.length === 1 && screenEl.firstElementChild?.className === 'term-empty') {
    screenEl.textContent = ''
    container._termLines = []
  }

  let prev = container._termLines
  const shift = overlay ? 0 : detectScrollShift(prev, next)
  let mutations = 0
  if (shift > 0) {
    for (let i = 0; i < shift && screenEl.firstElementChild; i++) {
      screenEl.firstElementChild.remove()
      mutations++
    }
    prev = prev.slice(shift)
  }

  const common = Math.min(prev.length, next.length)
  for (let i = 0; i < common; i++) {
    const node = screenEl.children[i]
    if (!node) continue
    if (overlay && overlay.row === i) {
      if (setOverlayNode(node, overlay, doc)) mutations++
    } else if (prev[i] !== next[i] || node._hasOverlay) {
      if (setLineNode(node, next[i], doc)) mutations++
    }
  }

  while (screenEl.children.length > next.length) {
    screenEl.lastElementChild.remove()
    mutations++
  }

  if (next.length > screenEl.children.length) {
    const frag = doc.createDocumentFragment()
    for (let i = screenEl.children.length; i < next.length; i++) {
      const el = makeLineNode(next[i], doc)
      if (overlay && overlay.row === i) setOverlayNode(el, overlay, doc)
      frag.append(el)
      mutations++
    }
    screenEl.append(frag)
  }

  container._termLines = next
  container._termOverlayRow = overlay ? overlay.row : -1
  return {changed: mutations > 0 || shift > 0, mutations, shift}
}

export function fitTerminalFont({containerWidth, cols, charRatio = 0.605, maxFont = 13, minFont = 9} = {}) {
  if (!(containerWidth > 0) || !(cols > 0) || !(charRatio > 0)) return maxFont
  const fitted = containerWidth / ((cols + 0.5) * charRatio)
  const clamped = Math.max(minFont, Math.min(maxFont, fitted))
  return Math.floor(clamped * 10) / 10
}

export function nextPollDelay(unchangedStreak, active) {
  if (active) {
    if (unchangedStreak <= 0) return 220
    if (unchangedStreak <= 2) return 320
    return 500
  }
  if (unchangedStreak <= 0) return 260
  if (unchangedStreak === 1) return 420
  if (unchangedStreak === 2) return 680
  return 1000
}

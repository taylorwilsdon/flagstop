// macOS JavaScript for Automation. All input arrives as JSON, never as script source.
ObjC.import('Foundation')

function foreground(pid) {
  if (!Number.isInteger(pid) || pid < 1) return false
  try {
    const host = Application.currentApplication()
    host.includeStandardAdditions = true
    const stat = host.doShellScript('/bin/ps -p ' + pid + ' -o stat=')
    return stat.includes('+') && !/[TXZ]/.test(stat)
  } catch (e) {
    return false
  }
}

function cellWidth(cp) {
  if (cp === 0 || cp === 0x200c || cp === 0x200d || cp === 0xfeff) return 0
  if ((cp >= 0x0300 && cp <= 0x036f) || (cp >= 0x1ab0 && cp <= 0x1aff)
      || (cp >= 0x1dc0 && cp <= 0x1dff) || (cp >= 0x20d0 && cp <= 0x20ff)
      || (cp >= 0xfe00 && cp <= 0xfe0f) || (cp >= 0xfe20 && cp <= 0xfe2f)
      || (cp >= 0xe0100 && cp <= 0xe01ef)) return 0
  if (cp >= 0x1100 && (
      cp <= 0x115f || cp === 0x2329 || cp === 0x232a
      || (cp >= 0x231a && cp <= 0x231b) || (cp >= 0x23e9 && cp <= 0x23f3)
      || (cp >= 0x23f8 && cp <= 0x23fa) || (cp >= 0x25fd && cp <= 0x25fe)
      || (cp >= 0x2614 && cp <= 0x2615) || (cp >= 0x2648 && cp <= 0x2653)
      || cp === 0x267f || cp === 0x2693 || cp === 0x26a1
      || (cp >= 0x26aa && cp <= 0x26ab) || (cp >= 0x26bd && cp <= 0x26be)
      || (cp >= 0x26c4 && cp <= 0x26c5) || cp === 0x26ce || cp === 0x26d4
      || cp === 0x26ea || (cp >= 0x26f2 && cp <= 0x26f3) || cp === 0x26f5
      || cp === 0x26fa || cp === 0x26fd || cp === 0x2705
      || (cp >= 0x270a && cp <= 0x270b) || cp === 0x2728 || cp === 0x274c
      || cp === 0x274e || (cp >= 0x2753 && cp <= 0x2755) || cp === 0x2757
      || (cp >= 0x2795 && cp <= 0x2797) || cp === 0x27b0 || cp === 0x27bf
      || (cp >= 0x2b1b && cp <= 0x2b1c) || cp === 0x2b50 || cp === 0x2b55
      || (cp >= 0x2e80 && cp <= 0x303e) || (cp >= 0x3040 && cp <= 0xa4cf)
      || (cp >= 0xac00 && cp <= 0xd7a3) || (cp >= 0xf900 && cp <= 0xfaff)
      || (cp >= 0xfe10 && cp <= 0xfe19) || (cp >= 0xfe30 && cp <= 0xfe6f)
      || (cp >= 0xff00 && cp <= 0xff60) || (cp >= 0xffe0 && cp <= 0xffe6)
      || (cp >= 0x1f000 && cp <= 0x1fbff) || (cp >= 0x20000 && cp <= 0x3fffd)
  )) return 2
  return 1
}

function wrapRow(line, cols) {
  if (!line || !(cols > 0)) return [line || '']
  if (line.length * 2 <= cols && !line.includes('\t')) return [line]
  const out = []
  let cur = '', width = 0
  for (const ch of line) {
    const w = ch === '\t' ? Math.max(1, 8 - (width % 8)) : cellWidth(ch.codePointAt(0))
    if (w > 0 && width + w > cols && cur.length > 0) {
      out.push(cur)
      cur = ch
      width = w
    } else {
      cur += ch
      width += w
    }
  }
  out.push(cur)
  return out
}

// iTerm2's session.text() returns scrollback + screen with soft-wrapped lines unwrapped.
// Re-wrap from the bottom up and keep only the live viewport so old scrollback never leaks in.
function visibleScreen(raw, cols, rows) {
  if (!raw) return ''
  const normalized = String(raw).replace(/\r\n?/g, '\n')
  if (!(rows > 0)) return normalized
  const body = normalized.endsWith('\n') ? normalized.slice(0, -1) : normalized
  const lines = body.split('\n')
  if (!(cols > 0)) return lines.slice(-rows).join('\n')
  const visible = []
  for (let i = lines.length - 1; i >= 0 && visible.length < rows; i--) {
    const wrapped = wrapRow(lines[i], cols)
    const need = rows - visible.length
    const start = wrapped.length > need ? wrapped.length - need : 0
    for (let j = wrapped.length - 1; j >= start; j--) visible.push(wrapped[j])
  }
  visible.reverse()
  return visible.join('\n')
}

function readVisible(pane) {
  let cols = 0, rows = 0
  try {
    cols = Number(pane.columns()) || 0
    rows = Number(pane.rows()) || 0
  } catch (e) {}
  return {cols, rows, screen: visibleScreen(pane.text(), cols, rows)}
}

function perform(app, win, tab, pane, request) {
  if (request.action === 'focus') {
    app.activate()
    win.select()
    tab.select()
    pane.select()
    return {ok: true}
  }
  if (request.action === 'close') {
    pane.close()
    return {ok: true}
  }
  if (!foreground(request.pid)) return {error: 'Agent is no longer in the foreground.'}
  if (readVisible(pane).screen !== request.screen)
    return {error: 'The prompt changed. Review it before sending input.'}
  if (request.action === 'keys') {
    if (!Array.isArray(request.steps) || !request.steps.length) return {error: 'Unknown action.'}
    for (let i = 0; i < request.steps.length; i++) {
      const step = request.steps[i]
      if (step.pause && i > 0) delay(0.015)
      const chunk = step.paste ? '\x1b[200~' + step.text + '\x1b[201~' : step.text
      pane.write({text: chunk, newline: false})
    }
    delay(0.03)
    const after = readVisible(pane)
    const out = {ok: true, screen: after.screen}
    if (after.cols > 0) out.cols = after.cols
    if (after.rows > 0) out.rows = after.rows
    return out
  }
  const paste = request.action === 'paste' || request.action === 'reply'
  if (!paste && request.action !== 'type') return {error: 'Unknown action.'}
  const text = paste ? '\x1b[200~' + request.text + '\x1b[201~' : request.text
  pane.write({text, newline: false})
  if (request.action !== 'reply') {
    // Let the agent echo the input before taking the next screen revision.
    delay(0.03)
    const after = readVisible(pane)
    const out = {ok: true, screen: after.screen}
    if (after.cols > 0) out.cols = after.cols
    if (after.rows > 0) out.rows = after.rows
    return out
  }
  delay(0.15)
  if (!foreground(request.pid) || pane.id() !== request.pane || pane.tty() !== request.tty)
    return {error: 'Terminal changed during paste. Check the draft in iTerm2.'}
  pane.write({text: '\r', newline: false})
  return {ok: true}
}

function rgbHex(value) {
  if (!Array.isArray(value) || value.length < 3) return ''
  const nums = value.slice(0, 3).map(Number)
  if (nums.some(n => !Number.isFinite(n))) return ''
  const scale = Math.max(...nums) > 1 ? 65535 : 1
  return '#' + nums.map(n =>
    Math.max(0, Math.min(255, Math.round((n / scale) * 255))).toString(16).padStart(2, '0')
  ).join('')
}

function readTheme(pane) {
  const pick = fn => { try { return rgbHex(fn()) } catch (e) { return '' } }
  const theme = {
    bg: pick(() => pane.backgroundColor()),
    fg: pick(() => pane.foregroundColor()),
    bold: pick(() => pane.boldColor()),
    cursor: pick(() => pane.cursorColor()),
    selection: pick(() => pane.selectionColor()),
    selectedText: pick(() => pane.selectedTextColor()),
    accent: pick(() => pane.ansiCyanColor()),
    blue: pick(() => pane.ansiBlueColor()),
    green: pick(() => pane.ansiGreenColor()),
    yellow: pick(() => pane.ansiYellowColor()),
    red: pick(() => pane.ansiRedColor()),
  }
  return Object.values(theme).some(Boolean) ? theme : null
}

function snapshot(pane, id, needTheme, light) {
  const view = readVisible(pane)
  const info = {pane: id, screen: view.screen}
  if (view.cols > 0) info.cols = view.cols
  if (view.rows > 0) info.rows = view.rows
  if (light) return info
  try {
    info.processing = Boolean(pane.isProcessing())
  } catch (e) {}
  if (needTheme) {
    const theme = readTheme(pane)
    if (theme) info.theme = theme
  }
  return info
}

// A new tab runs the login shell, so the command finds the same PATH as a typed one.
function launch(app, command) {
  let win = app.windows().length ? app.currentWindow() : null
  const tab = win ? win.createTabWithDefaultProfile() : null
  if (!win) win = app.createWindowWithDefaultProfile()
  const pane = (tab || win).currentSession()
  pane.write({text: command})
  return {tty: pane.tty()}
}

function scan(app, request) {
  const terminals = {}
  const want = request.action === 'scan' ? new Set(request.ttys || []) : null
  if (want && !want.size) return {terminals}
  const cached = new Set(request.cachedThemes || [])
  for (const win of app.windows()) {
    for (const tab of win.tabs()) {
      for (const pane of tab.sessions()) {
        const tty = pane.tty()
        if (request.action === 'scan') {
          if (want.has(tty)) {
            const id = pane.id()
            terminals[tty] = snapshot(pane, id, !request.light && !cached.has(id), Boolean(request.light))
            if (Object.keys(terminals).length >= want.size) return {terminals}
          }
        } else if (tty === request.tty && pane.id() === request.pane) {
          if (request.action === 'read') return snapshot(pane, request.pane, Boolean(request.needTheme), false)
          return perform(app, win, tab, pane, request)
        }
      }
    }
  }
  if (request.action === 'scan') return {terminals}
  // A profile may close the pane itself once the agent exits.
  return request.action === 'close' ? {ok: true} : {error: 'This iTerm2 pane has closed.'}
}

function run() {
  const bytes = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile
  const request = JSON.parse($.NSString.alloc.initWithDataEncoding(bytes, $.NSUTF8StringEncoding).js)
  const app = Application('/Applications/iTerm.app')
  if (request.action === 'launch') return JSON.stringify(launch(app, request.command))
  if (!app.running()) return JSON.stringify({error: 'iTerm2 is unavailable.'})
  return JSON.stringify(scan(app, request))
}

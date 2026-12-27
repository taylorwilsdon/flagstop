// macOS JavaScript for Automation for iTerm2 and Terminal.app.
// All input arrives as JSON on stdin, never as script source.
ObjC.import('Foundation')
ObjC.import('AppKit')

const ITERM_ID = 'com.googlecode.iterm2'
const TERMINAL_ID = 'com.apple.Terminal'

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

function appRunning(bundleId, fallbackPath) {
  try {
    const list = $.NSRunningApplication.runningApplicationsWithBundleIdentifier(bundleId)
    if (list && Number(list.count) > 0) return true
    if (list && typeof list.count !== 'undefined') return false
  } catch (e) {}
  try {
    return Boolean(Application(fallbackPath || bundleId).running())
  } catch (e) {
    return false
  }
}

function openApp(bundleId, fallbackPath) {
  try {
    return Application(bundleId)
  } catch (e) {
    return Application(fallbackPath)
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

function rgbHex(value) {
  if (!Array.isArray(value) || value.length < 3) return ''
  const nums = value.slice(0, 3).map(Number)
  if (nums.some(n => !Number.isFinite(n))) return ''
  const scale = Math.max(...nums) > 1 ? 65535 : 1
  return '#' + nums.map(n =>
    Math.max(0, Math.min(255, Math.round((n / scale) * 255))).toString(16).padStart(2, '0')
  ).join('')
}

// --- iTerm2 ---

function readVisible(pane) {
  let cols = 0, rows = 0
  try {
    cols = Number(pane.columns()) || 0
    rows = Number(pane.rows()) || 0
  } catch (e) {}
  return {cols, rows, screen: visibleScreen(pane.text(), cols, rows)}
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
  const info = {pane: id, screen: view.screen, terminal: 'iTerm2', inputMode: 'raw'}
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
  if (request.action === 'line') {
    if (request.text) pane.write({text: request.text, newline: false})
    pane.write({text: '\r', newline: false})
    delay(0.03)
    const after = readVisible(pane)
    const out = {ok: true, screen: after.screen}
    if (after.cols > 0) out.cols = after.cols
    if (after.rows > 0) out.rows = after.rows
    return out
  }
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
  const expected = stripPrefix(request.pane, 'iterm:')
  if (!foreground(request.pid) || pane.id() !== expected || pane.tty() !== request.tty)
    return {error: 'Terminal changed during paste. Check the draft in iTerm2.'}
  pane.write({text: '\r', newline: false})
  return {ok: true}
}

// A new tab runs the login shell, so the command finds the same PATH as a typed one.
function launch(app, command) {
  let win = app.windows().length ? app.currentWindow() : null
  const tab = win ? win.createTabWithDefaultProfile() : null
  if (!win) win = app.createWindowWithDefaultProfile()
  const pane = (tab || win).currentSession()
  pane.write({text: command})
  return {tty: pane.tty(), terminal: 'iTerm2'}
}

function stripPrefix(value, prefix) {
  return typeof value === 'string' && value.startsWith(prefix) ? value.slice(prefix.length) : value
}

function scanIterm(app, request, terminals, want, cached) {
  const targetPane = stripPrefix(request.pane, 'iterm:')
  for (const win of app.windows()) {
    for (const tab of win.tabs()) {
      for (const pane of tab.sessions()) {
        const tty = pane.tty()
        if (request.action === 'scan') {
          if (want.has(tty) && !terminals[tty]) {
            const id = 'iterm:' + pane.id()
            terminals[tty] = snapshot(pane, id, !request.light && !cached.has(id), Boolean(request.light))
            if (Object.keys(terminals).length >= want.size) return {terminals}
          }
        } else if (request.action === 'focus_tty') {
          if (tty === request.tty) {
            app.activate()
            win.select()
            tab.select()
            pane.select()
            return {ok: true}
          }
        } else if (tty === request.tty && pane.id() === targetPane) {
          if (request.action === 'read') return snapshot(pane, request.pane, Boolean(request.needTheme), false)
          return perform(app, win, tab, pane, request)
        }
      }
    }
  }
  if (request.action === 'scan') return {terminals}
  if (request.action === 'focus_tty') return {ok: false}
  // A profile may close the pane itself once the agent exits.
  return request.action === 'close' ? {ok: true} : {error: 'This iTerm2 pane has closed.'}
}

// --- macOS Terminal.app ---

function readTerminalVisible(tab) {
  let cols = 0, rows = 0
  try {
    cols = Number(tab.numberOfColumns()) || 0
    rows = Number(tab.numberOfRows()) || 0
  } catch (e) {}
  return {cols, rows, screen: visibleScreen(tab.contents(), cols, rows)}
}

function readTerminalTheme(tab) {
  let settings = null
  try { settings = tab.currentSettings() } catch (e) {}
  if (!settings) return null
  const pick = fn => { try { return rgbHex(fn()) } catch (e) { return '' } }
  const theme = {
    bg: pick(() => settings.backgroundColor()),
    fg: pick(() => settings.normalTextColor()),
    bold: pick(() => settings.boldTextColor()),
    cursor: pick(() => settings.cursorColor()),
  }
  return Object.values(theme).some(Boolean) ? theme : null
}

function terminalSnapshot(tab, id, needTheme, light) {
  const view = readTerminalVisible(tab)
  const info = {pane: id, screen: view.screen, terminal: 'Terminal', inputMode: 'line'}
  if (view.cols > 0) info.cols = view.cols
  if (view.rows > 0) info.rows = view.rows
  if (light) return info
  try {
    info.processing = Boolean(tab.busy())
  } catch (e) {}
  if (needTheme) {
    const theme = readTerminalTheme(tab)
    if (theme) info.theme = theme
  }
  return info
}

function performTerminal(app, win, tab, request) {
  if (request.action === 'focus') {
    app.activate()
    try { if (win.miniaturized()) win.miniaturized = false } catch (e) {}
    try { win.frontmost = true } catch (e) {}
    try { win.index = 1 } catch (e) {}
    try { tab.selected = true } catch (e) {}
    return {ok: true}
  }
  if (request.action === 'close') {
    // Terminal.app has no per-tab close without Accessibility; close single-tab windows cleanly.
    try {
      if (win.tabs().length <= 1) win.close({saving: 'no'})
    } catch (e) {}
    return {ok: true}
  }
  if (!foreground(request.pid)) return {error: 'Agent is no longer in the foreground.'}
  if (readTerminalVisible(tab).screen !== request.screen)
    return {error: 'The prompt changed. Review it before sending input.'}
  if (request.action === 'reply') {
    const payload = request.text.includes('\n')
      ? '\x1b[200~' + request.text + '\x1b[201~'
      : request.text
    app.doScript(payload, {in: tab})
    return {ok: true}
  }
  if (request.action === 'line' || (request.action === 'type' && request.text === '\r')) {
    const payload = request.action === 'line' ? (request.text || '') : ''
    app.doScript(payload, {in: tab})
    delay(0.03)
    const after = readTerminalVisible(tab)
    const out = {ok: true, screen: after.screen}
    if (after.cols > 0) out.cols = after.cols
    if (after.rows > 0) out.rows = after.rows
    return out
  }
  return {error: 'Terminal.app only supports full-line input from Flagstop. Open Terminal for individual keys.'}
}

function launchTerminal(app, command, alreadyRunning) {
  let tab = null
  if (alreadyRunning) {
    const wins = app.windows()
    if (wins.length > 0 && typeof app.doScriptInNewTab === 'function') {
      try {
        tab = app.doScriptInNewTab(command, {nextTo: wins[0]})
      } catch (e) {
        tab = null
      }
    }
  }
  if (!tab) tab = app.doScript(command)
  return {tty: tab.tty(), terminal: 'Terminal'}
}

function scanTerminal(app, request, terminals, want, cached) {
  for (const win of app.windows()) {
    let winId = ''
    try { winId = String(win.id()) } catch (e) {}
    for (const tab of win.tabs()) {
      const tty = tab.tty()
      const id = 'terminal:' + winId + ':' + tty
      if (request.action === 'scan') {
        if (want.has(tty) && !terminals[tty]) {
          terminals[tty] = terminalSnapshot(tab, id, !request.light && !cached.has(id), Boolean(request.light))
          if (Object.keys(terminals).length >= want.size) return {terminals}
        }
      } else if (request.action === 'focus_tty') {
        if (tty === request.tty) {
          performTerminal(app, win, tab, {action: 'focus'})
          return {ok: true}
        }
      } else if (tty === request.tty && id === request.pane) {
        if (request.action === 'read') return terminalSnapshot(tab, id, Boolean(request.needTheme), false)
        return performTerminal(app, win, tab, request)
      }
    }
  }
  if (request.action === 'scan') return {terminals}
  if (request.action === 'focus_tty') return {ok: false}
  return request.action === 'close' ? {ok: true} : {error: 'This Terminal tab has closed.'}
}

function backendFor(request) {
  if (request.backend === 'terminal' || request.backend === 'iterm') return request.backend
  if (typeof request.pane === 'string' && request.pane.startsWith('terminal:')) return 'terminal'
  return 'iterm'
}

function run() {
  const bytes = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile
  const request = JSON.parse($.NSString.alloc.initWithDataEncoding(bytes, $.NSUTF8StringEncoding).js)

  if (request.action === 'launch') {
    if (request.backend === 'terminal') {
      const running = appRunning(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app')
      const app = openApp(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app')
      return JSON.stringify(launchTerminal(app, request.command, running))
    }
    const app = openApp(ITERM_ID, '/Applications/iTerm.app')
    return JSON.stringify(launch(app, request.command))
  }

  if (request.action === 'status') {
    return JSON.stringify({
      iterm: appRunning(ITERM_ID, '/Applications/iTerm.app'),
      terminal: appRunning(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app'),
    })
  }

  if (request.action === 'scan') {
    const terminals = {}
    const want = new Set(request.ttys || [])
    if (!want.size) return JSON.stringify({terminals})
    const cached = new Set(request.cachedThemes || [])
    const errors = []
    if (appRunning(ITERM_ID, '/Applications/iTerm.app')) {
      try {
        scanIterm(openApp(ITERM_ID, '/Applications/iTerm.app'), request, terminals, want, cached)
      } catch (e) {
        errors.push('Cannot reach iTerm2. Check macOS Privacy & Security → Automation.')
      }
    }
    if (Object.keys(terminals).length < want.size && appRunning(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app')) {
      try {
        scanTerminal(openApp(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app'), request, terminals, want, cached)
      } catch (e) {
        errors.push('Cannot reach Terminal. Check macOS Privacy & Security → Automation.')
      }
    }
    const out = {terminals}
    if (errors.length && Object.keys(terminals).length < want.size) out.error = errors.join(' ')
    return JSON.stringify(out)
  }

  if (request.action === 'focus_tty') {
    if (appRunning(ITERM_ID, '/Applications/iTerm.app')) {
      try {
        const res = scanIterm(openApp(ITERM_ID, '/Applications/iTerm.app'), request, {}, new Set(), new Set())
        if (res.ok) return JSON.stringify(res)
      } catch (e) {}
    }
    if (appRunning(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app')) {
      try {
        const res = scanTerminal(openApp(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app'), request, {}, new Set(), new Set())
        if (res.ok) return JSON.stringify(res)
      } catch (e) {}
    }
    return JSON.stringify({ok: false})
  }

  const backend = backendFor(request)
  if (backend === 'terminal') {
    if (!appRunning(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app'))
      return JSON.stringify({error: 'Terminal is unavailable.'})
    return JSON.stringify(scanTerminal(openApp(TERMINAL_ID, '/System/Applications/Utilities/Terminal.app'), request, {}, new Set(), new Set()))
  }
  if (!appRunning(ITERM_ID, '/Applications/iTerm.app'))
    return JSON.stringify({error: 'iTerm2 is unavailable.'})
  return JSON.stringify(scanIterm(openApp(ITERM_ID, '/Applications/iTerm.app'), request, {}, new Set(), new Set()))
}

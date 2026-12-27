import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'

import {
  SOLARIZED_DARK,
  parseLines,
  detectScrollShift,
  renderTerminal,
  terminalThemeVars,
  applyTerminalTheme,
  fitTerminalFont,
  nextPollDelay,
  foldKeyOp,
  takeKeyBatch,
  detectPromptAnchor,
  locateCursorFromDiff,
  predictTerminal,
} from '../flagstop/web/terminal.mjs'

function loadItermBridge(overrides = {}) {
  const src = readFileSync(new URL('../flagstop/iterm.js', import.meta.url), 'utf8')
  const ctx = {
    ObjC: {import() {}},
    Application: () => ({}),
    delay() {},
    ...overrides,
  }
  vm.runInNewContext(src, ctx, {filename: 'iterm.js'})
  return ctx
}

class FakeNode {
  constructor(tag, doc) {
    this.tagName = tag
    this.ownerDocument = doc
    this.children = []
    this.parentNode = null
    this.className = ''
    this.attrs = {}
    this.dataset = {}
    this._textContent = ''
    this.styleMap = new Map()
    this.style = {setProperty: (k, v) => this.styleMap.set(k, v)}
  }
  get firstElementChild() { return this.children[0] || null }
  get lastElementChild() { return this.children[this.children.length - 1] || null }
  get textContent() { return this._textContent }
  set textContent(v) {
    this._textContent = String(v)
    for (const child of this.children) child.parentNode = null
    this.children = []
  }
  setAttribute(k, v) { this.attrs[k] = v }
  append(...nodes) {
    for (const node of nodes) {
      if (node.tagName === '#fragment') {
        this.append(...node.children)
        node.children = []
      } else {
        node.parentNode = this
        this.children.push(node)
      }
    }
  }
  remove() {
    if (!this.parentNode) return
    const idx = this.parentNode.children.indexOf(this)
    if (idx >= 0) this.parentNode.children.splice(idx, 1)
    this.parentNode = null
  }
}

function makeDoc() {
  const doc = {
    createElement: tag => new FakeNode(tag, doc),
    createTextNode: text => {
      const node = new FakeNode('#text', doc)
      node._textContent = String(text)
      return node
    },
    createDocumentFragment: () => new FakeNode('#fragment', doc),
  }
  return doc
}

test('incremental render preserves unchanged line nodes, escapes HTML as plain text, and handles empty lines', () => {
  const doc = makeDoc()
  const container = doc.createElement('div')
  const first = renderTerminal(container, 'alpha\n\n<b>not html</b>\nspinner 1\n\n', true)
  assert.equal(first.changed, true)
  const screen = container._termScreen
  assert.equal(screen.children.length, 4)
  assert.equal(screen.children[0].textContent, 'alpha')
  assert.equal(screen.children[1].firstElementChild?.tagName, 'br')
  assert.equal(screen.children[2].textContent, '<b>not html</b>')
  assert.equal(screen.children[3].textContent, 'spinner 1')

  const kept0 = screen.children[0]
  const kept2 = screen.children[2]
  const second = renderTerminal(container, 'alpha\n\n<b>not html</b>\nspinner 2', false)
  assert.equal(second.changed, true)
  assert.equal(second.mutations, 1)
  assert.equal(screen.children[0], kept0)
  assert.equal(screen.children[2], kept2)
  assert.equal(screen.children[3].textContent, 'spinner 2')

  const noop = renderTerminal(container, 'alpha\n\n<b>not html</b>\nspinner 2', false)
  assert.equal(noop.changed, false)
  assert.equal(noop.mutations, 0)
})

test('scroll shift keeps surviving middle line nodes in place', () => {
  const doc = makeDoc()
  const container = doc.createElement('div')
  const linesA = Array.from({length: 10}, (_, i) => `line ${i}`)
  renderTerminal(container, linesA.join('\n'), true)
  const node5 = container._termScreen.children[5]

  const linesB = [...linesA.slice(2), 'line 10', 'line 11']
  assert.equal(detectScrollShift(linesA, linesB), 2)
  const patch = renderTerminal(container, linesB.join('\n'), false)
  assert.equal(patch.shift, 2)
  assert.equal(container._termScreen.children[3], node5)
  assert.equal(container._termScreen.children[9].textContent, 'line 11')
})

test('empty screen transitions cleanly to and from placeholder', () => {
  const doc = makeDoc()
  const container = doc.createElement('div')
  renderTerminal(container, '   \n\n', true)
  assert.equal(container._termScreen.firstElementChild.className, 'term-empty')
  renderTerminal(container, 'ready\r\n>', false)
  assert.deepEqual(parseLines('ready\r\n>'), ['ready', '>'])
  assert.equal(container._termScreen.children.length, 2)
  assert.equal(container._termScreen.children[0].textContent, 'ready')
  renderTerminal(container, '', false)
  assert.equal(container._termScreen.firstElementChild.className, 'term-empty')
})

test('terminal theme falls back to Solarized Dark, accepts valid iTerm2 colors, and rejects invalid CSS', () => {
  const fallback = terminalThemeVars(null)
  assert.equal(fallback.scheme, 'dark')
  assert.equal(fallback.vars['--term-bg'], SOLARIZED_DARK.bg)
  assert.equal(fallback.vars['--term-fg'], SOLARIZED_DARK.fg)
  assert.equal(fallback.vars['--term-accent'], SOLARIZED_DARK.accent)

  const custom = terminalThemeVars({
    bg: '#00212b',
    fg: '#93a1a1',
    accent: '#268bd2',
    selection: '#00212b', // identical to bg -> should derive a distinct selection tint
    bold: 'not-a-color;background:red',
  })
  assert.equal(custom.scheme, 'dark')
  assert.equal(custom.vars['--term-bg'], '#00212b')
  assert.equal(custom.vars['--term-fg'], '#93a1a1')
  assert.equal(custom.vars['--term-accent'], '#268bd2')
  assert.notEqual(custom.vars['--term-selection-bg'], '#00212b')
  assert.match(custom.vars['--term-bright'], /^#[0-9a-f]{6}$/)

  const light = terminalThemeVars({bg: '#fdf6e3', fg: '#657b83'})
  assert.equal(light.scheme, 'light')

  const doc = makeDoc()
  const el = doc.createElement('div')
  assert.equal(applyTerminalTheme(el, {bg: '#00212b', fg: '#93a1a1'}), true)
  assert.equal(el.styleMap.get('--term-bg'), '#00212b')
  assert.equal(el.dataset.termScheme, 'dark')
  assert.equal(applyTerminalTheme(el, {bg: '#00212b', fg: '#93a1a1'}), false)
})

test('adaptive poll delay stays fast while active and backs off smoothly when idle', () => {
  assert.ok(nextPollDelay(0, true) < nextPollDelay(3, true))
  assert.ok(nextPollDelay(0, false) < nextPollDelay(3, false))
  assert.ok(nextPollDelay(3, true) < nextPollDelay(3, false))
})

test('queue folding cancels local typos and takeKeyBatch stops at enter or prompts', () => {
  const queue = []
  foldKeyOp(queue, 'type', 'helo')
  foldKeyOp(queue, 'backspace')
  foldKeyOp(queue, 'type', 'lo')
  assert.deepEqual(queue, [{action: 'type', text: 'hello'}])

  foldKeyOp(queue, 'enter')
  foldKeyOp(queue, 'type', 'after')
  const first = takeKeyBatch(queue, false)
  assert.equal(first.payload.action, 'keys')
  assert.deepEqual(first.payload.steps, [{action: 'type', text: 'hello'}, {action: 'enter'}])
  assert.deepEqual(queue, [{action: 'type', text: 'after'}])

  // Prompt mode sends strictly one key at a time.
  foldKeyOp(queue, 'enter')
  const promptOne = takeKeyBatch(queue, true)
  assert.equal(promptOne.payload.action, 'type')
  assert.equal(queue.length, 1)
})

test('predictive local echo updates prompt lines inline, keeps box borders aligned, and reconciles cleanly', () => {
  const screen = '────────\n❯\n────────\n  status bar'
  const pred = predictTerminal(screen, [
    {action: 'type', text: 'fix bug'},
    {action: 'left'},
    {action: 'left'},
    {action: 'left'},
    {action: 'type', text: 'the '},
  ])
  assert.equal(pred.lines[1], '❯ fix the bug')
  assert.equal(pred.overlay.row, 1)
  assert.equal(pred.overlay.pending, 'fix the ')
  assert.equal(pred.overlay.cursorChar, 'b')
  assert.equal(pred.overlay.after, 'ug')

  // Boxed prompt preserves right border column width.
  const boxed = '╭────────────────────╮\n│ > hi               │\n╰────────────────────╯'
  const boxedPred = predictTerminal(boxed, [{action: 'type', text: ' there'}])
  assert.equal(boxedPred.lines[1], '│ > hi there         │')
  assert.equal(boxedPred.lines[1].length, boxed.split('\n')[1].length)

  // Cursor diff locks onto exact column after placeholder clears on first echo.
  const hint = locateCursorFromDiff('❯ Try "ask anything"\nstatus', '❯ h\nstatus', [{action: 'type', text: 'h'}])
  assert.equal(hint.row, 0)
  assert.equal(hint.col, 3)
  const nextPred = predictTerminal('❯ h\nstatus', [{action: 'type', text: 'ello'}], hint)
  assert.equal(nextPred.lines[0], '❯ hello')

  // Unrecognized screen falls back to live echo text without corrupting screen lines.
  const fallback = predictTerminal('some custom tui\nno prompt here', [{action: 'type', text: 'abc'}, {action: 'backspace'}])
  assert.equal(fallback.overlay, null)
  assert.equal(fallback.fallbackText, 'ab')

  // Confirmation menu lines are not mistaken for chat input anchors.
  assert.equal(detectPromptAnchor(['Do you want to allow?', '❯ 1. Yes', '  2. No']), null)

  // Rendering overlay and then clearing it restores plain textContent node cleanly.
  const doc = makeDoc()
  const container = doc.createElement('div')
  renderTerminal(container, screen, true)
  renderTerminal(container, screen, false, pred)
  assert.equal(container._termScreen.children[1]._hasOverlay, true)
  renderTerminal(container, '────────\n❯ fix the bug\n────────\n  status bar', false, null)
  assert.equal(container._termScreen.children[1]._hasOverlay, false)
  assert.equal(container._termScreen.children[1].textContent, '❯ fix the bug')
})

test('parseLines preserves trailing space on the last non-blank line while trimming TUI padding on prompts', () => {
  assert.deepEqual(parseLines('❯ hello \n\n  \n'), ['❯ hello '])
  const afterSpace = predictTerminal('❯ hello ', [{action: 'type', text: 'world'}])
  assert.equal(afterSpace.lines[0], '❯ hello world')

  // TUI padding spaces after an empty or short prompt do not push predicted input to the right margin.
  const paddedEmpty = predictTerminal('❯      ', [{action: 'type', text: 'hi'}])
  assert.equal(paddedEmpty.lines[0], '❯ hi')
  assert.equal(paddedEmpty.overlay.cursorChar, '')

  const paddedText = predictTerminal('❯ hi      ', [{action: 'type', text: '!'}])
  assert.equal(paddedText.lines[0], '❯ hi!')
  assert.equal(paddedText.overlay.cursorChar, '')
})

test('fitTerminalFont shrinks wide grids to avoid horizontal clipping and respects bounds', () => {
  assert.equal(fitTerminalFont({containerWidth: 700, cols: 80}), 13)
  const fitted80 = fitTerminalFont({containerWidth: 520, cols: 80})
  assert.ok(fitted80 < 13 && fitted80 >= 10)
  assert.ok(fitted80 * 80.5 * 0.605 <= 520)
  assert.equal(fitTerminalFont({containerWidth: 300, cols: 140, minFont: 9}), 9)
  assert.equal(fitTerminalFont({containerWidth: 0, cols: 80, maxFont: 12}), 12)
})

test('iterm.js visibleScreen strips scrollback, re-wraps soft-wrapped lines, and keeps trailing blanks inside rows', () => {
  const {visibleScreen, snapshot, perform, foreground} = loadItermBridge({
    Application: Object.assign(() => ({}), {
      currentApplication: () => ({
        includeStandardAdditions: false,
        doShellScript() { throw new Error('ps exited 1') },
      }),
    }),
  })

  // Stale 22-row hub scrollback above a live 22-row session must only return the live 22 rows.
  const staleHub = Array.from({length: 22}, (_, i) => i === 0 ? 'Sonnet hub' : (i === 10 ? 'esc to cancel' : `hub ${i}`))
  const liveFeed = Array.from({length: 22}, (_, i) => i === 0 ? 'Opus feed start' : `opus ${i}`)
  const full = [...staleHub, ...liveFeed].join('\n') + '\n'
  const sliced = visibleScreen(full, 80, 22)
  assert.deepEqual(sliced.split('\n'), liveFeed)

  // Trailing blank rows inside the visible viewport are preserved so scrollback never leaks in.
  const withBlanks = [...staleHub, 'live 1', 'live 2', '', '', ''].join('\n') + '\n'
  assert.equal(visibleScreen(withBlanks, 80, 5), 'live 1\nlive 2\n\n\n')

  // Soft-wrapped lines unwrapped by iTerm2 are re-wrapped to cols, slicing off rows above the viewport.
  const wrapped = visibleScreen('old\n' + 'a'.repeat(25) + '\nbottom', 10, 3)
  assert.deepEqual(wrapped.split('\n'), ['a'.repeat(10), 'a'.repeat(5), 'bottom'])

  // Wide characters (2 cells) wrap cleanly to the next row when only 1 column remains.
  const wide = visibleScreen('123456789中x', 10, 4)
  assert.deepEqual(wide.split('\n'), ['123456789', '中x'])

  // snapshot(light=true) and snapshot(light=false) produce identical visible screens and perform() agrees.
  let text = full
  const fakePane = {
    text: () => text,
    columns: () => 80,
    rows: () => 22,
    isProcessing: () => false,
    write: ({text: chunk}) => { text = text.slice(0, -1) + chunk + '\n' },
  }
  const lightSnap = snapshot(fakePane, 'p1', false, true)
  const fullSnap = snapshot(fakePane, 'p1', false, false)
  assert.equal(lightSnap.screen, fullSnap.screen)
  assert.equal(lightSnap.cols, 80)
  assert.equal(lightSnap.rows, 22)

  // Dead PID in foreground() returns false cleanly instead of throwing out of osascript.
  assert.equal(foreground(99999), false)
  const dead = perform({}, {}, {}, fakePane, {action: 'type', pid: 99999, screen: fullSnap.screen, text: 'a'})
  assert.equal(dead.error, 'Agent is no longer in the foreground.')

  // Live foreground perform() validates and returns the visible viewport with cols/rows.
  let fgAlive = true
  const liveCtx = loadItermBridge({
    Application: Object.assign(() => ({}), {
      currentApplication: () => ({
        includeStandardAdditions: false,
        doShellScript: () => (fgAlive ? 'S+' : 'S'),
      }),
    }),
  })
  const typed = liveCtx.perform({}, {}, {}, fakePane, {action: 'type', pid: 123, screen: fullSnap.screen, text: '!'})
  assert.equal(typed.ok, true)
  assert.equal(typed.cols, 80)
  assert.equal(typed.rows, 22)
  assert.equal(typed.screen.split('\n').length, 22)
  assert.equal(typed.screen.split('\n')[21], 'opus 21!')
  // Stale screen revision is rejected before writing.
  const stale = liveCtx.perform({}, {}, {}, fakePane, {action: 'type', pid: 123, screen: fullSnap.screen, text: 'x'})
  assert.equal(stale.error, 'The prompt changed. Review it before sending input.')
})

test('iterm.js supports native Terminal.app snapshot, theme, reply, line input, launch and safe close', () => {
  let screenText = 'Do you want to proceed?\n[y/n] '
  const scripts = []
  let closed = false
  let activated = false
  let selected = false
  const tab = {
    tty: () => '/dev/ttys004',
    contents: () => screenText,
    numberOfColumns: () => 100,
    numberOfRows: () => 30,
    busy: () => true,
    selected: false,
    currentSettings: () => ({
      backgroundColor: () => [65535, 65535, 65535, 65535],
      normalTextColor: () => [0, 0, 0, 65535],
      boldTextColor: () => [16384, 16384, 16384, 65535],
      cursorColor: () => [32768, 32768, 32768, 65535],
    }),
  }
  const win = {
    id: () => 42,
    tabs: () => [tab],
    miniaturized: () => true,
    frontmost: false,
    index: 2,
    close: () => { closed = true },
  }
  const app = {
    activate: () => { activated = true },
    windows: () => [win],
    doScript: (cmd, opts) => {
      scripts.push({cmd, target: opts?.in || null})
      screenText += cmd + '\n'
      return {tty: () => '/dev/ttys010'}
    },
    doScriptInNewTab: (cmd, opts) => {
      scripts.push({cmd, nextTo: opts?.nextTo || null})
      return {tty: () => '/dev/ttys011'}
    },
  }

  const ctx = loadItermBridge({
    Application: Object.assign(() => app, {
      currentApplication: () => ({
        includeStandardAdditions: false,
        doShellScript: () => 'S+',
      }),
    }),
  })

  const snap = ctx.terminalSnapshot(tab, 'terminal:42:/dev/ttys004', true, false)
  assert.equal(snap.terminal, 'Terminal')
  assert.equal(snap.inputMode, 'line')
  assert.equal(snap.cols, 100)
  assert.equal(snap.rows, 30)
  assert.equal(snap.processing, true)
  assert.deepEqual({...snap.theme}, {bg: '#ffffff', fg: '#000000', bold: '#404040', cursor: '#808080'})

  // Focus unminimizes and selects the tab.
  assert.deepEqual({...ctx.performTerminal(app, win, tab, {action: 'focus'})}, {ok: true})
  assert.equal(activated, true)
  assert.equal(win.miniaturized, false)
  assert.equal(tab.selected, true)

  // Raw non-Return keystrokes are rejected so Terminal.app never silently appends Enter to arrows/Esc.
  const rejected = ctx.performTerminal(app, win, tab, {
    action: 'type', pid: 55, screen: snap.screen, text: '\x1b[B',
  })
  assert.match(rejected.error, /full-line input/i)
  assert.equal(scripts.length, 0)

  // Explicit line input sends via doScript and returns updated visible screen.
  const lineRes = ctx.performTerminal(app, win, tab, {
    action: 'line', pid: 55, screen: snap.screen, text: 'y',
  })
  assert.equal(lineRes.ok, true)
  assert.equal(scripts[0].cmd, 'y')
  assert.equal(scripts[0].target, tab)

  // Multi-line reply wraps in bracketed paste; single-line reply stays plain text.
  const rev2 = ctx.readTerminalVisible(tab).screen
  assert.deepEqual({...ctx.performTerminal(app, win, tab, {
    action: 'reply', pid: 55, screen: rev2, text: 'hello world',
  })}, {ok: true})
  assert.equal(scripts[1].cmd, 'hello world')

  const rev3 = ctx.readTerminalVisible(tab).screen
  assert.deepEqual({...ctx.performTerminal(app, win, tab, {
    action: 'reply', pid: 55, screen: rev3, text: 'line 1\nline 2',
  })}, {ok: true})
  assert.equal(scripts[2].cmd, '\x1b[200~line 1\nline 2\x1b[201~')

  // Launch uses doScriptInNewTab when already running, and doScript when cold-started.
  assert.deepEqual({...ctx.launchTerminal(app, 'cd -- /tmp && claude', true)}, {tty: '/dev/ttys011', terminal: 'Terminal'})
  assert.deepEqual({...ctx.launchTerminal(app, 'cd -- /tmp && claude', false)}, {tty: '/dev/ttys010', terminal: 'Terminal'})

  // Close leaves multi-tab windows open and closes single-tab windows cleanly.
  const multiWin = {...win, tabs: () => [tab, tab]}
  ctx.performTerminal(app, multiWin, tab, {action: 'close'})
  assert.equal(closed, false)
  ctx.performTerminal(app, win, tab, {action: 'close'})
  assert.equal(closed, true)

  // scan skips non-running apps completely (never prompts Automation for closed iTerm2).
  const touched = []
  const scanCtx = loadItermBridge({
    $: {
      NSFileHandle: {fileHandleWithStandardInput: {readDataToEndOfFile: 'raw'}},
      NSString: {
        alloc: {
          initWithDataEncoding: () => ({
            js: JSON.stringify({action: 'scan', ttys: ['/dev/ttys004']}),
          }),
        },
      },
      NSUTF8StringEncoding: 4,
      NSRunningApplication: {
        runningApplicationsWithBundleIdentifier: id => ({count: id === 'com.apple.Terminal' ? '1' : '0'}),
      },
    },
    Application: Object.assign(id => {
      touched.push(id)
      return app
    }, {
      currentApplication: () => ({includeStandardAdditions: false, doShellScript: () => 'S+'}),
    }),
  })
  const scanned = JSON.parse(scanCtx.run())
  assert.deepEqual(touched, ['com.apple.Terminal'])
  assert.equal(scanned.terminals['/dev/ttys004'].terminal, 'Terminal')
  assert.equal(scanned.terminals['/dev/ttys004'].pane, 'terminal:42:/dev/ttys004')
})

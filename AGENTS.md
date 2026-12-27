# Contributing to Flagstop

Flagstop is a personal macOS, Linux and Windows dashboard for live Claude Code, Codex and Antigravity (`agy`) sessions. Keep it fast to open, easy to scan and safe to reply from. Read [README.md](README.md) for the user workflow and known limitations.

## Keep the footprint small

- Target Python 3.9+ and the standard library. On macOS, the optional LaunchAgent uses `/usr/bin/python3`, which may be older than the Python on your PATH.
- Prefer built-in OS tools and APIs, existing agent metadata and plain HTML, CSS and JavaScript. Preserve the no-install, no-build workflow. Keep assets local.
- Keep polling cheap. Bound log reads, reuse unchanged transcripts and tolerate missing files, partial writes and SQLite contention. One unreadable session should leave the rest usable.

## Where to change things

The app is the `flagstop/` package and tests live in `tests/`. Paths below are relative to `flagstop/`, except the launchers in the project root. Use relative imports inside the package.

- **`sessions.py`** discovers live processes and reads provider data (`lsof` on macOS, `/proc` on Linux, Win32 APIs on Windows). On POSIX, match the terminal on stdin (file descriptor 0) since daemons can hold unrelated terminal handles. Claude binaries may have version numbers for names. For shared Codex daemons, attach a transcript only when the match is unique. For agy, use presence locks to identify active conversations.
- **`launch.py`** lists models, efforts and recent directories for new sessions and builds the start command. Only catalog values, a quoted existing directory and the UUID of a known Claude session may reach that command.
- **`history.py`** totals token usage across every recent transcript, live or not. JSONL files are read incrementally, so keep parsers line by line and count each request once.
- **`pricing.py`** and **`prices.json`** estimate API list costs offline. Take rates from a published source, never from memory.
- **`limits.py`** reads plan quota through each provider's CLI. Only use commands that spend no model tokens, and never read credentials directly.
- **`unfinished.py`** finds work that closed Claude sessions left behind. Prove it with Git and GitHub where possible. Hiding real work is worse than showing extra. Only call a model when the user clicks, with tools disabled and conversation text on stdin.
- **`server.py`** combines session metadata with visible terminal prompts, serves the UI and validates actions. Keep `ORDER` in sync with `groups` in `web/app.js`. Register new static assets in `FILES`.
- **`terminals.py`** routes terminal discovery, screen reads, input, focus, close and launch across macOS Terminal, iTerm2, tmux, WezTerm, Kitty, Windows Terminal, Windows Console and Linux desktop terminal launch fallbacks using only built-in OS tools/APIs and each terminal's own CLI. Validate pane IDs and never trust client-supplied socket paths.
- **`iterm.js`** runs under macOS JavaScript for Automation via `osascript` for both iTerm2 and macOS Terminal.app. Check running apps via `NSRunningApplication` before sending Apple Events so closed apps are never prompted. Pass data as JSON on stdin. Keep user text out of script source and shell commands, apart from the quoted directory in `launch.py`.
- **`wincon.py`** runs as a short-lived detached Python helper on Windows using `ctypes` Win32 Console APIs (`AttachConsole`, `ReadConsoleOutputCharacterW`, `WriteConsoleInputW`) for Windows Terminal and Windows Console. Pass data as JSON on stdin so `AttachConsole` never disturbs the Flagstop server process.
- **`web/`** contains the browser UI. Preserve keyboard navigation, per-session drafts, scroll position and the user's selection across refreshes. Check narrow windows and both themes. Escape transcript and terminal content before rendering HTML.
- **`Flagstop.command`**, **`flagstop.sh`**, **`Flagstop.bat`**, **`login.sh`** and **`login.cmd`** handle startup and optional per-user login services. All check the default port and the HTML title. Update them together if either changes.

## Protect live sessions

- Keep agent stores read-only. Use synthetic fixtures and avoid logging or committing conversations, terminal contents, credentials or personal paths.
- Preserve loopback binding, Host and Origin validation, the `X-Flagstop` API header and the static file allowlist.
- Status is a hint. Before sending input, refresh discovery and verify the session ID, TTY, pane ID and foreground process. Reject stale prompt revisions and shell mode. Keep unmatched panes read-only. Never auto-approve a prompt or retry a send that may have partially succeeded.

## Verify changes

Run `python3 -m unittest -v` and `node --test tests/*.mjs` from the project root. Keep tests small and focused. Mock `flagstop.server.discover` and `flagstop.server.iterm` for action tests. Cover a changed pane or closed session when touching reply routing.

- Verify UI changes with code inspection and focused tests first. Use a browser only if an issue remains unresolved and requires browser inspection. In that case, run `python3 -m flagstop --port 8766` and visit `http://127.0.0.1:8766/` with synthetic fixtures to investigate the specific issue.
- For launcher changes, run `zsh -n Flagstop.command` and `bash -n login.sh`. Installing the LaunchAgent changes the user's login settings.
- Use a disposable session for end-to-end input checks. Never send test input to the user's active conversations. If a needed check is blocked by browser access, port binding or Automation, report which checks were simulated or skipped.

Update `README.md` when behavior, shortcuts, permissions or setup change.

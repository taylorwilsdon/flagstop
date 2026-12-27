# Flagstop

A local dashboard for interactive Claude Code, Codex and Antigravity (`agy`) sessions on **macOS, Linux and Windows**. Uses Python 3.9+, built-in OS tools and a browser. No package installation, account setup or changes to agent configuration.

## Open it

```sh
git clone https://github.com/taylorwilsdon/flagstop.git
cd flagstop
python3 -m flagstop --open    # macOS / Linux (or: py -m flagstop --open on Windows)
```

You can also use the one-click / one-command launcher for your OS, keep it running and bookmark [Flagstop](http://127.0.0.1:8765/). Ctrl+C stops the server. Use `--port 8766` if needed.

- **macOS**: Double-click **Flagstop.command** in Finder (or run `./flagstop.sh`). Allow macOS Automation access to Terminal or iTerm2 when prompted (Flagstop only contacts whichever app is running).
- **Linux**: Run `./flagstop.sh` (or `python3 -m flagstop --open`).
- **Windows**: Double-click **Flagstop.bat** in File Explorer (or run `py -m flagstop --open`).

### Supported terminals

Sessions running across multiple terminals at once are discovered and controlled together:

- **macOS Terminal** and **iTerm2** (macOS) work out of the box via macOS Automation.
- **Windows Terminal** and **Windows Console** (PowerShell / Command Prompt on Windows) work out of the box via built-in Win32 Console APIs — including live screen streaming and interactive typing.
- **tmux** (macOS & Linux) works automatically whenever a tmux server is running — including inside Ghostty, Alacritty, Warp, GNOME Terminal, Konsole, VS Code or Cursor.
- **WezTerm** (macOS, Linux & Windows) works automatically via its built-in `wezterm cli` socket while WezTerm is running.
- **Kitty** (macOS & Linux) works automatically when `allow_remote_control yes` and `listen_on unix:/tmp/kitty-{kitty_pid}` (or `KITTY_LISTEN_ON`) are enabled in `kitty.conf`.
- **Other Linux desktop terminals** (Ghostty, Alacritty, GNOME Terminal, Konsole, XFCE Terminal, Foot, XTerm) are discovered via `/proc` (read-only terminal view unless inside tmux/WezTerm/Kitty) and can launch new sessions automatically.

### Optional auto-start at login

Stop the foreground server first, then run the login installer for your platform (reinstall after moving this directory):

- **macOS**: `./login.sh install` loads a per-user LaunchAgent using `/usr/bin/python3` and opens Flagstop (`./login.sh remove` stops and removes it). The background process may need its own Automation permission.
- **Linux**: `./login.sh install` creates and enables a per-user systemd service (`~/.config/systemd/user/flagstop.service`) and opens Flagstop (`./login.sh remove` stops and removes it).
- **Windows**: `login.cmd install` registers a per-user login entry (`HKCU\...\Run` via `pythonw.exe`, no administrator privileges required) and starts Flagstop in the background (`login.cmd remove` stops and removes it).

## Starting a session

Press **N** or the **+** beside the session filter. Pick a harness, a directory and optionally a model, effort level and terminal (when more than one supported terminal is available), then start. Flagstop opens a new tab or window in your chosen (or currently running) terminal, runs the command in your login shell and selects the session once it appears. Check the new session for a directory trust prompt.

- Directory suggestions come from each harness's local history, ranked by the number of days used in the past 30, then by last use.
- **Default** passes no flag, so your harness and project configuration decide.
- Claude Code models are its `fable`, `opus`, `sonnet` and `haiku` aliases. Codex models come from its local model cache. Antigravity models come from `agy models`, which already include an effort level.

## Working with sessions

- Press **/** to search titles, directories, agents, models, plans, terminal names or recently used tools, MCP servers, skills and plugins. Use **J** and **K** to move between sessions. **?** lists shortcuts.
- **Needs input** includes detected terminal prompts and idle conversations ending in a question. Status is inferred from the agent's local records and visible screen. It can lag, miss a prompt or mistake a question for a request.
- In conversation view, **R** focuses the reply box. Enter sends, Shift+Enter adds a line. Unsent drafts stay in the tab until reload. Replies paste into the existing terminal input and press Return.
- Assistant replies render Markdown locally with [markdown-it](flagstop/web/vendor/markdown-it.LICENSE), including nested lists, fenced code and pipe tables. Scroll wide tables sideways. HTTP and HTTPS links open in a new tab. Images show their alt text, and local file links show the destination on hover. User messages and the terminal stay plain text.
- Press **T** to toggle terminal view. Flagstop streams the active terminal pane incrementally, matches Terminal.app, iTerm2 and Kitty theme colors (defaulting to Solarized Dark) and preserves selection on unchanged lines.
- In **iTerm2, tmux, WezTerm, Kitty, Windows Terminal and Windows Console**, review the screen, then **click inside the terminal** or press **R** to focus it. While focused, typing, arrows, Tab, Esc, Enter and Ctrl shortcuts go directly to the terminal. **Shift+Enter** adds a line. **⌘V** (macOS) or **Ctrl+Shift+V** (Linux / Windows) pastes without pressing Return. Click outside or press **Shift+Esc** to use dashboard shortcuts again.
- In **macOS Terminal**, chat replies and live screen streaming work out of the box, and terminal view provides a line input (press **R** to focus, **Enter** to send a line or press **Enter** alone to confirm a prompt). Because Terminal.app's built-in scripting dictionary only provides `do script` (which always appends Return) and Flagstop never uses Accessibility or simulated global keystrokes, use the external arrow (**Show in Terminal**) when you need individual arrow keys, Esc or Ctrl shortcuts.
- Terminal input joins any draft already in the terminal. Avoid typing in both places at once. Screen updates can lag. Losing focus, a changed prompt or a failed send can discard queued keys. Check the terminal before retrying. The external arrow opens the corresponding window, tab or pane.
- For read-only sessions, on macOS check **System Settings → Privacy & Security → Automation** (for Terminal or iTerm2) and confirm that a supported terminal is running. On Linux, run sessions inside **tmux**, **WezTerm** or **Kitty** for live terminal control. A terminal without a supported backend or Claude in shell mode cannot receive input from Flagstop.

## Ending a session

The power button beside the external arrow ends the selected session after you confirm. Flagstop rechecks the session, terminal and pane, then asks the agent to exit cleanly (SIGTERM on macOS/Linux, `taskkill /T` on Windows) so it can save its transcript and stop its child processes. An agent still running after five seconds is force-killed. Finally, Flagstop closes its pane or window (in macOS Terminal and Windows Terminal, sibling tabs in a multi-tab window stay open while standalone windows close cleanly). Other tabs and splits stay open. Work in progress is interrupted. A shared Codex daemon keeps running.

## Git worktrees and pull requests

The session list shows the checked-out branch or detached commit, with **Linked** for a linked worktree. The tree count includes the primary checkout. Open the branch row under the session title to see each worktree's path, commit, open PRs and other live sessions. Select a session title to jump to it or a PR number to open GitHub. Search with **/** by repository, branch, PR number or title.

Local details use Git in the session's reported directory. For GitHub.com PRs, install [GitHub CLI](https://cli.github.com/) and sign in with `gh auth login`. If `gh` is available, Flagstop queries GitHub for the repository named by the HTTPS or SSH `origin` and its fork parent, if any. It matches the exact source repository and branch among the 100 most recently updated open PRs per repository. A differently named local branch can miss a match. Local data refreshes about every 10 seconds and PRs about once a minute. The header refresh button requests both immediately.

**Merge…** opens a confirmation with the repository, PR, source and target branches, commit and available merge methods. It requires a writable session, GitHub write access, a matching local and PR head, and a ready PR. Resolve drafts, conflicts, failing checks or merge queues on GitHub. Flagstop rechecks the session, checkout and PR before asking GitHub to merge the reviewed commit. It leaves local branches, worktrees and uncommitted changes alone. If the outcome is uncertain, check GitHub before trying again.

## Unfinished work

Switch to **Unfinished** in the header (or press **U**) to find what Claude Code sessions from the past 30 days left behind. Each item shows its evidence and up to three related sessions. Choose a closed session to resume it in a new terminal tab or window, or an open one to jump to it. Dismissed items return when the work changes. Dismissals are stored in the browser.

**Never landed** comes from Git and GitHub and spends no tokens. Starting from the directories where sessions ran, Flagstop lists:

- Uncommitted files changed in the past 30 days, in any worktree of those repositories.
- Local branches with commits missing from the default branch, if they are recent or a session used them. Rebased and cherry-picked commits count as landed.
- Open pull requests that a session linked or that match one of those branches.

A branch, its worktree and its pull request form one item. A merged or closed pull request settles its branch and linked worktree unless work continued afterwards. Changes in the primary checkout always show. Without [GitHub CLI](https://cli.github.com/), squash-merged branches can still appear. Flagstop compares against your last fetch and never fetches, commits or cleans up. Pull requests are matched locally, so branch names are not sent to GitHub.

**Left hanging** covers conversations that ended with a question, a next step or a failure outstanding, which Git cannot see. **Review with Claude** sends each closed conversation's title, last request, the end of its final reply and its linked pull request states to Claude Haiku through your `claude` CLI. This uses plan tokens and only runs when you click it. Claude gets no tools and saves no session. A review covers the 80 newest unreviewed conversations. Verdicts can be wrong. They stay in memory until the conversation changes or Flagstop restarts.

## Subagent activity

In conversation view, expand **Subagents** under the session title to see what the selected session delegated. The row appears when Flagstop detects child activity. Running agents come first. Each entry shows the task or agent name, status, model, last update and up to three recent tool calls when available. The panel refreshes with the conversation. Replies still go to the parent session.

Flagstop matches Claude Code's Agent and Task calls with its subagent logs, Codex spawn calls with child threads, and Antigravity conversations with their recorded parent. A successful launch can leave a child running. **Idle** means a child can be between turns. **Unconfirmed** means the records are inconclusive, including unfinished Claude logs that have been quiet for two minutes.

The panel shows up to 24 recent entries. Missing links, older records, large tool results and incomplete writes can leave gaps. It omits child prompts, replies and raw tool output.

## Recently used tools

In conversation view, each tool call appears where it started. The wrench row shows the action, a short target such as a filename or command when available, and the outcome. Results update the original row even when parallel calls finish out of order. **Result returned** means the provider supplied a response without a success or failure signal. **No result recorded** means Flagstop hasn't seen a matching result. A call may still be waiting for approval.

The chat includes up to 120 recent calls alongside up to 60 messages. Flagstop shows selected details such as exit codes and line counts. It leaves raw tool output and full argument lists out of these rows. Older, oversized or incomplete records can leave gaps.

The wrench beside a session counts distinct entries across **MCP servers**, **Skills**, **Plugins** and **Tools**. Hover over it or open the usage row under the conversation title to see the names grouped by category. Calling the same tool repeatedly counts once. An MCP server and its tool count separately.

Flagstop uses recent local calls and skill loads, including recognized reads of `SKILL.md`. It shows up to 32 names per category. Calls can fail or await approval, and providers can omit names or plugin ownership. The wrench stays hidden when no usage is detected. Installed tools alone never appear.

## Token counts and plan usage

Open the token count under a conversation title for the model, input and output breakdown, and any shared plan limits and reset times. Counts include repeated context and cached tokens across requests. They can exceed the model's context window. Plan percentages are provider snapshots shared across conversations and can lag until the agent updates them. Flagstop hides expired windows and never converts token counts into a quota percentage. Cost estimates appear only in the [usage tracker](#usage-tracker).

- **Codex** uses the latest thread total in the rollout, falling back to the local thread database. Plan and limit snapshots come from that conversation's Codex events. Ambiguous terminal matches show no usage.
- **Claude Code** uses the latest saved usage totals plus subsequent distinct assistant responses. Flagstop checks the session owner's account and organization against Claude's local profile before showing its plan and cached limits.
- **Antigravity** uses model requests from the conversation database. For a local plan label, put `{"agy": "Google AI Pro"}` in `plans.json` in the project root. Optional `claude` and `codex` labels also apply to all matched sessions of that agent missing a reported plan. Labels do not supply limits. This file is ignored by Git.

**Recent** marks a subtotal from a bounded history (4 MiB of log data or up to 256 Antigravity requests within 4 MiB). **≈** marks a rough estimate from visible messages at four characters per token when no counters are available. This can miss tool calls, hidden context and older turns.

## Usage tracker

The header shows tokens used in the last 24 hours across Claude Code, Codex and Antigravity, with a bar for each one's share: orange for Claude Code, black (white in dark mode) for Codex and blue for Antigravity. Hover over it for percentages. Open it to compare the last hour, 24 hours, 7 days and 30 days by harness and model, with cached input, other input and output totals. Hover over a number for the exact count. It refreshes every 30 seconds.

Dollar figures estimate what each request would cost at standard API list prices, in the style of [ccusage](https://github.com/ryoppippi/ccusage). They are not what a subscription bills. Cache reads, 5-minute and 1-hour cache writes and long-prompt surcharges are priced separately. Fast, priority and batch tiers, tool fees and cache storage are ignored. Prices live in `flagstop/prices.json`, a December 2026 snapshot of [LiteLLM's price list](https://github.com/BerriAI/litellm/blob/main/model_prices_and_context_window.json), so nothing is fetched at runtime. Edit that file to change a rate or add a model, then restart Flagstop. Models without a price are named below the table and left out of the totals.

Local and open-weight models show a plain-English name and a **Local** or **Open weights** badge wherever models are listed (tracker, session usage, composer target, subagents and Stats), for example `Qwen 4 35B A3B` with `Local · GGUF Q4_K_M`. Hover the badge for the size, active parameters, quantization and the exact model ID. The display name is decoded from the model ID itself, so it works for any harness and does not need a per-model entry.

The tracker covers closed sessions and subagents as well as live ones. It only knows what the local logs still hold, so deleted or expired transcripts drop out. Claude Code, for example, removes old transcripts after 30 days by default. Internal requests that an agent never logs are not counted. These are not billing or quota figures.

## Stats tab

Switch to **Stats** in the header (or press **S**) for a full-screen analytics dashboard over the last hour, 24 hours, 7 days, 30 days, 90 days or all time, filterable by harness. All time covers whatever transcripts are still on disk and charts by week once they span more than 90 days. It adds an interactive stacked usage timeline (tokens, estimated API value or turns, stacked by harness or token type), an interactive harness/model share donut, a 7×24 local-time coding rhythm heatmap with peak-window summary, token vs. cost anatomy with estimated prompt-cache savings, top workspaces, standout records, live plan runway gauges, a sortable model telemetry table and a one-click Markdown summary copy button.

## Plan limits

The header shows how much of each agent's tightest plan limit is left, in amber under 25% and red under 10%. Hover to see which limit it is, or open the tracker for every limit and its reset time. On narrow windows the figures appear only in the open tracker.

Flagstop asks each installed CLI: `claude -p /usage`, the Codex app-server's rate limit request and `agy usage`. These spend no model tokens, but the CLIs contact their providers using your existing sign-in. Answers are cached for five minutes. Use **Refresh** in the tracker, or the header refresh button, to check sooner.

## How it works

The page polls while open. The server discovers the current user's live interactive sessions — via `lsof` on macOS, `/proc` on Linux, and Win32 process/console APIs on Windows — and matches them against Claude's session records, Codex rollouts and writer locks, and agy presence locks. It reads recent messages from local JSONL files and read-only SQLite databases. It shows up to 60 messages, using a bounded log tail. Tool output, some attachments and older messages can be missing. These formats can change with CLI updates.

When Codex shares a daemon, Flagstop first looks for a unique workspace match. If multiple terminals or threads share the directory, it checks a bounded tail of each current process's Markdown stream in the read-only Codex log database. The last 80 characters of the latest assistant reply must match uniquely and the timestamps must agree within five seconds. Short, incomplete or duplicate replies and unavailable logs can leave a terminal unmatched. In that case messages and usage stay hidden and you can use terminal view. Shell choice doesn't matter. Remote processes, detached jobs and unsupported terminals outside tmux may be invisible or read-only.

macOS Automation (for Terminal and iTerm2), Win32 Console APIs (for Windows Terminal and Windows Console), and built-in local CLIs (for tmux, WezTerm and Kitty) open tabs or windows for new sessions, read matching panes and send input after rechecking the session, terminal, pane and foreground process. No accessibility or simulated global keystrokes are used. The server listens only on IPv4 loopback, checks browser origins and serves assets locally. Other local processes can access it. Use on a trusted machine and avoid forwarding the port. No conversation history is written by Flagstop. It leaves your machine only when you click **Review with Claude**. The usage tracker reads each recent log once per server run, then only new data, and keeps token counts in memory.

Run `python3 -m unittest` for the smoke tests. With Node.js available, `node --test tests/*.mjs` checks the browser renderers.

## Contributing

See [AGENTS.md](AGENTS.md) for the code layout, safety rules and checks. Never include real transcripts, terminal contents or credentials in issues, fixtures or pull requests.

## License

[MIT](LICENSE). The bundled markdown-it is also MIT licensed, see [its license](flagstop/web/vendor/markdown-it.LICENSE).

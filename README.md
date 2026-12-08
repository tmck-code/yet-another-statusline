# YAS! (Yet Another Statusline)

🌈 Check out the official landing page here: [YAS! Yet Another Statusline](https://tmck-code.github.io/pages/yas.html)

<img width="1834" height="979" alt="image" src="https://github.com/user-attachments/assets/9c3137b4-dd01-478e-b3bb-6b9d39570104" />

_Most common form is displaying the first few rows, which include the loaded plugins & skills. Extra sections appear below them as needed_

## Install/Update

Requires Python 3.10+, and a [Nerd Font](https://www.nerdfonts.com/font-downloads) to render the icons.

```bash
curl -fsSL https://raw.githubusercontent.com/tmck-code/yet-another-statusline/main/ops/install.sh | bash
```

YAS also runs a `UserPromptSubmit` hook (`yas-prompt-hook.py`) that records
per-session prompt timestamps, enabling **accurate turn-scoped subagent display**.
A plugin install registers it through the plugin's own `hooks/hooks.json`, so the
installer keeps it out of `settings.json` (and removes a copy an older installer
wrote there). For a git-clone install, or with the plugin disabled, the installer
upserts it into `settings.json` instead: foreign hooks are preserved, stale paths
are rewritten on upgrade, and it is removed on uninstall.

Or install manually:

```bash
claude plugin marketplace add tmck-code/yet-another-statusline#main
claude plugin install yas@yet-another-statusline
claude -p "/yas:init"
```

If you need to install non-interactively (e.g. in CI/docker)

```bash
curl -fsSL https://raw.githubusercontent.com/tmck-code/yet-another-statusline/main/ops/install.sh | YAS_NO_TTY=1 bash
# install with specific python version e.g. 3.15
curl -fsSL https://raw.githubusercontent.com/tmck-code/yet-another-statusline/main/ops/install.sh | YAS_NO_TTY=1 YAS_PYTHON=3.15 bash
```

### Upgrading — the `yas/` layout move

Everything YAS writes except `yas.toml` now lives under a single
`$CLAUDE_CONFIG_DIR/yas/` subtree (`yas/cache/` and `yas/state/`). The migration
runs automatically — eagerly when you re-run `ops/install.sh`, lazily on the
first render otherwise — and is a one-off; afterwards the check costs one
`stat()`.

Day-total token counts and the last-prompt handshake are **moved** and survive
the upgrade. Rate-limit history, render timings, the transcript parse cache and
`mon`'s per-session payloads are **regenerated rather than moved**, so expect a
brief cold start after the first upgrade: the `t/m` rate and sparkline, the
render-time figure and `mon`'s session list start out empty and refill within
one render tick to about five minutes, depending on the item.

### Reconfigure later — `/yas:config`

Run `/yas:config` any time to re-run the wizard against the already-installed
plugin — switch theme/glyph mode, toggle labels, change the soft limit, or move
to Python **3.15**. It re-wires `settings.json` without re-registering the
marketplace or reinstalling the plugin.

## Demo

A dummy session to demonstrate the layout:

<img width="3084" height="1250" alt="yas-0 2 5" src="https://github.com/user-attachments/assets/94d318c7-d7b4-4ad0-a06c-90f303d7f9a7" />

## Widths

The statusline also renders differently according to available width

| mode | width | screenshot |
|------|-------|------------|
| "medium" | <=80 pixels | <img width="839" height="122" alt="image" src="https://github.com/user-attachments/assets/56519acc-a65c-446a-a938-5a14f093c817" /> |
| "narrow" | <=55 pixels | <img width="537" height="120" alt="image" src="https://github.com/user-attachments/assets/7254cbb7-ea37-4f41-8adc-506cf6b48033" /> |

---

## Configuration

Every configurable knob resolves through one fixed precedence chain (highest wins):

```
CLI flag  →  canonical YAS_* env var  →  legacy-alias env var  →  yas.toml  →  built-in default
```

The first source in that chain that is **present and valid** wins; an absent or
invalid source falls through to the next (an empty-string env var counts as
absent). Canonical `YAS_*` env vars always win over their deprecated legacy
aliases when both are set — the aliases keep working but are deprecated.

### Knobs

| Knob | Env var | Legacy alias | `yas.toml` key | Default |
|------|---------|--------------|----------------|---------|
| `max_width` | `YAS_MAX_WIDTH` | — | `[layout].max_width` | `140` |
| `full_width` | `YAS_FULL_WIDTH` | — | `[layout].full_width` | `false` |
| `soft_limit` | `YAS_SOFT_LIMIT` | — | `[tokens].soft_limit` | `150000` |
| `token_window` | `YAS_TOKEN_WINDOW` | `STATUSLINE_TOKEN_WINDOW` | `[tokens].token_window` | `60` |
| `theme` | `YAS_THEME` (also `--theme` CLI) | `CLAUDE_STATUSLINE_THEME` | `[appearance].theme` | `claude-dark` |
| `bg_shift` | `YAS_BG_SHIFT` (also `--bg-shift` CLI) | — | `[appearance].bg_shift` | `warm` |
| `glyph_mode` | `YAS_GLYPH_MODE` (also `--glyph-mode` CLI) | — | `[appearance.glyphs].mode` | `nerdfont` |
| `single_width` | `YAS_GLYPH_SINGLE_WIDTH` (also `--glyph-single-width` CLI) | — | `[appearance.glyphs].single_width` | `false` |
| `show_icons` | `YAS_SHOW_ICONS` | — | `[appearance.glyphs].show_icons` | `true` |
| `context_state` | `YAS_CONTEXT_STATE` | — | `[context].state` | `false` |
| `context_labels` | `YAS_CONTEXT_LABELS` | — | `[context].labels` | `Smart,Coasting,Foggy,Cooked,Dumb` |
| `context_thresholds` | `YAS_CONTEXT_THRESHOLDS` | — | `[context].thresholds` | `25,50,70,90` |
| `show_render_time` | `YAS_SHOW_RENDER_TIME` | — | `[layout].show_render_time` | `false` |
| `show_git_status` | `YAS_SHOW_GIT_STATUS` | — | `[layout].show_git_status` | `true` |
| `show_tool_uses` | `YAS_SHOW_TOOL_USES` | — | `[layout].show_tool_uses` | `false` |
| `show_tokens_over_time` | `YAS_SHOW_TOKENS_OVER_TIME` | — | `[layout].show_tokens_over_time` | `false` |
| `labels` | `YAS_LABELS` | — | `[layout].labels` | `false` |
| `justify` | `YAS_JUSTIFY` | — | `[layout].justify` | `false` |
| `show_day_stats` | `YAS_SHOW_DAY_STATS` | — | `[tokens].show_day_stats` | `true` |
| `openspec_scan_depth` | `YAS_OPENSPEC_SCAN_DEPTH` | — | `[openspec].scan_depth` | `1` |

#### Valid values

- **`theme`** — 15 built-in themes; unknown or unset falls back to `claude-dark`:
  - **Dark:** `claude-dark`, `catppuccin-mocha`, `dracula`, `gruvbox-dark`, `nord`, `one-dark`, `solarized-dark`, `tokyo-night`, `palenight`
  - **Light:** `claude-light`, `catppuccin-latte`, `dracula-light`, `gruvbox-light`, `one-light`, `solarized-light`
- **`bg_shift`** — `warm` or `cool`.
- **`glyph_mode`** — all four modes preserve column geometry; an unknown value falls back to `nerdfont`:
  - `nerdfont` — default; full fidelity, needs a Nerd Font.
  - `ascii` — every non-ASCII glyph → width-1 ASCII; maximum compatibility.
  - `unicode` — only Nerd Font PUA icons → non-PUA Unicode; keeps box/block/arrow glyphs.
  - `github` — GitHub-paste-safe: folds every glyph a browser renders double-wide (the box-drawing frame, block/sparkline ramp, and EAW-ambiguous punctuation/icons) to a width-1, EAW-narrow/ASCII stand-in, so a render stays column-aligned when pasted into a GitHub markdown code block.

#### Behaviour notes

- **`single_width`** — orthogonal boolean that folds double-width dynamic content (wide emoji, CJK in branch names/paths) to width-1; combinable with any `glyph_mode`. The statusline's own glyphs are already width-1, so column geometry is preserved.
- **`show_icons`** — when `false`, drops essentially every icon/glyph the statusline draws, including the top-left home/folder glyph. The exceptions — glyphs that still render — are the task-plan checkboxes, the subagent status markers, and the box/border and workflow structural glyphs (frame, sparkline blocks, separators, row markers). Text and numbers still render; only the glyph beside each is omitted, and column/border alignment is preserved. `true` by default, preserving current behaviour.
- **`full_width`** — when `true`, makes the box fill the terminal and ignore `max_width`.
- **`show_render_time`** — when `true`, annotates the bottom-right border with the previous run's wall-clock render time (e.g. `…47.2ms──╯`). Off by default; each run shows the prior run's timing, so it is blank on a session's first render.
- **`show_git_status`** — when `false`, skips `git status` entirely and shows no modified/untracked/deleted/renamed counts next to the branch (the branch name still shows). On by default. When on, counts are cached for 5 s per repo, shared across sessions, and invalidated early when `.git/index`, `HEAD` or the branch ref changes.
- **`show_tool_uses`** — when `true`, adds a row (wide layout only) under the tokens/cost band, listing per-tool `tool_use` counts.
- **`show_tokens_over_time`** — when `true`, adds a full-width "tokens over time" row (wide layout only) under the tokens/cost band, showing the `t/m` rate and live sparkline. The trailing column of the tokens/cost row always shows skills + plugins; the sparkline is opt-in via this row.
- **`labels`** — when `true`, paints small superscript field captions into the border/separator rows (wide layout only). **Note:** this is a different knob from `[context].labels`, which is the five-word state list — see [Context state word](#context-state-word). The two share a key name but live in different sections and take different types.
- **`justify`** — when `true`, aligns fields into columns instead of packing them left (wide layout only).
- **`show_day_stats`** — when `true` (the default), shows today's cumulative token and cost totals alongside the session's, as `session/day` pairs. **Note:** this key lives under **`[tokens]`**, not `[layout]`, unlike the other display toggles.
- **`openspec_scan_depth`** — how many repo-levels below `cwd` the OpenSpec downward scan descends looking for nested `openspec/` roots (monorepo-of-repos layout). `1` (the default) finds a repo directly below `cwd`; `2` also finds one nested a level deeper; `0` disables the downward scan entirely (only an `openspec/` found by walking *upward* from `cwd` is used). Unlike the other numeric knobs, `0` is a legal value here.
- **CLI flags** — `--theme NAME` / `--bg-shift DIR` also accept the `--theme=NAME` / `--bg-shift=DIR` form. Pass them in the `statusLine.command` of your `~/.claude/settings.json`.
- **Legacy theme file** — `~/.claude/statusline-theme` is **no longer read**. If you re-run the installer while the file is non-empty and `yas.toml` does not already set a theme, the installer folds its value into `yas.toml` once, and the migration then deletes the file. Otherwise set the theme by hand:

  ```toml
  [appearance]
  theme = "claude-dark"
  ```

### Context state word

`context_state` adds a morphing word to the context line that names how full the
context window is — `Smart → Coasting → Foggy → Cooked → Dumb` — so you can read
the state at a glance instead of doing percentage math. It is **off by default**;
enable it with `YAS_CONTEXT_STATE=1` or `[context].state = true`.

The word is tinted with the same threshold colour as the context bar and sits
just before it; in a narrow box it sheds first (the bar and percentage stay).

- `context_labels` — exactly 5 comma-separated words (`Smart,Coasting,Foggy,Cooked,Dumb` by default).
- `context_thresholds` — exactly 4 strictly-ascending integers in `1..99` (`25,50,70,90` by default), the start percentage of bands 2–5.

The percentage driving the word is YAS's **soft-limit fill ratio** (the same
basis as the context bar), so the word and the bar always agree — the word turns
`Dumb` exactly as the bar fills toward the compaction `soft_limit`.

> Credit: the state-word idea and its default labels/thresholds are ported from
> [**Dumbometer**](https://github.com/MaximoCorrea1/dumbometer) by Maximo Correa
> Rosas (MIT). See [`NOTICE`](NOTICE). Dumbometer maps the word to the *full
> context window*; YAS maps it to the soft-limit fill ratio for bar consistency.

### `yas.toml`

`yas.toml` lives in `CLAUDE_CONFIG_DIR` (defaults to `~/.claude/`). It is **not**
auto-created — its absence simply means all-defaults — and `/yas:init` never
writes it. See [`yas.example.toml`](yas.example.toml) for a fully-commented
template; copy it to `~/.claude/yas.toml` and uncomment what you want.

```toml
[layout]
max_width = 140

[tokens]
soft_limit = 150000
token_window = 60

[appearance]
theme = "claude-dark"
bg_shift = "warm"

[appearance.glyphs]
mode = "nerdfont"
single_width = false
show_icons = true

[context]
state = false
labels = ["Smart", "Coasting", "Foggy", "Cooked", "Dumb"]
thresholds = [25, 50, 70, 90]

[openspec]
scan_depth = 1

[shell_commands]
enabled = true
style = "badge"          # "badge", "list" or "agents"
position = "right"       # "right" or "below"
command_mode = "chain"   # "chain" or "current"
max_items = 5
max_command_width = 40
elapsed = { enabled = true }
cpu     = { enabled = true, mode = "current", warn_percent = 80.0 }  # mode: or "average"
memory  = { enabled = true, warn_mb = 1024.0 }
```

`[shell_commands]` controls how running Bash-tool commands (foreground and
background) are attributed to agents.

In every non-`agents` layout (that is, whenever `style` is `"badge"` or
`"list"`, or the section is disabled) the regular agent section always draws a
synthetic **main** row first. It shows main's current live child command
(`Bash[…] +N`), `thinking`, `waiting`, or its current tool call (each with a leading status icon),
plus the `cpu` / `mem` / `time` columns, the context-window token count, a
timer, and main's own self-scoped lines read/changed pair. Main's commands
therefore move onto that row, and the standalone badge/list/side section is
**suppressed**. The main row is drawn even when main is idle and when there are
no subagents (a main-only section is the result). The `[shell_commands]` keys
are still parsed, and `style = "agents"` still uses them as described below.

- `style` picks the agent-row presentation: `"badge"` and `"list"` both use the
  regular section described above (their historical standalone badge/list
  rendering is no longer drawn); `"agents"` folds the commands into an
  agents-style section instead: one row per agent, main first, with the current
  activity (`Bash[…]`, `thinking` or `waiting`, each with a leading status icon) and `cpu` / `mem` / `time`
  columns before it, with the status text always in the log column (last), never in the description. The separate shell commands
  section is not drawn in this mode and `position` is ignored. The per-agent
  preview always follows the live child process (the individual command
  currently running), so an `&&` / `;` / `|` chain is never shown whole; when no
  child process remains it falls back to the first command in the chain.
  A non-Bash tool call (`Read`, `Write`, `Edit`, `Grep`, `Glob`, …) is shown as
  the row's activity even while the agent still owns a background Bash process;
  that process keeps driving `cpu` / `mem` / `time`. This applies to the
  synthetic main row too, which now shows its current tool call rather than
  only Bash. `thinking` and `waiting` are likewise not masked by an
  owned process.
  `command_mode` does not apply to agent-row previews. A leading
  `cd <path> &&` / `;` segment is dropped when a later command is displayed.
  Number columns are right-aligned, 2 spaces apart.
- `position`, `max_items`, `max_command_width` and `command_mode` remain
  accepted for configuration compatibility. In the current statusline the
  standalone badge/list/side rendering they used to control is suppressed in
  favour of the main row (and `position` is ignored in `agents` mode), so they
  no longer change the rendered section.
- In `agents` mode the synthetic **main** row is always first, even with no
  subagents. A command owned by an agent appears once on that agent's row;
  commands that cannot be attributed stay on main. Several commands under one
  owner are aggregated (CPU and memory summed, elapsed = longest) and the
  preview gains `+N`. An agent with no running command but a thinking
  transcript shows `0%`, `0M` and the time since thinking began. An agent that
  has finished its own work and is waiting on a live child shows `waiting`
  with `0%`, `0M` and a timer that starts when that child began; a main row is
  waiting when it has no command of its own and a top-level subagent is still
  running (unless main is actively thinking). With
  `labels = true`, `cpu`, `mem` and `time` labels are drawn over the columns.
  The existing minimum-width fallback drops the columns when they would leave
  a row too narrow.
- `command_mode = "current"` shows the busiest live process inside each Bash
  tool call (for example `cargo test` rather than the whole `gate.sh … | tail
  …; grep …` chain) in the badge and list. The cpu/memory/time columns then
  describe that process and its subprocesses. The default (`"chain"`) keeps the
  full command text for badge/list. Agent rows always show the individual live
  command, independent of `command_mode`. Shell builtins (`cd`, `export`,
  assignments) have already exited and are never shown; if no child process
  remains, the first command in the chain is used.
- `elapsed`, `cpu` and `memory` are groups. Each can be an inline table, a
  `[shell_commands.cpu]` sub-table, or a bool shorthand (`cpu = false` hides
  CPU and keeps the other keys at their defaults; `cpu = true` means defaults).
  Missing keys take their defaults.
- `cpu.mode = "current"` shows CPU used since the previous refresh divided by
  wall time. The first refresh (and a refresh after a PID is reused) has no
  previous sample, so the value is blank rather than a lifetime average.
  `"average"` always shows total CPU time divided by time since the command
  started.
- CPU at or above `cpu.warn_percent`, and memory at or above `memory.warn_mb`,
  are drawn in the warn colour.
- An invalid value falls back to its default like every other knob and is
  reported with its dotted name (for example `shell_commands.cpu.mode`).

Per-subagent resource usage is set in the `[agents]` table:

```toml
[agents]
resource_usage = { enabled = true, cpu = true, memory = true, elapsed = true }
```

- A running Bash process that belongs to a subagent is shown on that subagent's
  row instead of in the shell commands section: CPU and memory summed over its
  processes, and the longest elapsed time, right-aligned in columns shared by all
  subagent rows (rows without a process stay blank). With `labels = true`, `cpu`,
  `mem` and `time` labels are drawn over them. The log column shrinks first.
- A process belongs to a subagent when its command text equals a Bash call of that
  subagent that has no result yet, or was run in the background. If several owners
  have the same command, the call closest to the process start wins; two owners
  whose calls are within 1 s of each other are indistinguishable, so the command
  stays in the shell commands section. The section shows only main-thread commands
  and is hidden when none remain.
- `resource_usage = false` turns it off (processes stay in the shell commands
  section, and agent rows keep their Bash call instead of showing a thinking
  state); `true` means all defaults. Each inner key is a bool; a bad value falls
  back to its default and is reported as e.g. `agents.resource_usage.cpu`.
- `tree_max_height` (integer > 0, default 7) is the most rows the agent section
  shows, counting the main row. Whole parent+children groups are dropped, oldest
  first, to fit. A bad value falls back to the default and is reported as
  `agents.tree_max_height`; unknown `[agents]` keys are reported as `agents.<key>`.
- `finished_linger_seconds` (number > 0, default 30) is how long a finished
  subagent stays in the agent tree after it ends. It is a maximum: rows can still
  be dropped sooner to fit `tree_max_height`. A bad value falls back to the default
  and is reported as `agents.finished_linger_seconds`.
- Number formats and warn colours come from `[shell_commands]`
  (`cpu.warn_percent`, `memory.warn_mb`).
- On narrow layouts the columns are omitted when the subagent row would drop below
  its minimum width.
- With `[shell_commands] style = "agents"`, the same columns are shown on every
  agent row (main included), thinking agents show `0%` / `0M` plus a thinking
  timer, and waiting agents show `0%` / `0M` plus a timer started when their last
  live child began; see the shell commands section above.

> **`yas.toml` requires Python 3.11+** — it is parsed with the stdlib `tomllib`.
> On Python 3.10 the file is silently skipped; **environment variables work on
> every Python version**.

Bad config never crashes the statusline. A malformed `yas.toml` is ignored
wholesale, and a single bad / out-of-range / wrong-type value drops only that
one knob back to its default. When any `yas.toml` value is rejected, a compact
warning row — `⚠ yas.toml: N values ignored (...)` — appears at the bottom of
the box listing the rejected knob names. Detailed per-value reasons go to stderr
only when `YAS_DEBUG` is set.

### Per-model `soft_limit` overrides

Beyond the global `[tokens].soft_limit`, you can declare per-model overrides as
an inline array under `[tokens]`:

```toml
[tokens]
model = [
    { match = "opus",         soft_limit = 200000 },   # the whole Opus family
    { match = "opus-4-8[1m]", soft_limit = 1000000 },  # 1M-context variant (longer match wins)
]
```

- `match` is a **case-insensitive plain substring** (no glob/regex), tested
  against the model's id and display name.
- When multiple entries match, the **longest** `match` wins; ties break by array
  order (first wins). If no entry matches, the global `soft_limit` is used. So to
  single out a variant from its family, give the variant the **longer, more
  specific** `match` (above, `opus-4-8[1m]` outranks `opus` for the 1M model).
- **A matching per-model override beats the global `soft_limit` from _any_
  source — including the `YAS_SOFT_LIMIT` environment variable.** This is the
  one documented exception to the "env beats `yas.toml`" rule: specificity beats
  source precedence (there is intentionally no per-model env var). It lets you
  raise the compaction-risk threshold for a 1M-context model variant distinctly
  from the rest of its family.

### Other environment variables

| var | default | description |
|-----|---------|-------------|
| `CLAUDE_CONFIG_DIR` | `~/.claude` | base dir for `yas.toml` and the `yas/` state/cache subtree (logs, width file, session payloads) |
| `YAS_DEBUG` | _(unset)_ | when set, prints detailed per-value config-rejection reasons to stderr |
| `COLUMNS` | _(unset)_ | terminal-width fallback when tmux / width-file detection fail |

### Terminal width

Width is detected by the first source that returns a positive value:

1. `tmux display-message -p '#{pane_width}'`
2. `~/.claude/yas/state/signals/terminal-width` file (written by `ops/alacritty.py`, which honours `CLAUDE_CONFIG_DIR`)
3. `COLUMNS` env var
4. `shutil.get_terminal_size()` / `/dev/tty` ioctl

---

## Uninstalling

Remove the statusline config and uninstall the plugin in one step:

```bash
curl -fsSL https://raw.githubusercontent.com/tmck-code/yet-another-statusline/main/ops/install.sh | bash -s -- --uninstall --full
```

Or uninstall manually:

```bash
claude -p "/yas:uninstall"
claude plugin uninstall yas@yet-another-statusline
```

`claude plugin uninstall` only deletes the plugin cache — it leaves `statusLine.command`
in `~/.claude/settings.json` pointing at the now-missing script, so the statusline keeps
trying to run. Run the uninstall script (or `/yas:uninstall`) **first** to remove that
config, then uninstall the plugin. Reload Claude Code afterwards.

---

## Commands

```bash
make test            # run pytest suite
make demo            # animated demo at current terminal width
make statusline/test # same as demo — use during development
make demo/img        # render snapshots into demo/
make demo/png-docker # PNG of one scenario via Docker: DEMO_ONLY=<scenario> make demo/png-docker
make mon/run         # launch multi-session monitor TUI
```

## Contributing

Enable the git pre-commit hooks (runs `ruff` / `mypy` / `pytest` on staged Python before each commit):

```bash
make hooks
```

### Installing via git clone

Edits to the checkout take effect immediately — no reinstall step.

```bash
git clone https://github.com/tmck-code/yet-another-statusline
cd yet-another-statusline
```

Wire `statusLine.command` in `~/.claude/settings.json` to point at the checkout:
```json
"statusLine": {
  "async": true,
  "command": "python3 \"/path/to/yet-another-statusline/claude/statusline_command.py\"",
  "type": "command"
}
```

> **Note:** if you also have the plugin installed, `claude plugin install` will overwrite
> `statusLine.command` back to the plugin cache path. Either uninstall the plugin or bump
> the version in `.claude-plugin/plugin.json` before reinstalling to keep your local path.

For accurate turn-scoped subagent display, also wire the `UserPromptSubmit` hook
(`hooks/yas-prompt-hook.py`) so per-session prompt timestamps are recorded:
```json
"hooks": {
  "UserPromptSubmit": [
    { "matcher": "", "hooks": [
      { "type": "command", "command": "python3 \"/path/to/yet-another-statusline/hooks/yas-prompt-hook.py\"" }
    ] }
  ]
}
```

> The `curl … | bash` installer wires this hook for you (upserted idempotently —
> foreign hooks preserved, stale paths rewritten on upgrade — and removed on
> uninstall); it is only a manual step for a git-clone install. Without it, the
> statusline falls back to a time-window heuristic for which subagents to show.


This prompts before setting `core.hooksPath`. CI runs the same checks on every push, so the hook is fast local feedback rather than the gate.


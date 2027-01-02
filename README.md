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

### Bleeding edge — the `dev` branch

`dev` is the integration branch: changes land there first and are promoted to
`main` once they have had some real-world use. Install it with:

```bash
curl -fsSL https://raw.githubusercontent.com/tmck-code/yet-another-statusline/dev/ops/install.sh | bash -s -- --dev
```

Or manually:

```bash
claude plugin marketplace add tmck-code/yet-another-statusline#dev
claude plugin install yas@yet-another-statusline
claude -p "/yas:init"
```

The installer pins the marketplace to the selected ref, so re-running the
normal `main` one-liner switches an existing install back to the stable branch.
`YAS_REF=<branch-or-tag>` is equivalent to `--dev` for scripted installs.

### Upgrading — the `yas/` layout move

Everything YAS writes except `yas.toml` now lives under a single
`$CLAUDE_CONFIG_DIR/yas/` subtree (`yas/cache/` and `yas/state/`). The migration
runs automatically — eagerly when you re-run `ops/install.sh`, lazily on the
first render otherwise — and is a one-off; afterwards the check costs one
small file read.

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
| `full_width` | `YAS_FULL_WIDTH` | — | `[layout].full_width` | `true` |
| `soft_limit` | `YAS_SOFT_LIMIT` | — | `[tokens].soft_limit` | `150000` |
| `token_window` | `YAS_TOKEN_WINDOW` | `STATUSLINE_TOKEN_WINDOW` | `[tokens].token_window` | `60` |
| `theme` | `YAS_THEME` (also `--theme` CLI) | `CLAUDE_STATUSLINE_THEME` | `[appearance].theme` | `claude-dark` |
| `bg_shift` | `YAS_BG_SHIFT` (also `--bg-shift` CLI) | — | `[appearance].bg_shift` | `warm` |
| `glyph_mode` | `YAS_GLYPH_MODE` (also `--glyph-mode` CLI) | — | `[appearance.glyphs].mode` | `nerdfont` |
| `single_width` | `YAS_GLYPH_SINGLE_WIDTH` (also `--glyph-single-width` CLI) | — | `[appearance.glyphs].single_width` | `false` |
| `show_icons` | `YAS_SHOW_ICONS` | — | `[appearance.glyphs].show_icons` | `true` |
| `context_state` | `YAS_CONTEXT_STATE` | — | `[context].state` | `false` |
| `context_labels` | `YAS_CONTEXT_LABELS` | — | `[context].labels` | `Smart,Coasting,Foggy,Cooked,Dumb` |
| `context_thresholds` | `YAS_CONTEXT_THRESHOLDS` | — | `[context].thresholds` | unset (see [Context markers](#context-state-word)) |
| `show_render_time` | `YAS_SHOW_RENDER_TIME` | — | `[layout].show_render_time` | `false` |
| `show_git_status` | `YAS_SHOW_GIT_STATUS` | — | `[layout].show_git_status` | `true` |
| `show_cost` | `YAS_SHOW_COST` | — | `[layout].show_cost` | `"auto"` |
| `context_bar_max_width` | `YAS_CONTEXT_BAR_MAX_WIDTH` | — | `[layout].context_bar_max_width` | `60` |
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

- **`single_width`** — orthogonal boolean that replaces emoji (U+1F300–U+1FAFF) in dynamic content with `·` plus a space, so column geometry is preserved; combinable with any `glyph_mode`. CJK and other wide characters are kept and counted as 2 columns.
- **`show_icons`** — when `false`, drops essentially every icon/glyph the statusline draws, including the top-left home/folder glyph. The exceptions — glyphs that still render — are the task-plan checkboxes, the subagent status markers, and the box/border and workflow structural glyphs (frame, sparkline blocks, separators, row markers). Text and numbers still render; only the glyph beside each is omitted, and column/border alignment is preserved. `true` by default, preserving current behaviour.
- **`full_width`** — when `true` (the default), makes the box fill the terminal and ignore `max_width`. Set it to `false` for `max_width` to take effect.
- **`show_render_time`** — when `true`, annotates the bottom-right border with the previous run's wall-clock render time (e.g. `…47.2ms──╯`). Off by default (the duration is stored either way); each run shows the prior run's timing, so it is blank on a session's first render.
- **`show_git_status`** — when `false`, skips `git status` entirely and shows no modified/untracked/deleted/renamed counts next to the branch (the branch name still shows). On by default. When on, counts are cached for 5 s per repo, shared across sessions, and invalidated early when `.git/index`, `HEAD` or the branch ref changes.
- **`show_cost`** — `"auto"` (the default), `true` or `false`. Controls the cost cell on the first row (wide layout only). `"auto"` shows cost only when Claude Code's input has no `rate_limits`. Values simulated by the `[rate_limits]` config do not count. Cost is the first cell dropped from the first row when space is short, so `true` does not guarantee that it is visible. There is no CLI flag.
- **`context_bar_max_width`** — the widest the context bar may be, in cells (every layout). The default is `60`. Values under `15` act as `15`. In the wide layout the bar is on the second row, and takes free width up to this value before the skills + plugins cell gets more than its minimum. Width that no cell uses stays blank at the right of the row. There is no CLI flag.
- **`show_tool_uses`** — when `true`, adds a row (wide layout only) under the context row, listing per-tool `tool_use` counts.
- **`show_tokens_over_time`** — when `true`, adds a full-width "tokens over time" row (wide layout only) under the context row, showing the `t/m` rate and live sparkline. This setting alone controls the row.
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

`context_state` adds a morphing word to the context bar that names how full the
context window is — `Smart → Coasting → Foggy → Cooked → Dumb` — so you can read
the state at a glance instead of doing percentage math. It is **off by default**;
enable it with `YAS_CONTEXT_STATE=1` or `[context].state = true`.

The context bar holds its own text, and is the same in every layout. The token count and the
percentage are normally at its right end (see below). The bar's full length is the auto-compact
window. A window larger than the context window is reduced to the context
window. You set it with `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, the
`modelSettings.<id>.autoCompactWindow` setting or the `autoCompactWindow`
setting, checked in that order. The percentage uses the same value.

If you set none (or `auto`), the length is the context window, up to 400K. For a
model with a larger window, the length is the window that Claude Code reports
through `used_percentage`, worked out from that percentage and the token count.
It is 400K until usage is high enough to tell: a window other than 400K is used
from a minimum percentage: 5% for the full window, and more for a window in between
(12% for 450K). Without
`used_percentage` it is 400K, or the full window once the token count is clearly
past 400K.

A thin vertical marker is drawn at each of four token counts:

- half of `soft_limit`
- `soft_limit`
- 50% of the bar's full length
- 75% of the bar's full length

The four counts are used in ascending order. The band colours and the state word
change at the same counts, compared with the used tokens. Two examples with a
`soft_limit` of 150,000:

| Bar length | Markers |
|---|---|
| 200K | 75K, 100K, 150K |
| 400K | 75K, 150K, 200K, 300K |
| 1M | 75K, 150K, 500K, 750K |

When two counts are equal, one marker is drawn and the word between them is
never shown. In the 200K example, 150K occurs twice and `Cooked` is skipped.
The markers are drawn even when `context_state` is off; that option controls the
word only.

The fill advances in eighths of a cell: the cell at the leading edge is drawn as
a partial block. A cell that holds text cannot be partial, so it is filled once
the fill reaches half of it.

Markers win over text: no text is drawn on a marker's cell.

- The token count and percentage are at the right end. If they would cover a
  marker there, the percentage is dropped.
- If the token count alone would still cover a marker, it moves left, into the
  right-most space between markers (or between a marker and a bar end) that fits
  it, leaving one cell free at the bar's ends.
- The token count is always drawn. Only when no space fits it, on a very short
  bar, is it drawn at the right end over a marker, which is then not visible.
- The state word is drawn inside the bar, as near as possible to the current
  state's marker (the first state starts at the left): usually just after it. It
  leaves a blank beside the token count. If no space fits it, it is not drawn.

- `context_labels` — exactly 5 comma-separated words (`Smart,Coasting,Foggy,Cooked,Dumb` by default).
- `context_thresholds` — optional. It replaces the four counts above with your own: exactly 4 strictly-ascending positive integers, in tokens, for example `75000,100000,150000,180000`. These are the start of states 2–5.

Older versions read `context_thresholds` as percentages of `soft_limit`. A list
in which every value is 99 or less is now ignored, and counted in the
`⚠ yas.toml: N values ignored` row. The installer converts such a list in
`yas.toml` to token counts, using the global `[tokens].soft_limit` (150,000 if
unset). It does not convert `YAS_CONTEXT_THRESHOLDS`.

> Credit: the state-word idea and its default labels/thresholds are ported from
> [**Dumbometer**](https://github.com/MaximoCorrea1/dumbometer) by Maximo Correa
> Rosas (MIT). See [`NOTICE`](NOTICE). Dumbometer maps the word to the *full
> context window*; YAS changes it at the token counts listed above.

### `yas.toml`

`yas.toml` lives in `CLAUDE_CONFIG_DIR` (defaults to `~/.claude/`). It is **not**
auto-created — its absence simply means all-defaults — and `/yas:init` never
writes it. See [`yas.example.toml`](yas.example.toml) for a fully-commented
template; copy it to `~/.claude/yas.toml` and uncomment what you want.

```toml
[layout]
full_width = false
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
# thresholds = [75000, 100000, 150000, 180000]

[openspec]
scan_depth = 1

[agents]
tree_max_height = 7
finished_display_seconds = 30
resource_usage = { cpu = "current", memory = "current", elapsed = "enabled" }
```

Running Bash-tool commands are always collected and shown in the agents tree.
There is no `[shell_commands]` table any more. A leftover `[shell_commands]`
table is reported as an ignored key, and `ops/install.sh` comments out removed
keys in an existing `yas.toml`.

The agent section always draws a synthetic **main** row first, even when main is
idle and there are no subagents. Each row shows the current activity (`Bash[...]`,
`thinking`, `waiting` or the current tool call, with a leading status icon), then
`cpu` / `mem` / `time` columns, right-aligned and 2 spaces apart. With
`labels = true`, `cpu`, `mem` and `time` labels are drawn over the columns. The
columns are dropped when they would leave a row too narrow.

- `tree_max_height` (integer > 0, default 7) is the most rows the agent section
  shows, counting the main row. Whole parent+children groups are dropped, oldest
  first, to fit. A bad value falls back to the default and is reported as
  `agents.tree_max_height`.
- `finished_display_seconds` (number > 0, default 30) is how many seconds a
  finished agent stays visible. It is a maximum: rows can still be dropped sooner
  to fit `tree_max_height`. A bad value falls back to the default and is reported
  as `agents.finished_display_seconds`.
- `resource_usage` sets the resource columns. It can be an inline table or an
  `[agents.resource_usage]` sub-table:
  - `cpu`: `"current"` (CPU used since the previous refresh divided by wall time;
    blank on the first refresh and after a PID is reused), `"average"` (total CPU
    time divided by time since start) or `"disabled"`.
  - `memory`: `"current"` or `"disabled"`.
  - `elapsed`: `"enabled"` or `"disabled"`.
  A bad value falls back to its default and is reported, for example as
  `agents.resource_usage.cpu`. The old bool forms (`resource_usage = false`,
  `cpu = true`) are rejected and reported.
- Warn colours are fixed: CPU at or above 80 % and memory at or above 1024 MB.
- A process belongs to a subagent when its command text equals a Bash call of that
  subagent that has no result yet, or was run in the background. If several owners
  have the same command, the call closest to the process start wins; two owners
  whose calls are within 1 s of each other are indistinguishable, so the process
  stays with main. Several commands under one owner are aggregated on its row
  (CPU and memory summed, elapsed = longest).
- A foreground command shows on its owner's row as `Bash[<live child>]`; `+N` counts
  the further foreground commands. The `+N` is always visible: a long command is
  cut inside the brackets (`Bash[cmd…] +N`).
- Each running background command gets its own line directly under its owner
  (main included), before the owner's child agents: that command's own cpu / mem /
  time, then `├╌ bg[<live child>]` (`└╌` on the owner's last visible line) in the
  command column, with a grey elbow. A long command is cut inside the brackets
  (`bg[cmd…]`). The agent column shows only the `│` bars of tree lines that
  continue to later agent rows. An owner with only background commands shows
  `waiting` on its row. Command
  lines count toward `tree_max_height` and are hidden before any agent row. They
  follow the agent rows' column dropping: where the command column is not shown, no
  command lines are shown either (the owner's totals stay).
- A command whose work runs elsewhere has unknown cpu and mem, because the client
  process's own numbers say nothing about the real work. That is any descendant of the
  shell that is `docker` / `podman` (`exec`, `run`, `compose`, `attach`, `start -a/-i`),
  `docker-compose`, `ssh` (any use except `-V` / `-h`) or `kubectl` (`exec`, `run`,
  `attach`). They show as `?` on its line or row, with no warn colour, and an agent
  row whose commands include one shows `?` for its cpu and mem totals. `time` is
  unaffected. A column disabled in `[agents.resource_usage]` stays hidden.
- An agent that finished its turn stays visible, as `waiting`, while it owns a running
  background command, and its `bg` lines stay under it.
- Activity text that is not a shell command (`waiting`, `thinking`, `Read[...]`,
  results, ...) is drawn brighter than shell-command text.
- Commands run under the session's own `claude` process are all shown. A session
  can also be served by a second `claude` process (for example after Claude Code
  parks it into a background daemon). That process is found through
  `<config dir>/sessions/<pid>.json` (matching session id, `jobId` or
  `parkedJobId`, and `procStart`). Its shells are shown only when the command
  text equals an in-flight Bash call of this session. Background commands end
  when their task notification arrives or a `TaskStop` / `KillShell` call names them.
- The preview always follows the live child process, never a whole `&&` / `;` / `|`
  chain. A leading `cd <path> &&` segment is dropped when a later command is shown.
- Unknown `[agents]` keys are reported as `agents.<key>`.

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
| `CLAUDE_CONFIG_DIR` | `~/.claude` | base dir for `yas.toml` and the `yas/` state/cache subtree (logs, width file, session payloads when `XDG_RUNTIME_DIR` is unusable; otherwise they are in `$XDG_RUNTIME_DIR/yas/sessions/`) |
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


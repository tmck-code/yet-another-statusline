"""Constants shared across the statusline package."""

from __future__ import annotations
import os
import re
from pathlib import Path


# Keep in sync with pyproject.toml's [project] version — pyproject isn't
# shipped with the runtime copy under ~/.claude, so the value lives here too.
VERSION    = '0.15.2'
# Bumped by any future on-disk relayout under yas/; stamped into
# state/version.json by yas.migrate so a future migration can detect and
# convert an older layout.
LAYOUT_SCHEMA_VERSION = 2

HOME       = Path(os.path.expanduser('~'))
CLAUDE_DIR = Path(os.environ.get('CLAUDE_CONFIG_DIR', str(HOME / '.claude')))

# --- YAS on-disk layout ---
# No module outside this one may import CLAUDE_DIR directly (i.e.
# `from yas.constants import CLAUDE_DIR`) — always go through the helpers
# below so a test's `monkeypatch.setattr(constants, 'CLAUDE_DIR', tmp)`
# reaches every path. None of these helpers may be evaluated at import time
# (including as a function default argument) — call them at use time only.


def yas_root() -> Path:
    """Root of the YAS on-disk layout under CLAUDE_DIR: yas/cache/,
    yas/state/, yas/state/runtime/,
    yas/state/signals/, yas/state/sessions/. `yas.toml` itself lives directly
    under CLAUDE_DIR and is deliberately excluded from this tree — it is
    user-authored config, not YAS-managed runtime/cache state."""
    return CLAUDE_DIR / 'yas'


def cache_dir() -> Path:
    return yas_root() / 'cache'


def state_dir() -> Path:
    return yas_root() / 'state'


def runtime_dir() -> Path:
    return state_dir() / 'runtime'


def signals_dir() -> Path:
    return state_dir() / 'signals'


def sessions_dir() -> Path:
    return state_dir() / 'sessions'


def version_file() -> Path:
    return state_dir() / 'version.json'


def config_path() -> Path:
    return CLAUDE_DIR / 'yas.toml'


def toml_cache_path() -> Path:
    return cache_dir() / 'config.toml.cache'


def transcript_cache_path(session_id: str) -> Path:
    return cache_dir() / f'transcripts.{session_id}.json'


def tokens_log() -> Path:
    return runtime_dir() / 'tokens.log'


def token_rate_log() -> Path:
    return runtime_dir() / 'token-rate.log'


def rate_limit_log() -> Path:
    """Per-session cumulative-token samples backing the [rate_limits] simulator.

    Distinct from token_rate_log(): that log is pruned after 300s (it only
    feeds the instantaneous t/m rate), while this one is pruned per-call
    against the caller-supplied retention (up to 7d for a seven_day bucket)."""
    return runtime_dir() / 'rate-limit.log'


def last_prompt_path() -> Path:
    return signals_dir() / 'last-prompt.json'


def terminal_width_path() -> Path:
    return signals_dir() / 'terminal-width'


def session_state_dir() -> Path:
    'RAM-backed $XDG_RUNTIME_DIR/yas/sessions when usable, else the on-disk sessions_dir().'
    runtime = os.environ.get('XDG_RUNTIME_DIR', '')
    if os.path.isabs(runtime) and os.path.isdir(runtime) and os.access(runtime, os.W_OK):
        return Path(runtime) / 'yas' / 'sessions'
    return sessions_dir()


def session_state_path(session_id: str) -> Path:
    return session_state_dir() / f'{session_id}.json'


def projects_dir() -> Path:
    return CLAUDE_DIR / 'projects'


def claude_sessions_dir() -> Path:
    'Claude Code\'s per-process session files: `<pid>.json`.'
    return CLAUDE_DIR / 'sessions'


def settings_path() -> Path:
    return CLAUDE_DIR / 'settings.json'


AUTO_COMPACT_WINDOW_ENV = 'CLAUDE_CODE_AUTO_COMPACT_WINDOW'
# What Claude Code's `auto` window is on a model whose context window is larger
# than this (since about v2.1.334).
AUTO_COMPACT_DEFAULT_WINDOW = 400_000
# Window sizes `auto` is assumed to come in, when worked out from `used_percentage`.
AUTO_COMPACT_WINDOW_STEP = 50_000
# How far, in percentage points, tokens / window may be from `used_percentage`
# for the default or the whole context window to count as fitting. 1 also covers a
# host that truncates or rounds up, so the pick does not change back and forth.
AUTO_COMPACT_PCT_TOLERANCE = 1.0
# The percentage from which the whole context window can be picked over the
# default. It is the common `auto` window on older Claude Code, so this is kept
# low; a true window of 750K-950K can be mistaken for it until about 30%.
AUTO_COMPACT_FULL_WINDOW_MIN_PCT = 5
# With no `used_percentage`, how far past the default window the token count must
# be before the whole context window is used instead.
AUTO_COMPACT_OVERFLOW_TOKENS = 20_000


MIN_WIDTH    = 40
DEFAULT_MAX_WIDTH    = 140
# Fill the terminal; `max_width` applies only when this is off.
DEFAULT_FULL_WIDTH   = True
# Repo-levels (not path segments) the OpenSpec downward scan descends below
# cwd before pruning. 1 (the historic hardcoded behavior) finds a nested
# openspec/ in a repo directly below cwd; 0 disables the downward scan
# entirely (only cwd's own upward-found openspec/ is considered). See
# yas.info.openspec for the repo-levels -> path-segments conversion.
DEFAULT_OPENSPEC_SCAN_DEPTH = 1
DEFAULT_SOFT_LIMIT   = 150_000
DEFAULT_TOKEN_WINDOW = 60.0
DEFAULT_THEME        = 'claude-dark'
DEFAULT_SHOW_DAY_STATS = True
# 'auto' shows the cost cell only when the raw payload carries no rate_limits.
DEFAULT_SHOW_COST: bool | str = 'auto'
DEFAULT_SHOW_TOOL_USES = False
DEFAULT_SHOW_GIT_STATUS = True
# Seconds a cached `git status` result is reused (shared across sessions).
GIT_STATUS_CACHE_TTL = 5.0
DEFAULT_SHOW_TOKENS_OVER_TIME = False
DEFAULT_JUSTIFY        = False
DEFAULT_LABELS         = False
# Context-state word (ported from Dumbometer, MIT). Opt-in: off by default so
# the context line's byte output is unchanged unless explicitly enabled.
DEFAULT_CONTEXT_STATE      = False
DEFAULT_CONTEXT_BAR_MAX_WIDTH = 60
# Threshold marker inside the wide context bar: a thin left-edge bar, so it is
# not mistaken for a cell divider.
GLYPH_CTX_MARKER = '\u258f'
# Leading-edge cell of the wide context bar, 1/8 to 7/8 of a cell (U+258F..U+2589).
# The 1/8 block is the marker's glyph: an edge is drawn in the band colour on the
# track, a marker in the theme's unfilled-marker colour (on the fill: black or white).
GLYPH_CTX_EIGHTHS = '\u258f\u258e\u258d\u258c\u258b\u258a\u2589'
DEFAULT_CONTEXT_LABELS:     tuple[str, ...] = ('Smart', 'Coasting', 'Foggy', 'Cooked', 'Dumb')
TRANSCRIPT_CACHE_VERSION   = 4
# Schema version of the per-subagent parse fold state; bump on any state shape change.
PARSE_FOLD_VERSION         = 5
# Schema version of the main-transcript in-flight Bash fold (`shellflight`); bump when which lines it reads changes.
SHELL_FLIGHT_FOLD_VERSION  = 1
TRANSCRIPT_CACHE_KEEP_SECONDS = 86400.0  # 24 h — comfortably beyond ABANDONED_HORIZON_SECONDS = 1800
TRANSCRIPT_CACHE_SUBKEY_MAX = 4          # max sub-keys retained per transcript per result kind
DEFAULT_TRANSCRIPT_CACHE   = True
# Hard cap on one statusline/hook process's lifetime. On Windows, Claude Code
# cancels a render by killing its bash.exe, not the process tree; the orphaned
# python then blocks in sys.stdin.read() for as long as the session holds the
# pipe open, so they pile up. A cold parse of a 39 MB transcript takes ~1.1 s,
# so 10 s never cuts off a real render. hooks/yas-prompt-hook.py duplicates it.
WATCHDOG_SECONDS           = 10.0
# Default per-component weights for the [rate_limits] simulator's usage sum
# (yas.tokens.RateLimitLog.usage_since). Mirror the public API's per-token
# PRICING ratios (https://platform.claude.com/docs/en/about-claude/pricing#model-pricing):
# a 5-minute cache write is 1.25x base input, a cache read is 0.1x, and
# output is uniformly 5x base input across every current model (Opus 5
# $5/$25, Sonnet 5 $2/$10, Haiku 4.5 $1/$5, Fable 5 $10/$50, Opus 4.1
# $15/$75) -- hence output=5.0 here, not 1.0. This is a borrowed assumption,
# NOT a documented fact: Anthropic does not publish how a Max subscription's
# 5h/7d rate-limit windows actually weight cache or output tokens, and a
# quota that counted raw tokens (rather than $ cost) would weight output at
# 1.0. Overridable per-key via [rate_limits.weights] in yas.toml; see
# yas.config.RateLimitWeights.
DEFAULT_RATE_LIMIT_WEIGHT_INPUT          = 1.0
DEFAULT_RATE_LIMIT_WEIGHT_CACHE_CREATION = 1.25
DEFAULT_RATE_LIMIT_WEIGHT_CACHE_READ     = 0.1
DEFAULT_RATE_LIMIT_WEIGHT_OUTPUT         = 5.0
NARROW_WIDTH = 55
MEDIUM_WIDTH = 80
# Box width at/above which the wide layout's workflow cohort pairs agents into
# two side-by-side columns (each ~half the inner width minus the 5-col divider).
# Below this the agents stack single-column. Set under DEFAULT_MAX_WIDTH=140 so
# the two-column layout is actually reachable in a default-config wide terminal.
TWO_COL_WF_WIDTH = 120
# The wide layout's checklist/subagents side-by-side split always renders the
# subagent side as a tree (parent/child rows with ├/└ branch prefixes), so
# the plan/task-list column is fixed at this width instead of the usual
# 45%-of-inner cap, giving the subagent tree the rest of a wide box instead
# of being starved by an even split. Still clamped to
# the 45%-of-inner ceiling on narrow terminals so it degrades to the old
# behavior when the box is too small to justify a fixed-width left column.
# 68 (down from an earlier 78) hands the subagent side ~10 more columns on
# typical wide boxes while still leaving the plan column readable. It is now a
# *ceiling* rather than a fixed size: the column is sized to the longest
# rendered plan line plus SUBAGENT_TREE_PLAN_PAD, so a short plan hands its
# slack to the subagent tree instead of rendering a band of trailing padding.
SUBAGENT_TREE_PLAN_WIDTH = 68
# Trailing pad, in cells, between the longest plan line and the column divider
# in the tree-mode side-by-side split. `zip_columns` already puts one space on
# each side of the `│`, so this is the extra breathing room on top of that.
SUBAGENT_TREE_PLAN_PAD = 1
# Floors of the wide-layout task list / agent section split (`_add_agent_sections`).
# The agent column needs TASKS_SIDE_AGENT_MIN_W to draw name, model, tokens, loc,
# cpu/mem/time and activity with a description of SUBAGENT_DESC_FLOOR columns.
# The task column needs TASKS_SIDE_PLAN_MIN_W for a legible subject after its
# timer, glyph and number. Below the sum (+7: borders, pads and divider) the task
# list is not drawn.
TASKS_SIDE_PLAN_MIN_W  = 28
TASKS_SIDE_AGENT_MIN_W = 100
TASKS_SIDE_MIN_WIDTH   = TASKS_SIDE_PLAN_MIN_W + TASKS_SIDE_AGENT_MIN_W + 7
# Narrow-tier plan + subagent side-by-side (build_narrow). Unlike the wide
# tier's tree-mode split, both columns use their *one-line* forms
# (task_row's non-compact per-item list, subagent_row's oneline collapse) —
# there is no room at 40-54 total columns for the twoline tree form.
#
# SUBAGENT_ONELINE_MIN_W: absolute floor for the subagent (right) column
# below which `Renderer.subagent_row`'s oneline form degrades to a double-
# ellipsis mess (the front cluster's own emergency `_middle_ellipsis` kicks
# in on top of the name/model fields already being crushed) rather than a
# single clean truncation. Measured empirically: rendering a one-subagent
# cohort (type 'Explore', model 'sonnet') at content widths 10-39 shows the
# front cluster garble below 26 ('Exp…s… · 1.00K') and settle into a single
# clean truncation at 26 ('Explore · s… · 1.00K'); the fully untruncated form
# ('Explore · sonnet · 1.00K') needs 30. 26 is picked as the floor — cohorts
# with longer type/model labels only need more, never less.
SUBAGENT_ONELINE_MIN_W = 26
# PLAN_ONELINE_MIN_W: floor for the plan (left) column below which the
# per-item checklist (`task_row(..., compact=False)`) still renders something
# legible (glyph + item number + a couple of subject characters + ellipsis)
# rather than being crushed to an empty subject. task_row degrades gracefully
# at any width (it never garbles like the subagent oneline form does), so
# this floor is a readability choice, not a hard failure boundary.
PLAN_ONELINE_MIN_W = 12
# Total `width` floor below which build_narrow's plan + subagent split falls
# back to stacking (plan above subagents) instead of side-by-side: the inner
# content area (width - 4) minus the 3-col ' │ ' divider must fit both
# column floors above. width - 4 - 3 >= PLAN_ONELINE_MIN_W +
# SUBAGENT_ONELINE_MIN_W => width >= 7 + 12 + 26 = 45.
NARROW_SIDE_BY_SIDE_MIN_WIDTH = PLAN_ONELINE_MIN_W + SUBAGENT_ONELINE_MIN_W + 7
# Cap, in columns, on each individually-distributed justify "extra" slot in
# the wide top row (path/elapsed/5h/7d/cache breathing room — see
# `build_wide`'s justify block). Below `Renderer.JUSTIFY_PAD_CAP=4`'s sibling
# for the tokens cell, this is the same idea applied one level up: without
# a cap, `total_slack` (which scales linearly with `width` once nothing is
# being shed — proven unbounded above width~150 by direct comparison against
# the pre-refactor renderer) turns into several UNCAPPED, individually-large
# blank runs scattered across the row, one per stat block, each growing
# without bound as the box widens. Capping every slot except the last funnels
# any slack beyond what these slots can absorb into a single trailing run
# (`last_extra`, ahead of the model pill) instead of multiple scattered ones.
# 8 is chosen so the per-section inner-gap-widening feature (separators
# widen up to a 3-char cap — 4 inner columns for the two-separator 5h
# section) still reaches its own cap before any outer padding is left over,
# while the residual outer padding this constant permits (well under 6 cols
# per side) stays below the width-gap audit's own gap-detection threshold.
TOPROW_JUSTIFY_OUTER_CAP = 8
# Wide row 2 (cell order: layout.WIDE_ROW2_ORDER): the context bar is at most
# `[layout].context_bar_max_width` cells and never under CONTEXT_BAR_MIN_W while
# another cell is shown (1 pad + 6 amount + 1 space + 6 percentage + 1 pad). The
# skills cell is clipped down to SKILLS_CELL_MIN_W (room for its label and a
# full name) before it is dropped.
CONTEXT_BAR_MIN_W = 15
SKILLS_CELL_MIN_W = 18

# Context-bar band colours: minimum WCAG contrast of a band against the unfilled
# track, and minimum OKLab distance between neighbouring bands.
BAND_TRACK_CONTRAST     = 1.5
BAND_NEIGHBOUR_DISTANCE = 0.08

# Minimum gap between the narrow tasks-header's left cluster (glyph + done/total)
# and its right-anchored active-task timer. The timer is flush to the content
# edge to use the otherwise-dead trailing space as a second anchor (mirroring the
# subagent rows' two-anchor read); this floor guarantees a readable separation
# and triggers the middle-ellipsis fallback before left + timer would collide.
TASK_HEADER_RIGHT_GAP_MIN = 2
_ANSI_RE   = re.compile(r'\x1b\[[0-9;]*m')

# Terminal control characters: C0 (0x00-0x08, 0x0b-0x1f), DEL (0x7f), and C1
# (0x80-0x9f). This range includes ESC (0x1b) and BEL (0x07) — the introducers
# and terminators for OSC/CSI sequences — so stripping it neutralizes OSC-52
# clipboard writes, OSC-0/2 title spoofs, and any other escape injection from
# untrusted input. TAB (0x09) and LF (0x0a) are deliberately preserved.
_CTRL_RE = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')


def _sanitize(s: str) -> str:
    """Strip terminal control characters from an untrusted, host-/repo-supplied
    string at capture time, before it can reach stdout. Printable text
    (including non-ASCII/CJK) passes through byte-for-byte unchanged."""
    return _CTRL_RE.sub('', s)

FIVE_HOUR_MINUTES        = 300
SEVEN_DAY_MINUTES        = 10080
FIVE_HOUR_WARMUP_MINUTES = 5
SEVEN_DAY_WARMUP_MINUTES = 30

CACHE_TTL_SECONDS    = 300
CACHE_TTL_1H_SECONDS = 3600


class BarChars:
    FILLED = '█'
    HEAVY  = '▆'
    EMPTY  = '░'


RESET   = '\033[0m'
BOLD    = '\033[1m'
FAINT   = '\033[2m'
ITALIC  = '\033[3m'
SGR_BG_FG_RGB = '\033[48;2;%d;%d;%dm\033[38;2;%d;%d;%dm'  # % (*bg_rgb, *fg_rgb)
ITALIC_OFF = '\033[23m'
BOLD_OFF   = '\033[22m'
STRIKE  = '\033[9m'   # SGR strikethrough on  (finished-subagent task description)
UNSTRIKE = '\033[29m'  # SGR strikethrough off

# Tools excluded from the per-tool tool_use counts row: todo/UI-plumbing tools,
# not "work". `Task` is deliberately NOT in this set — it represents a subagent
# delegation and is a meaningful main-column entry.
META_EXCLUDE_TOOLS = frozenset({'TodoWrite', 'ExitPlanMode', 'AskUserQuestion'})

# Plain-ASCII caption for the tool-counts separator. The label overlay applies
# superscript() at render time, so no raw superscript glyphs live in source.
TOOL_COUNTS_LABEL = 'tools main/sub'
LINES_LABEL = 'loc read/write'

CLR_GREY_DIM   = '\033[38;5;244m'
CLR_GREY_DARK  = '\033[38;5;238m'
CLR_BORDER_OFF = '\033[38;5;242m'
CLR_SKY_BLUE   = '\033[38;5;75m'
CLR_GREEN_OK   = '\033[38;5;114m'
CLR_GREEN_DIM  = '\033[38;5;77m'
CLR_GREEN_BRT  = '\033[38;5;46m'
CLR_PURPLE     = '\033[38;5;183m'
CLR_GOLD       = '\033[38;5;222m'
CLR_YELLOW     = '\033[38;5;226m'
CLR_YELLOW_BRT = '\033[38;5;11m'
CLR_CYAN       = '\033[38;5;116m'
CLR_CYAN_DIM   = '\033[38;5;244m'
CLR_CYAN_DAY   = '\033[38;5;109m'
CLR_CYAN_DAY_DIM = '\033[38;5;240m'
CLR_CYAN_ICON  = '\033[38;5;117m'
CLR_PINK       = '\033[38;5;210m'
CLR_PEACH      = '\033[38;5;216m'
CLR_WHITE_BRT  = '\033[38;5;15m'
CLR_WARN       = '\033[38;5;214m'
CLR_ALERT      = '\033[38;5;167m'
CLR_ROSE       = '\033[38;5;211m'
CLR_TEAL_VIOLET = '\033[38;5;80m'

# Nerd Font Private Use Area glyphs. Encoded as escapes so Edit, diff, and
# chat round-trips never lose the bytes. Render only in a Nerd-Font-capable
# terminal.
ICON_COST           = '\uefc8' # nf-md currency-usd (cost row)
GLYPH_BURN_FAST     = '\uef76' # nf-cod-zap         (shown when the burn rate is too fast)
GLYPH_BURN_SLOW     = '\uf490' # nf-oct-flame       (shown when the burn rate is _not_ too fast)
GLYPH_FOLDER        = '\uef85' # nf-custom folder   (path row)
GLYPH_SUBAGENT      = '\uf135' # nf-fa-tasks        (subagent list)
GLYPH_SUBAGENT_DONE   = '\u2713' # U+2713             (Completed subagent row marker)
GLYPH_SUBAGENT_ENDED  = '\u2717' # U+2717             (Killed/Stopped subagent row marker \u2014 "ended early by intent")
GLYPH_SUBAGENT_FAILED = '!' # U+0021 '!'         (Failed subagent row marker \u2014 ended by error)
GLYPH_SUBAGENT_RESUME = '\u21ba' # U+21BA             (Resumed-running subagent row marker)
GLYPH_PLUGINS       = '\uf1e6' # nf-fa-plug         (plugins label)
GLYPH_HELPER        = '\uf4cd' # nf-mdi-star_circle (5h rate-limit helper)
ICON_TOK_RATE       = '\U000f18a7'  # nf-md gauge         (t/m rate label)
GLYPH_MODEL         = '\U000f08b9' # nf-md-monitor-dashboard
GLYPH_THINKING      = '\U000f09d1' # nf-md-brain
GLYPH_LINES_READ    = '\uf441'  # nf-oct-eye
GLYPH_LINES_CHANGED = '\uf448'  # nf-oct-pencil
GLYPH_TASKS         = '\U000f08a8'  # nf-md-clipboard-check-outline (Task Row marker)
GLYPH_TASK_PENDING  = '\ue640'      # nf-fa-circle_o          (pending task)
GLYPH_TASK_ACTIVE   = '\U000f0117'  # nf-md-arrow_right_thick (in_progress task)
GLYPH_TASK_DONE     = '\uf4a7'      # nf-oct-check_circle_fill (completed task)
GLYPH_SKILLS        = '\U000f07df'  # nf-md skills        (skills label)
GLYPH_TRASH         = '\U000f0a7a' # nf-md-trash_can     (git deleted count)
GLYPH_RENAMED       = '\U000f1031' # nf-md-file_move     (git renamed count)
GLYPH_CONTINUATION  = '└'  # U+2514 BOX DRAWINGS LIGHT UP AND RIGHT
GLYPH_REPLYING      = '\U000f0189'  # nf-md-message  (replying state)
GLYPH_WAITING       = '\U000f04b2'  # nf-md-sleep (waiting state)
GLYPH_TOOL          = '\U000f05b7'  # nf-md-wrench     (tool-call state)
GLYPH_MCP           = '\U000f109b'  # nf-md-api        (MCP tool-call state)
GLYPH_HOURGLASS     = '\uf253' # nf-fa-hourglass_half (subagent context size)
GLYPH_PIE           = '\uf200' # nf-fa-pie_chart     (subagent session share)
GLYPH_CONFIG_WARN   = '\u26a0' # U+26A0 WARNING SIGN (config-error row marker)
GLYPH_CACHE         = '\uf49b'  # nf-oct-cache  (cache countdown)
ICON_TERMINAL       = '\uf120'  # nf-fa-terminal  (shell commands section)
GLYPH_WF_HEADER     = '\u25b8'  # \u25b8 U+25B8 BLACK RIGHT-POINTING SMALL TRIANGLE (workflow run header)
GLYPH_WF_SUMMARY    = '\u2514'  # \u2514 U+2514 BOX DRAWINGS LIGHT UP AND RIGHT (workflow run summary)
GLYPH_WF_CURRENT    = '\u276f'  # \u276f U+276F HEAVY RIGHT-POINTING ANGLE QUOTATION MARK ORNAMENT (current-phase marker)
GLYPH_WF_DIVIDER    = '\u250a'  # \u250a U+250A BOX DRAWINGS LIGHT QUADRUPLE DASH VERTICAL (two-column workflow divider)
GLYPH_CLEAR         = '\U000f0450'  # nf-md-refresh             (since-last-/clear timer)
ICON_LIMIT_5H       = '\U000f051b'  # nf-md-timer_outline       (5-hour rate-limit icon)
ICON_LIMIT_7D       = '\U000f0a34'  # nf-md-calendar_week_begin (7-day rate-limit icon)
GLYPH_MODEL_LIGHT   = '\U000f1a51'  # nf-md-lightbulb_on_40     (single model-pill glyph)
SEP_RATE            = GLYPH_WF_DIVIDER  # \u250a rate-limit separator (same codepoint as the workflow divider)

# Token-rate direction arrows (t/m row). Each is paired with a trailing space by
# the caller to a fixed 2 visible columns: the heavy arrows show when that
# direction is recently active, the plain arrows otherwise. The heavy arrows are
# Supplemental Arrows-C (EAW=N, so 1 col \u2014 see render.text._is_wide); the plain
# arrows are 1 col too, so both forms measure 2 cols with the trailing space.
ARROW_IN_ACTIVE  = '\U0001f847'  # \ud83e\udc47 heavy downwards arrow (billed-in recently active)
ARROW_IN_IDLE    = '\u2193'      # \u2193 U+2193 downwards arrow
ARROW_OUT_ACTIVE = '\U0001f845'  # \ud83e\udc45 heavy upwards arrow (output recently active)
ARROW_OUT_IDLE   = '\u2191'      # \u2191 U+2191 upwards arrow

# Codepoint bounds (inclusive). The emoji block is what single-width mode replaces;
# Supplemental Arrows-C sits inside it but is EAW=N (1 col), so it is excluded.
EMOJI_FIRST        = 0x1F300
EMOJI_LAST         = 0x1FAFF
ARROWS_C_FIRST     = 0x1F800
ARROWS_C_LAST      = 0x1F8FF

# East-Asian-Width W/F codepoints, inclusive and sorted, generated from Unicode
# 15.1. Held here rather than read from unicodedata, whose answers depend on the
# interpreter: before Python 3.12 it reports every unassigned codepoint as 'F'.
WIDE_RANGES: tuple[tuple[int, int], ...] = (
    (0x1100, 0x115F), (0x231A, 0x231B), (0x2329, 0x232A), (0x23E9, 0x23EC),
    (0x23F0, 0x23F0), (0x23F3, 0x23F3), (0x25FD, 0x25FE), (0x2614, 0x2615),
    (0x2648, 0x2653), (0x267F, 0x267F), (0x2693, 0x2693), (0x26A1, 0x26A1),
    (0x26AA, 0x26AB), (0x26BD, 0x26BE), (0x26C4, 0x26C5), (0x26CE, 0x26CE),
    (0x26D4, 0x26D4), (0x26EA, 0x26EA), (0x26F2, 0x26F3), (0x26F5, 0x26F5),
    (0x26FA, 0x26FA), (0x26FD, 0x26FD), (0x2705, 0x2705), (0x270A, 0x270B),
    (0x2728, 0x2728), (0x274C, 0x274C), (0x274E, 0x274E), (0x2753, 0x2755),
    (0x2757, 0x2757), (0x2795, 0x2797), (0x27B0, 0x27B0), (0x27BF, 0x27BF),
    (0x2B1B, 0x2B1C), (0x2B50, 0x2B50), (0x2B55, 0x2B55), (0x2E80, 0x2E99),
    (0x2E9B, 0x2EF3), (0x2F00, 0x2FD5), (0x2FF0, 0x303E), (0x3041, 0x3096),
    (0x3099, 0x30FF), (0x3105, 0x312F), (0x3131, 0x318E), (0x3190, 0x31E3),
    (0x31EF, 0x321E), (0x3220, 0x3247), (0x3250, 0x4DBF), (0x4E00, 0xA48C),
    (0xA490, 0xA4C6), (0xA960, 0xA97C), (0xAC00, 0xD7A3), (0xF900, 0xFAFF),
    (0xFE10, 0xFE19), (0xFE30, 0xFE52), (0xFE54, 0xFE66), (0xFE68, 0xFE6B),
    (0xFF01, 0xFF60), (0xFFE0, 0xFFE6), (0x16FE0, 0x16FE4), (0x16FF0, 0x16FF1),
    (0x17000, 0x187F7), (0x18800, 0x18CD5), (0x18D00, 0x18D08), (0x1AFF0, 0x1AFF3),
    (0x1AFF5, 0x1AFFB), (0x1AFFD, 0x1AFFE), (0x1B000, 0x1B122), (0x1B132, 0x1B132),
    (0x1B150, 0x1B152), (0x1B155, 0x1B155), (0x1B164, 0x1B167), (0x1B170, 0x1B2FB),
    (0x1F004, 0x1F004), (0x1F0CF, 0x1F0CF), (0x1F18E, 0x1F18E), (0x1F191, 0x1F19A),
    (0x1F200, 0x1F202), (0x1F210, 0x1F23B), (0x1F240, 0x1F248), (0x1F250, 0x1F251),
    (0x1F260, 0x1F265), (0x1F300, 0x1F320), (0x1F32D, 0x1F335), (0x1F337, 0x1F37C),
    (0x1F37E, 0x1F393), (0x1F3A0, 0x1F3CA), (0x1F3CF, 0x1F3D3), (0x1F3E0, 0x1F3F0),
    (0x1F3F4, 0x1F3F4), (0x1F3F8, 0x1F43E), (0x1F440, 0x1F440), (0x1F442, 0x1F4FC),
    (0x1F4FF, 0x1F53D), (0x1F54B, 0x1F54E), (0x1F550, 0x1F567), (0x1F57A, 0x1F57A),
    (0x1F595, 0x1F596), (0x1F5A4, 0x1F5A4), (0x1F5FB, 0x1F64F), (0x1F680, 0x1F6C5),
    (0x1F6CC, 0x1F6CC), (0x1F6D0, 0x1F6D2), (0x1F6D5, 0x1F6D7), (0x1F6DC, 0x1F6DF),
    (0x1F6EB, 0x1F6EC), (0x1F6F4, 0x1F6FC), (0x1F7E0, 0x1F7EB), (0x1F7F0, 0x1F7F0),
    (0x1F90C, 0x1F93A), (0x1F93C, 0x1F945), (0x1F947, 0x1F9FF), (0x1FA70, 0x1FA7C),
    (0x1FA80, 0x1FA88), (0x1FA90, 0x1FABD), (0x1FABF, 0x1FAC5), (0x1FACE, 0x1FADB),
    (0x1FAE0, 0x1FAE8), (0x1FAF0, 0x1FAF8), (0x20000, 0x2FFFD), (0x30000, 0x3FFFD),
)
WIDE_FIRSTS: tuple[int, ...] = tuple(first for first, _ in WIDE_RANGES)

MIDDLE_DOT    = '\u00b7'  # \u00b7 U+00B7 MIDDLE DOT (generic separator)
WF_PHASE_DOT  = MIDDLE_DOT  # workflow phase-trail separator (alias of MIDDLE_DOT)

# Model-effort pill quadrant/half glyphs (render/pill.py). All width-1.
PILL_TL    = '\u2597'  # U+2597 lower-right quadrant
PILL_TOP   = '\u2584'  # U+2584 lower half block
PILL_TR    = '\u2596'  # U+2596 lower-left quadrant
PILL_LEFT  = '\u2590'  # U+2590 right half block
PILL_RIGHT = '\u258c'  # U+258C left half block
PILL_BL    = '\u259d'  # U+259D upper-right quadrant
PILL_BOT   = '\u2580'  # U+2580 upper half block
PILL_BR    = '\u2598'  # U+2598 upper-left quadrant

# Box-drawing frame glyphs (used by borders.py / layout.py for the box outline,
# elbows, and inline dividers). All width-1; ascii mode maps each to a single
# ascii char so the hand-tuned column math survives.
BOX_H       = '\u2500'  # U+2500 light horizontal
BOX_V       = '\u2502'  # U+2502 light vertical
BOX_H_DASH  = '\u2504'  # U+2504 light triple-dash horizontal
BOX_H_DASH2 = '\u254c'  # U+254C light double-dash horizontal
BOX_H_DASH4 = '\u2508'  # U+2508 light quadruple-dash horizontal
BOX_V_DASH4 = '\u250a'  # U+250A light quadruple-dash vertical
BOX_T_RIGHT = '\u251c'  # U+251C vertical and right
BOX_T_LEFT  = '\u2524'  # U+2524 vertical and left
BOX_T_DOWN  = '\u252c'  # U+252C down and horizontal (top elbow)
BOX_T_UP    = '\u2534'  # U+2534 up and horizontal (separator elbow)
BOX_CROSS   = '\u253c'  # U+253C vertical and horizontal
BOX_ARC_TL  = '\u256d'  # U+256D arc down and right (top-left corner)
BOX_ARC_TR  = '\u256e'  # U+256E arc down and left (top-right corner)
BOX_ARC_BR  = '\u256f'  # U+256F arc up and left (bottom-right corner)
BOX_ARC_BL  = '\u2570'  # U+2570 arc up and right (bottom-left corner)

# Inline symbols rendered in section text (renderer.py). All width-1.
GLYPH_UNTRACKED = '\u2022'  # U+2022 bullet (untracked git count marker)
ELLIPSIS        = '\u2026'  # U+2026 horizontal ellipsis (text truncation)
GLYPH_IN        = '\u2208'  # U+2208 element-of (path/branch separator)
GLYPH_UNLIMITED = '\u221e'  # U+221E infinity (unlimited rate limit)
SPARK_RAMP      = '\u2581\u2582\u2583\u2584\u2585\u2586\u2587\u2588'  # U+2581..U+2588 sparkline density ramp

# Section-header column labels (render/borders.py `_overlay_labels`) that have
# a shorter, still-readable form for when their anchor's border run is too
# short for the full word. Tried before falling back to a whole-word-boundary
# ellipsis shrink of the original text, and well before a label is dropped.
LABEL_ABBREVIATIONS: dict[str, str] = {
    'loc read/write':     'loc r/w',
    'output sess/day':    'out sess/day',
    'input sess/day':     'in sess/day',
}

# ASCII fallbacks for the non-ASCII glyphs above. Used by ascii render mode
# (Config.ascii_mode / YAS_ASCII_MODE) to keep the statusline legible in
# terminals without a Nerd Font. This table now covers EVERY non-ASCII char the
# statusline renders \u2014 not just Nerd Font PUA icons, but also the box-drawing
# frame, block/sparkline elements, arrows, and inline punctuation. Each char
# maps to exactly ONE ASCII char so visible width \u2014 and therefore the
# hand-tuned border/elbow column math \u2014 is preserved.
ASCII_GLYPHS: dict[str, str] = {
    ICON_COST:          '$',
    ICON_TOK_RATE:      '~',
    GLYPH_MODEL:        '@',
    GLYPH_THINKING:     '*',
    GLYPH_BURN_FAST:    '!',
    GLYPH_BURN_SLOW:    '^',
    GLYPH_FOLDER:       '/',
    GLYPH_SUBAGENT:     '+',
    GLYPH_TASKS:        '=',
    GLYPH_TASK_PENDING: 'o',
    GLYPH_TASK_ACTIVE:  '>',
    GLYPH_TASK_DONE:    'x',
    GLYPH_SKILLS:       '&',
    GLYPH_PLUGINS:      '%',
    GLYPH_HELPER:       '*',
    GLYPH_LINES_READ:   'R',
    GLYPH_LINES_CHANGED: 'W',
    GLYPH_TRASH:        '-',
    GLYPH_RENAMED:      '>',
    GLYPH_REPLYING:     ':',
    GLYPH_WAITING:      '.',
    GLYPH_TOOL:         '>',
    GLYPH_MCP:          '@',
    GLYPH_HOURGLASS:    'H',
    GLYPH_PIE:          '%',
    GLYPH_CACHE:        '~',
    GLYPH_CLEAR:        'C',
    ICON_TERMINAL:      '>',
    ICON_LIMIT_5H:      'T',
    ICON_LIMIT_7D:      'D',
    GLYPH_MODEL_LIGHT:  '@',
    GLYPH_CTX_MARKER:   '|',
    # Context-bar leading edge; 1/8 (the marker) and 4/8 (PILL_RIGHT) map to '|'.
    '\u258e':            ':',
    '\u258d':            ':',
    '\u258b':            '#',
    '\u258a':            '#',
    '\u2589':            '#',
    # Box / structure.
    BOX_H:              '-',
    BOX_V:              '|',
    BOX_H_DASH:         '-',
    BOX_H_DASH2:        '-',
    BOX_H_DASH4:        '-',
    BOX_V_DASH4:        '|',
    BOX_T_RIGHT:        '+',
    BOX_T_LEFT:         '+',
    BOX_T_DOWN:         '+',
    BOX_T_UP:           '+',
    BOX_CROSS:          '+',
    BOX_ARC_TL:         '+',
    BOX_ARC_TR:         '+',
    BOX_ARC_BR:         '+',
    BOX_ARC_BL:         '+',
    # GLYPH_CONTINUATION and GLYPH_WF_SUMMARY share the same U+2514 codepoint
    # ('└') — both draw the same elbow shape (line-2 activity continuation /
    # workflow-run summary / Subagent Tree View last-child prefix, the latter
    # a raw literal in `layout.subagent_cells` since it's plain box-drawing,
    # not a PUA icon). Ascii mode collapses this codepoint to a single 'L'
    # for all three, and treats the tree's mid-sibling '├' the same way (no
    # sibling/last-child distinction ascii-side) — rather than the '+' a
    # generic box-corner would suggest. '├' needs its own entry since it has
    # no other constant.
    GLYPH_CONTINUATION: 'L',
    GLYPH_WF_SUMMARY:   'L',
    '├':                'L',  # ├ BOX DRAWINGS LIGHT VERTICAL AND RIGHT
    GLYPH_WF_DIVIDER:   ':',
    # Markers / arrows.
    WF_PHASE_DOT:       '.',
    GLYPH_SUBAGENT_DONE:'v',
    GLYPH_SUBAGENT_ENDED: 'x',
    GLYPH_SUBAGENT_RESUME: '>',
    GLYPH_WF_HEADER:    '>',
    GLYPH_WF_CURRENT:   '>',
    GLYPH_CONFIG_WARN:  '!',
    ARROW_IN_ACTIVE:    'v',
    ARROW_IN_IDLE:      'v',
    ARROW_OUT_ACTIVE:   '^',
    ARROW_OUT_IDLE:     '^',
    # Symbols.
    GLYPH_UNTRACKED:    '*',
    ELLIPSIS:           '~',
    GLYPH_IN:           ':',
    GLYPH_UNLIMITED:    '*',
    # Bars / pill.
    BarChars.FILLED:    '#',
    BarChars.HEAVY:     '+',
    BarChars.EMPTY:     '.',
    PILL_TOP:           '-',
    PILL_BOT:           '-',
    PILL_LEFT:          '|',
    PILL_RIGHT:         '|',
    # Corners map to '+' (not ' ') so a pill's start/end column never blanks
    # a structural elbow/corner it happens to coincide with -- '+' is exactly
    # what BOX_T_DOWN/BOX_T_UP/BOX_ARC_T* already fold to in ascii mode, so
    # the pill corner reads as a normal box corner whether or not it lines up
    # with a divider underneath.
    PILL_TL:            '+',
    PILL_TR:            '+',
    PILL_BL:            '+',
    PILL_BR:            '+',
}

# Sparkline density ramp fallbacks (U+2581..U+2588), low->high. Some of these
# block codepoints already have constant-level mappings above (\u2584=PILL_TOP,
# \u2586=BarChars.HEAVY, \u2588=BarChars.FILLED); the explicit ramp gives every block a
# monotonic ascii density step, and the `|` merge below lets these win for the
# shared codepoints so the rendered ramp stays consistent. Purely cosmetic \u2014
# every entry is width-1, so no column moves either way.
_RAMP_FALLBACK = {0x2581:'_', 0x2582:'.', 0x2583:':', 0x2584:'-',
                  0x2585:'=', 0x2586:'+', 0x2587:'*', 0x2588:'#'}

# Pre-built {codepoint: ascii} map for str.translate; a no-op for any char with
# no entry. Ramp entries win for the shared block codepoints (see above).
ASCII_TRANSLATE = {ord(g): a for g, a in ASCII_GLYPHS.items()} | _RAMP_FALLBACK

# Unicode (no-Nerd-Font) fallbacks. `unicode` glyph_mode replaces ONLY the Nerd
# Font Private Use Area icon glyphs with non-PUA, width-1 BMP equivalents, while
# leaving box-drawing, block/sparkline, arrow, and punctuation glyphs (which are
# standard Unicode) intact. Keys are the PUA ICON_*/GLYPH_* constants; every value is a single non-PUA char (escaped so the bytes
# survive diff/chat round-trips). Geometric-Shapes/Arrows are preferred over
# emoji-presentation symbols, which many terminals render double-width.
UNICODE_PUA: dict[str, str] = {
    ICON_COST:          '$',  # $  currency-usd
    ICON_TOK_RATE:      '◷',  # gauge
    GLYPH_MODEL:        '▦',  # monitor-dashboard
    GLYPH_THINKING:     '◍',  # brain
    GLYPH_BURN_FAST:    '↯',  # zap
    GLYPH_BURN_SLOW:    '∿',  # flame
    GLYPH_FOLDER:       '▭',  # folder
    GLYPH_SUBAGENT:     '☰',  # tasks
    GLYPH_TASKS:        '▤',  # clipboard-check
    GLYPH_TASK_PENDING: '○',  # circle
    GLYPH_TASK_ACTIVE:  '▸',  # arrow-right
    GLYPH_TASK_DONE:    '◉',  # check-circle-fill
    GLYPH_SKILLS:       '◆',  # skills
    GLYPH_PLUGINS:      '⌁',  # plug
    GLYPH_HELPER:       '★',  # star-circle
    GLYPH_LINES_READ:   '⌖',  # eye (read marker)
    GLYPH_LINES_CHANGED: '✎',  # pencil (changed marker)
    GLYPH_TRASH:        '⌫',  # trash-can
    GLYPH_RENAMED:      '⇄',  # file-move
    GLYPH_REPLYING:     '»',  # message
    GLYPH_WAITING:      '☾',  # sleep
    GLYPH_TOOL:         '⌥',  # wrench
    GLYPH_MCP:          '⇌',  # api
    GLYPH_HOURGLASS:    '⧖',  # hourglass
    GLYPH_PIE:          '◕',  # pie-chart
    GLYPH_CACHE:        '↻',  # cache
    GLYPH_CLEAR:        '⟳',  # refresh (since-last-/clear)
    ICON_TERMINAL:      '›',  # terminal prompt (shell commands)
    ICON_LIMIT_5H:      '◴',  # 5h rate-limit timer
    ICON_LIMIT_7D:      '◵',  # 7d rate-limit window
    GLYPH_MODEL_LIGHT:  '⊡',  # single model-pill
}

# Pre-built {codepoint: char} map for str.translate (used by `unicode` glyph_mode).
UNICODE_TRANSLATE = {ord(g): u for g, u in UNICODE_PUA.items()}

# GitHub-paste-safe mode. `github` glyph_mode folds EVERY browser-wide glyph
# (East-Asian-Width Ambiguous/Wide/Fullwidth) and every Nerd Font PUA codepoint
# to a width-1, EAW-narrow (N/Na/H) or ASCII replacement, so a pasted statusline
# keeps its column geometry in a proportional-blind monospace web font (GitHub,
# Slack, etc.) where Ambiguous chars otherwise render double-width. Unlike
# `unicode` (which only swaps PUA icons), `github` also ASCII-folds the
# box-drawing frame and block ramp, because those are EAW-Ambiguous in a browser.
#
# PUA icons keep the prettier `unicode` substitutions where those are already
# EAW-narrow; the five whose `unicode` target is EAW-Ambiguous get a narrow
# override below (verified against unicodedata.east_asian_width).
GITHUB_PUA: dict[str, str] = dict(UNICODE_PUA)

# EAW-narrow overrides for icons whose `unicode` substitution is EAW-Ambiguous
# (would render double-width in a browser), plus one non-PUA nicety. Every target
# is verified width-1 and EAW N/Na/H so the C1 invariant holds.
GITHUB_ICON_OVERRIDE: dict[str, str] = {
    GLYPH_MODEL:        '⊞',  # ⊞ squared plus      (was ▦ U+25A6, EAW=A)
    GLYPH_TASKS:        '⊟',  # ⊟ squared minus     (was ▤ U+25A4, EAW=A)
    GLYPH_TASK_PENDING: '◌',  # ◌ dotted circle     (was ○ U+25CB, EAW=A)
    GLYPH_SKILLS:       '⬦',  # ⬦ white medium diamond (was ◆ U+25C6, EAW=A)
    GLYPH_HELPER:       '✦',  # ✦ black four-pointed star (was ★ U+2605, EAW=A)
    GLYPH_SUBAGENT:     '⫶',  # ⫶ triple colon (stacked list, was ☰ tasks)
}

# Pre-built {codepoint: str} map for str.translate (used by `github` glyph_mode).
# Precedence (later wins on key collision): ASCII frame/punctuation/block/PUA
# fallback, then the sparkline ramp, then prettier narrow unicode for PUA icons,
# then the EAW-narrow overrides.
GITHUB_TRANSLATE: dict[int, str] = (
    {ord(g): a for g, a in ASCII_GLYPHS.items()}
    | _RAMP_FALLBACK
    | {ord(g): u for g, u in GITHUB_PUA.items()}
    | {ord(g): u for g, u in GITHUB_ICON_OVERRIDE.items()}
)

# Workflow cohort thresholds. A run is kept visible while any agent transcript
# was written within WORKFLOW_LIVENESS_SECONDS (longer than the subagent
# cohort's windows so a run rides through between-phase lulls). At most
# WORKFLOW_AGENT_CAP agent rows render per run and WORKFLOW_RUN_CAP run blocks
# render concurrently; overflow is summarised, never dropped silently.
WORKFLOW_LIVENESS_SECONDS = 120
WORKFLOW_AGENT_CAP        = 6
WORKFLOW_RUN_CAP          = 2

# At most SUBAGENT_DISPLAY_CAP subagent rows render in the standalone cohort;
# the layout builders keep the most recent (latest-started) rows and drop the
# older overflow. Matches WORKFLOW_AGENT_CAP so both sections cap identically.
SUBAGENT_DISPLAY_CAP      = 6

SHELL_CPU_WARN_PERCENT = 80.0    # agent CPU column turns to the warning colour at or above this
SHELL_MEMORY_WARN_MB   = 1024.0  # agent memory column turns to the warning colour at or above this
SHELL_COL_GAP     = 2  # spaces between the command column and each number column
SHELL_BG_LABEL    = 'bg'  # background process marker before a shell command
UNKNOWN_VALUE     = '?'  # a cpu / mem value that cannot be measured (the work runs elsewhere: container, remote host)

# Safety bound on the visible columns of any variable activity text (tool arg,
# reply line, Bash command) before it is cut and suffixed with an ellipsis.
# This is deliberately far wider than any row: the activity column is the last,
# elastic field, and each row renderer truncates it to the width actually left
# in the row, so text only shortens when it really exceeds the remaining space.
ACTIVITY_TEXT_CAP = 400

# A terminal (completed/killed/stopped/failed) subagent row is retained for at
# most this many seconds after its end_ts before it drops from the cohort
# entirely, independent of the display-cap eviction below (see
# layout.select_visible_cohort). This is the default for
# ``[agents] finished_display_seconds``, which drives the info layer's cohort
# horizons as well.
SUBAGENT_RETENTION_SECONDS = 30

# Tree-single rows: the description/activity text columns are now the
# ELASTIC side of the layout — they truncate first as the terminal narrows,
# and the lines/share%/tok stats cluster is protected (it sheds only once the
# description is already at its floor; see layout.tree_columns and
# Renderer.subagent_row's "anchored" branch). SUBAGENT_DESC_FLOOR is that
# floor: just enough for a recognisable truncated prefix plus the ellipsis
# glyph, not a guarantee to pad every row up to. The column otherwise grows
# to `min(cohort's longest actual description, available width)` — measured
# per cohort by `layout.tree_desc_content_width` — so a wide terminal never
# leaves a description artificially truncated OR padded out with a dead
# gutter before the stats cluster.
#
# Replaces the old SUBAGENT_DESC_MIN_WIDTH (a hard 70-col guarantee, raised
# from 45 as part of an earlier rebalance) now that the shed priority is
# inverted: a large hard minimum doesn't make sense once description is the
# first thing to give ground under width pressure rather than the last.
SUBAGENT_DESC_FLOOR            = 16
# Widest the agent-name (type) column may grow in subagent rows — a longer
# label truncates with an ellipsis so one pathological agent type can't push
# the model/description columns off the row.
SUBAGENT_NAME_MAX              = 50
# Constant gap (visible cols) between the stats/model cluster and the
# activity snippet in tree-single rows, once the model label is padded to the
# cohort's widest model width (see renderer.Renderer.subagent_row). Exactly
# the ' · ' separator rendered in the gap — no extra padding.
SUBAGENT_STATS_ACTIVITY_GAP    = 3
# Tree-view box-drawing prefix staircase (see layout.subagent_cells): a
# top-level agent's connector is padded to TREE_PREFIX_BASE_W visible
# columns, each depth below that adds TREE_PREFIX_STEP_W more — so names
# indent 2 columns per level rather than all lining up in one shared
# gutter. Both include the single trailing separator space before the name.
TREE_PREFIX_BASE_W             = 4
TREE_PREFIX_STEP_W             = 2

# Four-state subagent lifecycle: 'running' (live), 'completed' (normal finish),
# 'killed'/'stopped' (ended early by intent — same glyph, see
# subagent_marker_glyph), 'failed' (ended by error). `RunningSubagent.status`
# is the source of truth once populated; these helpers fall back to the
# original end_ts-only binary (running/completed) for any object that doesn't
# carry the attribute yet, so callers never need an isinstance/hasattr guard.
def subagent_status(sub: object) -> str:
    """Resolve a subagent's lifecycle state ('running'/'completed'/'killed'/
    'stopped'/'failed'), defaulting to the end_ts binary when `.status` is
    absent."""
    status = getattr(sub, 'status', None)
    if status:
        return str(status)
    return 'completed' if getattr(sub, 'end_ts', 0.0) > 0 else 'running'


def subagent_is_terminal(status: str) -> bool:
    """True for any non-running lifecycle state."""
    return status != 'running'


def subagent_marker_glyph(status: str) -> str:
    """The single-glyph row marker for a lifecycle state ('' while running —
    the caller supplies the live ▶/↺ marker itself since that also depends on
    resume state)."""
    return {
        'completed': GLYPH_SUBAGENT_DONE,
        'killed':    GLYPH_SUBAGENT_ENDED,
        'stopped':   GLYPH_SUBAGENT_ENDED,
        'failed':    GLYPH_SUBAGENT_FAILED,
    }.get(status, '')

# Maximum lines to scan from the head of a transcript when searching for a
# /clear marker. Keeps the lookup O(1) even on large transcripts.
CLEAR_SCAN_MAX_LINES      = 30

# Workflow run-header phase-trail layout. WF_NAME_MIN is the minimum run-name
# width preserved before the inline phase trail truncates with `…`; WF_PHASE_GAP
# is the spaces reserved between the name and the trail (the header prepends
# two). WF_PHASE_DOT separates phases in the trail.
WF_NAME_MIN   = 12
WF_PHASE_GAP  = 2

# Dim factor for the in-flight (currently-open) sparkline bucket.
LIVE_DIM = 0.5

RAINBOW_PALETTE = (
    196, 202, 208, 214, 220, 226, 190, 154, 118, 82,
    46, 47, 48, 49, 50, 51, 45, 39, 33, 27,
    21, 57, 93, 129, 165, 201, 200, 199, 198, 197,
)

BG_LUM_THRESHOLD = 110

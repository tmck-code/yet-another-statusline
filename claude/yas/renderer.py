"""Renderer and all section-helper methods for the statusline."""

from __future__ import annotations

import re
import time
import zlib
from collections.abc import Collection, Sequence
from datetime import datetime
from pathlib import Path
from typing import Callable, NamedTuple, TYPE_CHECKING

from yas.render.borders import BorderRenderer
from yas.constants import (
    BOLD,
    ITALIC,
    MIDDLE_DOT,
    RESET,
    SGR_BG_FG_RGB,
    ARROW_IN_ACTIVE,
    ARROW_IN_IDLE,
    ARROW_OUT_ACTIVE,
    ARROW_OUT_IDLE,
    BarChars,
    BG_LUM_THRESHOLD,
    BOX_V,
    CLR_CYAN,
    CLR_CYAN_DAY,
    CLR_CYAN_DAY_DIM,
    CLR_CYAN_DIM,
    CLR_CYAN_ICON,
    CLR_GOLD,
    CLR_GREEN_BRT,
    CLR_GREEN_DIM,
    CLR_GREEN_OK,
    CLR_GREY_DARK,
    CLR_GREY_DIM,
    CLR_PEACH,
    CLR_PINK,
    CLR_PURPLE,
    CLR_ROSE,
    CLR_SKY_BLUE,
    CLR_TEAL_VIOLET,
    CLR_WARN,
    CLR_WHITE_BRT,
    CLR_YELLOW,
    CLR_YELLOW_BRT,
    DEFAULT_SOFT_LIMIT,
    GLYPH_CTX_EIGHTHS,
    GLYPH_CTX_MARKER,
    ACTIVITY_TEXT_CAP,
    BOX_H_DASH2,
    ELLIPSIS,
    FAINT,
    FIVE_HOUR_MINUTES,
    FIVE_HOUR_WARMUP_MINUTES,
    GLYPH_BURN_FAST,
    GLYPH_BURN_SLOW,
    GLYPH_CONTINUATION,
    GLYPH_FOLDER,
    GLYPH_CACHE,
    GLYPH_CLEAR,
    GLYPH_HOURGLASS,
    GLYPH_IN,
    GLYPH_LINES_READ,
    GLYPH_LINES_CHANGED,
    GLYPH_MODEL_LIGHT,
    GLYPH_PLUGINS,
    GLYPH_RENAMED,
    GLYPH_REPLYING,
    GLYPH_SKILLS,
    GLYPH_SUBAGENT_RESUME,
    subagent_is_terminal,
    subagent_marker_glyph,
    subagent_status,
    GLYPH_TASKS,
    GLYPH_TASK_ACTIVE,
    GLYPH_TASK_DONE,
    GLYPH_TASK_PENDING,
    GLYPH_THINKING,
    GLYPH_TOOL,
    GLYPH_WAITING,
    GLYPH_MCP,
    GLYPH_UNLIMITED,
    GLYPH_UNTRACKED,
    GLYPH_WF_CURRENT,
    GLYPH_WF_HEADER,
    GLYPH_WF_SUMMARY,
    ICON_COST,
    SHELL_BG_LABEL,
    UNKNOWN_VALUE,
    SHELL_COL_GAP,
    SHELL_CPU_WARN_PERCENT,
    SHELL_MEMORY_WARN_MB,
    ICON_LIMIT_5H,
    ICON_LIMIT_7D,
    ICON_TOK_RATE,
    PILL_LEFT,
    PILL_RIGHT,
    SEVEN_DAY_MINUTES,
    SEVEN_DAY_WARMUP_MINUTES,
    STRIKE,
    UNSTRIKE,
    SUBAGENT_NAME_MAX,
    SUBAGENT_STATS_ACTIVITY_GAP,
    TASK_HEADER_RIGHT_GAP_MIN,
    WF_NAME_MIN,
    WF_PHASE_DOT,
    WF_PHASE_GAP,
)
from yas.render.gradient import (
    ansi_rgb,
    band_rgbs,
    mix_rgb,
    text_rgb_on,
    GradientEngine,
    model_display,
    model_form_short,
    model_key,
    paint_bg_span,
    pill_gradient_fg,
    rainbow_at,
    rainbow_step,
    thinking_form_short,
    _scale,
)
from yas.context_state import context_state_index, default_context_positions
from yas.info.git import GitInfo
from yas.render.metrics import burndown_delta, fmt_lines_pair, subagent_dur_str, subagent_type_label
from yas.render.pill import Pill
from yas.render.tasks_view import fmt_duration, select_window, total_elapsed
from yas.session import ContextWindow, RateBucket, RateLimits
from yas.info.subagents import BASH_TOOL_NAMES, Activity, RunningSubagent
from yas.info.workflows import RunningWorkflow
from yas.info.tasks import TaskList
from yas.info.shell_commands import AgentUsage
from yas.config import ResourceUsageConfig
from yas.render.text import (
    _middle_ellipsis,
    _visible_width,
    cut_width,
    fmt_tok,
    fmt_tok_fixed,
    pad_left,
    pad_right,
    strike,
)
from yas.tokens import TokenRate

if TYPE_CHECKING:
    from yas.themes import Theme

# Runtime import of themes (the package module is always available when running
# as a package; no importlib shim needed).
from yas.themes import CLAUDE_DARK, Theme


# ---------------------------------------------------------------------------
# Module-level constants used only by the Renderer
# ---------------------------------------------------------------------------

LEVEL_PCT: dict[str, int] = {
    'low':    30,
    'medium': 55,
    'high':   80,
    'xhigh':  100,
    'max':    140,
}

TOOL_ARG_KEY: dict[str, str] = {
    'Bash':        'command',
    'Read':        'file_path',
    'Edit':        'file_path',
    'Write':       'file_path',
    'NotebookEdit':'file_path',
    'Grep':        'pattern',
    'Glob':        'pattern',
    'Task':        'subagent_type',
}


def _cap_text(raw: str) -> str:
    'First line of `raw`, cut to ACTIVITY_TEXT_CAP columns plus an ellipsis.'
    raw = raw.split('\n')[0]
    if _visible_width(raw) > ACTIVITY_TEXT_CAP:
        raw = cut_width(raw, ACTIVITY_TEXT_CAP) + ELLIPSIS
    return raw


def _tool_label(name: str, inp: dict[str, object]) -> tuple[str, str]:
    'Glyph and `Tool[arg]` label for a tool call; MCP tools read `server:tool[arg]`.'
    key = TOOL_ARG_KEY.get(name)
    if key and key in inp:
        raw = str(inp[key])
        if key == 'file_path':
            raw = Path(raw.split('\n')[0]).name
    elif inp:
        raw = str(next(iter(inp.values())))
    else:
        raw = ''
    glyph, label = GLYPH_TOOL, name
    if name.startswith('mcp__') and '__' in name[5:]:
        server, tool = name[5:].split('__', 1)
        glyph, label = GLYPH_MCP, f'{server}:{tool}'
    return glyph, f'{label}[{_cap_text(raw)}]'


SHELL_ACTIVITY_PREFIX = f'{GLYPH_TOOL} Bash['  # start of a shell command's activity text


def fit_activity(activity: str, suffix: str, width: int) -> str:
    """`activity` cut to `width` columns with an ellipsis.

    A non-empty `suffix` (the ` +N` count, already the tail of `activity`) is
    always kept: the command inside `Bash[...]` is cut, giving
    `Bash[cmd…] +N`. A width too small for that falls back to the plain cut.
    """
    if _visible_width(activity) <= width:
        return activity
    if suffix and activity.endswith(f']{suffix}'):
        body = activity[:-len(suffix) - 1]
        keep = width - _visible_width(suffix) - 2  # closing bracket and ellipsis
        if keep > 0:
            return f'{cut_width(body, keep)}{ELLIPSIS}]{suffix}'
    return cut_width(activity, width - 1) + ELLIPSIS


_THINKING_STATUS = f'{GLYPH_THINKING} thinking'
_WAITING_STATUS  = f'{GLYPH_WAITING} waiting'
# Activity kinds whose status needs neither the tool input nor live usage.
_KIND_STATUS: dict[str, Callable[[str], str]] = {
    'thinking': lambda name: _THINKING_STATUS,
    'waiting':  lambda name: _WAITING_STATUS,
    'text':     lambda name: f'{GLYPH_REPLYING} {_cap_text(name) or "replying"}',
}


def _tool_status(name: str, inp: dict[str, object]) -> str:
    glyph, label = _tool_label(name, inp)
    return f'{glyph} {label}'


def agent_status_text(
    last_activity: Activity,
    usage: AgentUsage | None = None,
) -> str:
    'The status text of `agent_status_parts`, suffix included.'
    return ''.join(agent_status_parts(last_activity, usage))


def agent_status_parts(
    last_activity: Activity,
    usage: AgentUsage | None = None,
) -> tuple[str, str]:
    """The one status/activity formatter for every agent-section row.

    Output is `<glyph> <text>` in lowercase state words, or '' when the agent
    is done or the kind is unknown. Precedence: a thinking/waiting kind, then a
    non-Bash tool call or text reply, then live-process `usage` (Bash command,
    waiting on a child, thinking), then a stale Bash call.

    Returns `(text, suffix)`: the ` +N` count of a multi-command Bash row is
    returned apart so row truncation can keep it visible; every other row has
    an empty suffix.
    """
    kind, name, inp = last_activity
    of_kind = _KIND_STATUS.get(kind)
    if of_kind is not None:
        return of_kind(name), ''
    if kind == 'tool_use' and name not in BASH_TOOL_NAMES:
        return _tool_status(name, inp), ''
    if usage is not None:
        if usage.command:
            extra = usage.command_count - 1
            suffix = f' +{extra}' if extra > 0 else ''
            return f'{GLYPH_TOOL} Bash[{_cap_text(usage.command)}]{suffix}', suffix
        if usage.waiting:
            return _WAITING_STATUS, ''
        if usage.thinking:
            return _THINKING_STATUS, ''
    if kind == 'tool_use':
        return _tool_status(name, inp), ''
    return '', ''


# ---------------------------------------------------------------------------
# Context-fill helpers
# ---------------------------------------------------------------------------

def _fmt_rss(kb: int) -> str:
    mb = kb / 1024
    if mb < 1024:
        return f'{mb:.0f}M'
    return f'{mb / 1024:.1f}G'


def _ctx_used_tokens(ctx: ContextWindow) -> int:
    """The context-token count that drives the bar, label, and colour.

    This is input + cache creation + cache read of `current_usage` (the latest
    API response, i.e. the tokens currently in context; output is excluded) when
    that sum is positive.  Otherwise it is `ctx.total_input_tokens` clamped to
    >= 0.  Claude Code 2.1.117 reported a `total_input_tokens` that was not the
    context count, so the `current_usage` sum is preferred; from 2.1.232 on the
    two are always equal.  It is 0 before the first API response.
    `used_percentage` is never used to derive it: the host computes that against
    the auto-compact window, not `context_window_size`.

    This is the single source of truth: `_ctx_fill_ratio` scales it by the soft
    limit, and `context_line` renders the same number as the displayed figure,
    so the label and the fill can never disagree.
    """
    usage = ctx.current_usage
    in_context = usage.input_tokens + usage.cache_creation_input_tokens + usage.cache_read_input_tokens
    if in_context > 0:
        return in_context
    return max(0, ctx.total_input_tokens)


def _ctx_fill_ratio(ctx: ContextWindow, soft_limit: int) -> tuple[float, float]:
    """Return (fill_ratio, pct_soft) for the context bar.

    The bar fills relative to `soft_limit` (the compaction-risk threshold), so
    it reads 100% once usage reaches the soft limit, not the full model window.
    The token count comes from `_ctx_used_tokens`; divide-by-zero is guarded and
    the result is always in [0.0, 1.0].
    """
    if soft_limit <= 0:
        return 0.0, 0.0
    fill_ratio = min(_ctx_used_tokens(ctx) / soft_limit, 1.0)
    pct_soft   = fill_ratio * 100.0
    return fill_ratio, pct_soft


def _best_fit_cluster(
    build_cluster: Callable[[bool], str],
    fits: Callable[[str], bool],
) -> str:
    """Pick the richest subagent stats cluster that satisfies `fits`.

    `build_cluster(show_model)`. Timer + tok + loc is the PROTECTED unit: model
    is the only field this cluster sheds under width pressure. `fits` is
    caller-supplied because the anchored and right-aligned forms of
    `subagent_row` measure slack differently.
    """
    full = build_cluster(True)
    return full if fits(full) else build_cluster(False)


def _is_pua(ch: str) -> bool:
    """True if `ch` is a Nerd Font Private Use Area codepoint."""
    cp = ord(ch)
    return 0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0xFFFFD


def _strike_activity(activity: str) -> str:
    """Strike an activity segment's text, leaving its leading PUA glyph plain.

    `agent_status_text` emits '<glyph> <text>'; a rule drawn across a Nerd
    Font icon renders as a mangled box, so only the part past the glyph's
    trailing space is wrapped. Call this AFTER any ellipsis truncation — the
    callers slice the raw string, and slicing an escape-bearing one would cut
    a sequence in half and let the strike bleed into the next column.

    If there's no space (e.g. the glyph got truncated down to nothing but
    itself), still never strike a leading PUA glyph — strike everything
    after it instead of falling back to striking the whole string.
    """
    if not activity:
        return ''
    glyph, sep, text = activity.partition(' ')
    if sep:
        return f'{glyph}{sep}{strike(text)}'
    if _is_pua(activity[0]):
        return f'{activity[0]}{strike(activity[1:])}'
    return strike(activity)


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------

def clear_label_start(
    preferred: int, width: int, lo: int, hi: int, blocked: Collection[int],
) -> int | None:
    """Start column (1-indexed) for a border label of `width` columns.

    Returns `preferred` unless its span `[start, start + width - 1]` crosses a
    `blocked` column (an elbow the border renderer cannot write a label over).
    Then the nearest start in `[lo, hi]` with a free span is used, so the label
    stays over its own data column. Returns `None` when no start in `[lo, hi]`
    has a free span, so the caller can try a shorter label.
    """
    if not blocked:
        return preferred
    for start in sorted(range(lo, hi + 1), key=lambda c: (abs(c - preferred), c)):
        if not any(c in blocked for c in range(start, start + width)):
            return start
    return None


# NamedTuple, not a frozen dataclass: dataclass generates its methods at every process start.
class _RowState(NamedTuple):
    'Per-agent values shared by the two forms of `Renderer.subagent_row`.'
    content_width: int
    status:        str
    is_done:       bool
    is_resumed:    bool
    mark:          Callable[[str], str]  # strikes text on a finished row
    done_clr:      str
    name_style:    str
    dur_s:         str
    type_text:     str
    short_model:   str
    model_clr:     str
    ctx_clr:       str
    resume_clr:    str
    elbow:         str  # the styled tree prefix, '' on a flat row
    prefix_w:      int


class _TreeColumns(NamedTuple):
    'Column anchors of the two-line form (see `layout.tree_columns`).'
    stats_col:    int | None
    single:       bool
    desc_col:     int | None
    activity_col: int | None
    model_w:      int | None
    lines_w:      int | None


class _OnelineColumns(NamedTuple):
    'Cohort field widths of the one-line form.'
    name_w:  int | None
    model_w: int | None
    lines_w: int | None


class _Cell(NamedTuple):
    'A styled row segment and its visible width.'
    text:  str
    width: int


class UsagePlan(NamedTuple):
    'Per-subagent resource columns: the block each row gets at its right end.'
    width:  int                      # columns taken from every row, leading gap included
    cells:  dict[str, str]           # styled block per agent id (exactly width - SHELL_COL_GAP wide)
    blank:  str                      # block for rows without a process
    fields: list[tuple[str, int]]    # (label, column width) per enabled column

    def labels(self, start_col: int, blocked: Collection[int] = ()) -> list[tuple[str, int]]:
        """Border labels right-aligned over the columns; `start_col` is the 1-indexed border column of the block start.

        `blocked` holds 1-indexed border columns taken by elbows (`┴`). A label
        whose span would cross one slides inside its own column instead of being
        displaced away from its data by the border renderer.
        """
        out = []
        offset = SHELL_COL_GAP
        for name, w in self.fields:
            n = _visible_width(name)
            field_start = start_col + offset
            pref = field_start + w - n
            start = clear_label_start(pref, n, field_start, field_start + w - n, blocked)
            out.append((name, pref if start is None else start))
            offset += w + SHELL_COL_GAP
        return out


class Renderer:
    def __init__(self, bg_shift: str = 'warm', theme: Theme | None = None) -> None:
        self.bg_shift = bg_shift if bg_shift in ('warm', 'cool') else 'warm'
        self.theme    = theme if theme is not None else CLAUDE_DARK
        self.gradient = GradientEngine(self.theme)
        self.border   = BorderRenderer(self.gradient)
        self._apply_theme(self.theme)

    def _apply_theme(self, t: Theme) -> None:
        self.BORDER      = t.border
        self.PWD         = t.pwd
        self.BRANCH      = t.branch
        self.COMMIT      = t.commit
        self.SESSION     = t.session
        self.MODEL       = t.model
        self.SKILLS      = t.skills
        self.TIME        = t.time
        self.TOK         = t.tok
        self.TOK_DIM     = t.tok_dim
        self.TOK_DAY     = t.tok_day
        self.TOK_DAY_DIM = t.tok_day_dim
        self.COST        = t.cost
        self.BAR_FILL    = t.bar_fill
        self.BAR_EMPTY   = t.bar_empty
        self.DIM_GREEN   = t.dim_green
        self.LABEL       = t.label
        self.CTX         = t.ctx
        self.CTX_DIM     = t.ctx_dim
        self.ACTIVITY_BRT = t.white_brt
        self.BOLDW       = BOLD + t.white_brt
        self.BOLDY       = t.tok_arrow
        self.DIRTY       = t.dirty
        self.ICON_PATH   = t.icon_path
        self.ARROW       = t.arrow
        self.TOK_ICON    = t.tok_icon
        self.OPUS        = t.models['opus'].label
        self.SONNET      = t.models['sonnet'].label
        self.HAIKU       = t.models['haiku'].label
        self.FABLE       = t.models['fable'].label
        self.MYTHOS      = t.models['mythos'].label
        self.safe        = t.safe
        self.warn        = t.warn
        self.alert       = t.alert
        self.yellow      = t.yellow
        self.white_brt   = t.white_brt
        self.pill_fg_dark    = t.pill_fg_dark
        self.pill_fg_light   = t.pill_fg_light
        self.SPEC_GRADIENTS  = t.spec_gradients
        self.spec_empty_ansi = t.spec_empty_ansi

    def _model_bg_pct(self, effort_level: str) -> int:
        return LEVEL_PCT.get(effort_level.lower(), 0)

    def _model_anchor_pair(self, model_name: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
        mc    = self.theme.models[model_key(model_name)]
        shift = mc.warm_shift if self.bg_shift == 'warm' else mc.cool_shift
        return mc.anchor, shift

    def model_bg_lead(self, model_name: str, effort_level: str) -> str:
        pct = self._model_bg_pct(effort_level)
        if not pct:
            return ''
        anchor, _ = self._model_anchor_pair(model_name)
        r, g, b   = _scale(anchor, pct)
        return f'\033[48;2;{r};{g};{b}m'

    def model_bg_trail(self, model_name: str, effort_level: str) -> str:
        pct = self._model_bg_pct(effort_level)
        if not pct:
            return ''
        _, shift = self._model_anchor_pair(model_name)
        r, g, b  = _scale(shift, pct)
        return f'\033[48;2;{r};{g};{b}m'

    R         = RESET
    BORDER    = CLR_GREY_DIM
    PWD       = CLR_SKY_BLUE
    BRANCH    = CLR_GREEN_OK
    COMMIT    = CLR_GREY_DIM
    SESSION   = CLR_GREY_DIM
    MODEL     = CLR_PURPLE
    SKILLS    = CLR_GOLD
    TIME      = CLR_GREY_DIM
    TOK       = CLR_CYAN
    TOK_DIM   = CLR_CYAN_DIM
    TOK_DAY     = CLR_CYAN_DAY
    TOK_DAY_DIM = CLR_CYAN_DAY_DIM
    COST      = CLR_PINK
    BAR_FILL  = CLR_GREEN_OK
    BAR_EMPTY = CLR_GREY_DARK
    DIM_GREEN = CLR_GREEN_DIM
    LABEL     = CLR_GREY_DIM
    CTX       = CLR_PEACH
    CTX_DIM   = CLR_PEACH
    ACTIVITY_BRT = CLR_WHITE_BRT
    BOLDW     = BOLD + CLR_WHITE_BRT
    BOLDY     = CLR_YELLOW
    DIRTY     = CLR_WARN
    ICON_PATH = CLR_CYAN_ICON
    ARROW     = CLR_GREEN_BRT
    TOK_ICON  = CLR_YELLOW_BRT
    OPUS      = CLR_YELLOW
    SONNET    = CLR_GREEN_OK
    HAIKU     = CLR_SKY_BLUE
    FABLE     = CLR_ROSE
    MYTHOS    = CLR_TEAL_VIOLET

    # --- Gradient delegations (backward compat) ---
    # GRAD_STOPS / GREY_RGB / SPARK_STOPS now live on the GradientEngine
    # instance (driven by the active Theme). The legacy class-level constants
    # are gone; callers reach them via r.gradient.GRAD_STOPS etc.
    FADE        = GradientEngine.FADE
    SPARK_CHARS = GradientEngine.SPARK_CHARS

    def gradient_rgb(self, t: float, dim: float = 1.0) -> tuple[int, int, int]:
        return self.gradient.gradient_rgb(t, dim)

    def gradient_color(self, t: float, dim: float = 1.0) -> str:
        return self.gradient.gradient_color(t, dim)

    def grad_at(self, col: int, width: int, dim: float = 1.0, fill: float = 1.0) -> str:
        return self.gradient.grad_at(col, width, dim, fill)

    def gradient_bar(self, filled: int, bar_w: int) -> str:
        return self.gradient.gradient_bar(filled, bar_w)

    def vsep_block(self, col: int, width: int, fill: float = 1.0, *, leader: bool = False, lead: int = 2) -> str:
        color    = self.gradient.grad_at(col - 1, width, fill=fill)
        trailing = ' ' if leader else '  '
        return f'{" " * lead}{color}{BOX_V}{self.R}{trailing}'

    def sparkline_1row(self, history: list[int], live: bool = False) -> str:
        return self.gradient.sparkline_1row(history, live)

    def spark_rgb(self, t: float, dim: float = 1.0) -> tuple[int, int, int]:
        return self.gradient.spark_rgb(t, dim)

    def spark_color(self, t: float, dim: float = 1.0) -> str:
        return self.gradient.spark_color(t, dim)

    # --- Border delegations (backward compat) ---
    def border_top(self, width: int, session_id: str = '', downs: tuple[int, ...] = (), fill: float = 1.0, pill: Pill | None = None, labels: tuple[tuple[str, int], ...] = ()) -> str:
        return self.border.border_top(width, session_id, downs, fill, pill, labels)

    def border_bottom(self, width: int, ups: tuple[int, ...] = (), fill: float = 1.0, timing: str = '', version: str = '') -> str:
        return self.border.border_bottom(width, ups, fill, timing, version)

    def border_separator(self, width: int, ups: tuple[int, ...] = (), downs: tuple[int, ...] = (), fill: float = 1.0, labels: tuple[tuple[str, int], ...] = ()) -> str:
        return self.border.border_separator(width, ups, downs, fill, labels)

    def border_separator_dim(self, width: int, downs: tuple[int, ...] = (), ups: tuple[int, ...] = (), fill: float = 1.0, pill: Pill | None = None, pill_edge: str = 'bottom', labels: tuple[tuple[str, int], ...] = (), label_spans: tuple[tuple[int, int], ...] = ()) -> str:
        return self.border.border_separator_dim(width, downs, ups, fill, pill, pill_edge, labels, label_spans)

    def border_line(self, content: str, width: int, fill: float = 1.0, bg_lead: str = '', bg_trail: str = '', pill_flush: bool = False, right_pill: str = '') -> str:
        return self.border.border_line(content, width, fill, bg_lead, bg_trail, pill_flush, right_pill)

    def path_git(
        self, short_pwd: str, git: GitInfo,
        *, show_path: bool = True, show_commit: bool = True, show_dirty: bool = True,
        show_icons: bool = True,
    ) -> str:
        dirty = ''
        if show_dirty:
            if git.untracked > 0:
                dirty += f'{self.DIRTY}{GLYPH_UNTRACKED}{git.untracked}{RESET}'
            if git.modified > 0:
                dirty += f'{self.DIRTY}*{git.modified}{RESET}'
            if git.deleted > 0:
                dirty += f'{self.DIRTY}-{git.deleted}{RESET}'
            if git.renamed > 0:
                dirty += f'{self.DIRTY}{GLYPH_RENAMED} {git.renamed}{RESET}'
            if dirty:
                dirty = ' ' + dirty
        commit_part = f'{self.LABEL}/{self.R}{self.COMMIT}{git.commit}{self.R}' if show_commit else ''
        # The cwd path is a whole unit: shown in full or omitted entirely (no
        # middle-ellipsis). show_path=False yields the branch-only rung (glyph +
        # arrow + branch) used as a width-degradation step below the path forms.
        path_part = f'{self.PWD}{short_pwd}{self.R} ' if show_path else ''
        # With icons off there is no glyph to reserve the row's usual 2-col
        # left margin -- fall back to a single literal space so the path row
        # lines up with rows that reserve their margin via a fixed-width
        # rjust instead of an icon (e.g. context_line's `fmt_tok(...):>6`).
        glyph_part = f'{GLYPH_FOLDER}  ' if show_icons else ' '

        return (
            f'{self.ICON_PATH}{glyph_part}{path_part}'
            f'{self.LABEL}{self.ARROW}{BOLD}{GLYPH_IN}{self.R}'
            f' {self.BRANCH}{git.branch}{self.R}'
            f'{commit_part}{dirty}'
        )

    def path_glyph_only(self, show_icons: bool = True) -> str:
        """Presence-glyph floor: the folder glyph alone (1 visible column).

        The overflow-safe terminal state of the path ladder — it can never
        exceed the available width or disturb the box border math.
        ``show_icons`` (default on) gates the folder glyph itself; with icons
        hidden there is nothing left to present, so the floor degrades to an
        empty string (0 visible columns).
        """
        if not show_icons:
            return ''
        return f'{self.ICON_PATH}{GLYPH_FOLDER}{self.R}'

    def path_git_compact(self, short_pwd: str, git: GitInfo) -> str:
        return (
            f'{self.ICON_PATH}  {self.PWD}{short_pwd}{self.R}'
            f' {self.LABEL}{self.ARROW}{BOLD}{GLYPH_IN}{self.R}'
            f' {self.BRANCH}{git.branch}{self.R}'
        )

    def fit_path(
        self, short_pwd: str, git: GitInfo, target_w: int,
        *, compact_only: bool = False, show_icons: bool = True,
    ) -> str:
        def fits(s: str) -> bool:
            return _visible_width(s) <= target_w

        # Whole-unit include/omit ladder; first candidate that fits wins.
        # full → drop commit → drop commit+dirty → compact path+branch →
        # branch-only (path omitted) → glyph-only floor. The path is never
        # middle-ellipsized: it is shown in full or dropped whole, and the
        # branch outlives the path. compact_only enters at the compact rung.
        # show_icons gates the leading folder glyph (path_git / glyph-only
        # floor); path_git_compact never carried the glyph, so it is
        # unaffected either way.
        if not compact_only:
            for kwargs in (
                {},
                {'show_commit': False},
                {'show_commit': False, 'show_dirty': False},
            ):
                candidate = self.path_git(short_pwd, git, show_icons=show_icons, **kwargs)
                if fits(candidate):
                    return candidate

        compact = self.path_git_compact(short_pwd, git)
        if fits(compact):
            return compact

        # Path omitted whole, branch retained (glyph + arrow + branch).
        branch_only = self.path_git(
            short_pwd, git, show_path=False, show_commit=False, show_dirty=False,
            show_icons=show_icons,
        )
        if fits(branch_only):
            return branch_only

        # Glyph-only presence floor — 1 visible column, always within target.
        return self.path_glyph_only(show_icons=show_icons)

    def model_colour(self, model_name: str) -> str:
        return self.theme.models[model_key(model_name)].label

    def fill_colour(self, pct: float) -> str:
        if pct >= 90:
            return self.alert
        if pct >= 70:
            return self.warn
        return self.safe

    def elapsed_section(self, elapsed: str, clear_str: str = '', show_icons: bool = True) -> tuple[str, int]:
        """Compose the elapsed-cell content and its visible width.

        When *clear_str* is non-empty (session has been /clear-ed), the cell
        shows the clear timer first — ``[GLYPH_CLEAR  ]<accent>+<clear_str>`` —
        followed by the grey right-justified session timer when *elapsed* is
        also non-empty. Passing ``elapsed=''`` with a non-empty *clear_str*
        gives the clear-only degradation tier (no session timer). ``show_icons``
        gates the leading ``GLYPH_CLEAR`` glyph (matching every other
        number-adjacent icon); the clear/session digits themselves always show,
        signed ``+`` since both are count-up clocks.

        When both *clear_str* and *elapsed* follow their defaults (empty), the
        result is byte-identical to the pre-change single-timer form:
        ``<grey><elapsed rjust 8>``.
        """
        if clear_str:
            sess_part = (
                f'  {self.SESSION}{("+" + elapsed).rjust(8)}{self.R}'
                if elapsed else ''
            )
            glyph_part = f'{GLYPH_CLEAR}  ' if show_icons else ''
            text = f'{glyph_part}{CLR_CYAN}+{clear_str}{RESET}{sess_part}'
            return text, _visible_width(text)
        padded = ('+' + elapsed).rjust(8) if elapsed else elapsed.rjust(8)
        text   = f'{self.SESSION}{padded}{self.R}'
        return text, _visible_width(text)

    def cache_section(self, remaining: float, elapsed_pct: int, show_icons: bool = True) -> tuple[str, int]:
        total_s = int(remaining)
        if total_s >= 3600:
            h   = total_s // 3600
            rem = total_s % 3600
            m   = rem // 60
            sec = rem % 60
            dur = f'{h}:{m:02d}:{sec:02d}'
        else:
            m   = total_s // 60
            sec = total_s % 60
            dur = f'{m:02d}:{sec:02d}'
        colour = self.fill_colour(elapsed_pct)
        glyph_part = f'{GLYPH_CACHE}  ' if show_icons else ''
        text   = f'{glyph_part}{colour}-{dur}{RESET}'
        return text, _visible_width(text)

    def cost_section(self, sess_cost: float, day_cost: float, show_day_stats: bool = True, show_icons: bool = True) -> tuple[str, int]:
        'Top-row cost cell: session cost, plus day cost when day stats are on.'
        cost_icon = f'{self.safe}{ICON_COST}{self.R}  ' if show_icons else ''
        text = f'{cost_icon}{self.COST}${sess_cost:,.2f}{self.R}'
        if show_day_stats:
            text += f'{self.LABEL} / {self.R}{self.day_cost_colour(day_cost)}${day_cost:,.2f}{self.R}'
        return text, _visible_width(text)

    def risk_zone_color(self, tokens: int) -> str:
        if tokens <= 50_000:
            return self.safe
        if tokens <= 80_000:
            return self.yellow
        if tokens <= 150_000:
            return self.warn
        return self.alert

    def day_cost_colour(self, cost: float) -> str:
        if cost > 50:
            return self.alert
        if cost >= 25:
            return self.yellow
        return self.safe

    def model_section_compact(
        self, model_name: str, rate_limits: RateLimits, max_width: int,
        effort_level: str = '', show_icons: bool = True,
    ) -> tuple[str, int]:
        model_clr = self.model_colour(model_name)
        pct_bg    = self._model_bg_pct(effort_level)
        anchor, shift = self._model_anchor_pair(model_name) if pct_bg else ((0, 0, 0), (0, 0, 0))
        pct       = rate_limits.five_hour.used_percentage or 0
        pct_clr   = self.fill_colour(float(pct))
        step      = rainbow_step()
        c_helper  = rainbow_at(step, 9)
        rate_pct  = f'{pct_clr}{float(pct):.1f}%{self.R}'

        rate_with_time = None
        try:
            if rate_limits.five_hour.resets_at:
                resets_at = datetime.fromtimestamp(rate_limits.five_hour.resets_at).astimezone()
                delta = resets_at - datetime.now().astimezone().replace(microsecond=0)
                if delta.total_seconds() > 0:
                    total_s = int(delta.total_seconds())
                    h, rem  = divmod(total_s, 3600)
                    m       = rem // 60
                    time_str       = f'{h}h{m}m' if h else f'{m}m'
                    rate_with_time = f'{rate_pct} {self.COMMIT}{time_str}{self.R}'
        except Exception:
            pass

        def _build(name: str, rate: str) -> tuple[str, int]:
            rate_icon = f'{c_helper}{BOLD}{ICON_LIMIT_5H}{self.R} ' if show_icons else ''
            if pct_bg:
                cells: list[tuple[str, tuple[int, int, int] | None, bool, bool]] = []
                if show_icons:
                    cells.append((GLYPH_MODEL_LIGHT, anchor, False, False))
                    cells.append((' ', anchor, False, False))
                cells.append((' ', anchor, False, False))
                for ch in name:
                    cells.append((ch, anchor, False, False))
                cells.append((' ', anchor, False, False))
                pill_l = pill_gradient_fg(0, 0, len(cells), anchor, shift, pct_bg) + PILL_LEFT
                pill_r = pill_gradient_fg(len(cells), 0, len(cells), anchor, shift, pct_bg) + PILL_RIGHT
                painted = pill_l + paint_bg_span(cells, anchor, shift, pct_bg, self.pill_fg_dark, self.pill_fg_light) + pill_r + RESET
                pw = _visible_width(painted)
                return (
                    f'{painted}'
                    f'{self.LABEL}|{self.R}'
                    f' {rate_icon}{rate}'
                ), pw
            glyph_part = f'{GLYPH_MODEL_LIGHT}  ' if show_icons else ''
            return (
                f'{model_clr}{glyph_part}{name}{self.R}'
                f' {self.LABEL}|{self.R}'
                f' {rate_icon}{rate}'
            ), 0

        if rate_with_time:
            line, pw = _build(model_name, rate_with_time)
            if _visible_width(line) <= max_width:
                return line, pw

        line, pw = _build(model_name, rate_pct)
        if _visible_width(line) <= max_width:
            return line, pw

        base_w      = _visible_width(_build('', rate_pct)[0])
        name_budget = max(3, max_width - base_w - 1)
        return _build(cut_width(model_name, name_budget) + ELLIPSIS, rate_pct)

    def _rate_helpers(self, rate_limits: RateLimits, gap_5h: int = 1, gap_7d: int = 1, show_icons: bool = True) -> tuple[str, str]:
        """Build the 5h and (optional) 7d limit sub-sections.

        ``gap_5h`` / ``gap_7d`` set the inter-stat separator width within each
        section (default 1). The justified top row widens them toward 3 to spend
        section slack as breathing room rather than only outer padding.

        ``show_icons`` (default on) gates the 5h clock and 7d calendar glyphs
        (and their trailing gap) beside the two rate-limit percentages. Widths
        are always measured from the built strings, so callers threading
        ``helper_5h``/``helper_7d`` widths downstream adapt automatically.
        """
        c_helper  = rainbow_at(rainbow_step(), 9)
        icon_5h   = f'{c_helper}{BOLD}{ICON_LIMIT_5H}{self.R}  ' if show_icons else ''
        helper_5h = f'{icon_5h}{self.white_brt}{BOLD}{self.helper(rate_limits.five_hour, gap_5h, show_icons=show_icons)}{self.R}'
        icon_7d   = f'{c_helper}{BOLD}{ICON_LIMIT_7D}{self.R}  ' if show_icons else ''
        seven_day = rate_limits.seven_day
        if seven_day.used_percentage != 0 or seven_day.resets_at != 0:
            seven_clr     = self.fill_colour(float(seven_day.used_percentage or 0))
            seven_pct_str = f'{float(seven_day.used_percentage or 0):.1f}'
            seven_trend   = self.burndown_trend(
                float(seven_day.used_percentage or 0),
                seven_day.resets_at,
                SEVEN_DAY_MINUTES,
                SEVEN_DAY_WARMUP_MINUTES,
                show_icons=show_icons,
            )
            seven_trend_part = f'{" " * gap_7d}{seven_trend}' if seven_trend else ''
            helper_7d = f'{icon_7d}{seven_clr}{seven_pct_str}%{self.R}{seven_trend_part}'
        else:
            # No real/synthesised 7d data at all: render the same "unlimited"
            # glyph the 5h helper() falls back to, instead of omitting the
            # section outright, so 5h/7d fall back consistently.
            helper_7d = f'{icon_7d}{self.COMMIT}{GLYPH_UNLIMITED}{self.R}'
        return helper_5h, helper_7d

    def model_right_section(
        self, model_name: str, model_thinking: str, rate_limits: RateLimits,
        effort_level: str = '', fast_mode: bool = False, show_icons: bool = True,
        *, include_7d: bool = True, model_form: str = 'full',
    ) -> tuple[str, str, str, int]:
        # model_form == 'short': abbreviate to e.g. 'O5-1m (l)' via the pure
        # helpers in render/gradient.py -- keep this a display-only swap so
        # everything below (pill painting, width) is unaffected by the form.
        if model_form == 'short':
            model_name     = model_form_short(model_name)
            model_thinking = thinking_form_short(model_thinking)
        model_clr  = self.model_colour(model_name)
        pct        = self._model_bg_pct(effort_level)
        lead_glyph = GLYPH_BURN_FAST if fast_mode else GLYPH_MODEL_LIGHT

        if pct:
            anchor, shift = self._model_anchor_pair(model_name)
            cells: list[tuple[str, tuple[int, int, int] | None, bool, bool]] = []
            cells.append((' ',          anchor, False, False))   # extra left padding
            if show_icons:
                cells.append((lead_glyph, anchor, False, False))
                cells.append((' ',        anchor, False, False))
            cells.append((' ',         anchor, False, False))
            for ch in model_name:
                cells.append((ch, anchor, False, False))
            if model_thinking:
                cells.append((' ', anchor, False, False))
                cells.append(('(', anchor, False, False))
                for ch in model_thinking:
                    cells.append((ch, anchor, False, True))
                cells.append((')', anchor, False, False))
            cells.append((' ', anchor, False, False))
            pill_l    = pill_gradient_fg(0, 0, len(cells), anchor, shift, pct) + PILL_LEFT
            pill_r    = pill_gradient_fg(len(cells), 0, len(cells), anchor, shift, pct) + PILL_RIGHT
            right_text = pill_l + paint_bg_span(cells, anchor, shift, pct, self.pill_fg_dark, self.pill_fg_light) + pill_r + RESET
        else:
            glyph_part = f' {lead_glyph}  ' if show_icons else '  '
            if model_thinking:
                right_text = f'{model_clr}{glyph_part}{model_name}{self.R} {model_clr}({model_thinking}){RESET} '
            else:
                right_text = f'{model_clr}{glyph_part}{model_name}{self.R} '
            # Trailing space above is deliberate, matching the `pct` pill
            # branch's baked-in trailing padding cell above: without it, this
            # is the rightmost content in the row and its own budget math
            # (build_wide's `pad`) can land on exactly 0 spare columns at
            # certain widths (e.g. justify+ascii at 79-81), landing a digit
            # flush against the closing border. Baking the space in here
            # makes the no-digit-adjacent-to-border invariant hold by
            # construction rather than by relying on `pad` always having
            # slack left over.

        right_w = _visible_width(right_text)

        helper_5h, helper_7d = self._rate_helpers(rate_limits, show_icons=show_icons)
        if not include_7d:
            # Content-driven has_7d gate in _rate_helpers still applies first;
            # this just lets a caller under width pressure force it off too.
            helper_7d = ''

        return helper_5h, helper_7d, right_text, right_w

    def model_right_section_compact(
        self, model_name: str, rate_limits: RateLimits, max_right_width: int,
        effort_level: str = '', show_icons: bool = True,
    ) -> tuple[str, str, int]:
        model_clr = self.model_colour(model_name)
        pct_bg    = self._model_bg_pct(effort_level)
        anchor, shift = self._model_anchor_pair(model_name) if pct_bg else ((0, 0, 0), (0, 0, 0))
        pct       = rate_limits.five_hour.used_percentage or 0
        pct_clr   = self.fill_colour(float(pct))
        rate_text = f'{pct_clr}{float(pct):.1f}%{self.R}'
        try:
            if rate_limits.five_hour.resets_at:
                resets_at = datetime.fromtimestamp(rate_limits.five_hour.resets_at).astimezone()
                delta = resets_at - datetime.now().astimezone().replace(microsecond=0)
                if delta.total_seconds() > 0:
                    trend = self.burndown_trend(
                        float(pct),
                        rate_limits.five_hour.resets_at,
                        FIVE_HOUR_MINUTES,
                        FIVE_HOUR_WARMUP_MINUTES,
                        show_icons=show_icons,
                    )
                    trend_part = f' {trend}' if trend else ''
                    total_s = int(delta.total_seconds())
                    h, rem  = divmod(total_s, 3600)
                    m       = rem // 60
                    time_str = f'{h}h{m}m' if h else f'{m}m'
                    rate_text = f'{rate_text}{trend_part} {self.COMMIT}{time_str}{self.R}'
        except Exception:
            pass

        def _make_right(name: str) -> tuple[str, int]:
            if pct_bg:
                cells: list[tuple[str, tuple[int, int, int] | None, bool, bool]] = []
                if show_icons:
                    cells.append((GLYPH_MODEL_LIGHT, anchor, False, False))
                    cells.append((' ', anchor, False, False))
                cells.append((' ', anchor, False, False))
                for ch in name:
                    cells.append((ch, anchor, False, False))
                cells.append((' ', anchor, False, False))
                pill_l  = pill_gradient_fg(0, 0, len(cells), anchor, shift, pct_bg) + PILL_LEFT
                pill_r  = pill_gradient_fg(len(cells), 0, len(cells), anchor, shift, pct_bg) + PILL_RIGHT
                painted = pill_l + paint_bg_span(cells, anchor, shift, pct_bg, self.pill_fg_dark, self.pill_fg_light) + pill_r + RESET
                return painted, _visible_width(painted)
            glyph_part = f'{GLYPH_MODEL_LIGHT}  ' if show_icons else ''
            text = f'{model_clr}{glyph_part}{name}{self.R}'
            return text, _visible_width(text)

        right_text, right_w = _make_right(model_name)
        if right_w > max_right_width and max_right_width > 0:
            _, base_w = _make_right('')
            budget    = max(3, max_right_width - base_w - 1)
            right_text, right_w = _make_right(cut_width(model_name, budget) + ELLIPSIS)
        return rate_text, right_text, right_w

    def plugins_skills(self, skills_count: int, skills_names: str, plugin_names: str, show_icons: bool = True) -> str:
        step = rainbow_step()
        c_skills = rainbow_at(step, 3)
        c_plugins = rainbow_at(step, 6)
        extras = []
        if skills_count > 0:
            skills_glyph = f'{c_skills}{BOLD}{GLYPH_SKILLS}  {self.R}' if show_icons else ''
            extras.append(f'{skills_glyph}{self.SKILLS}{skills_names}{self.R}')
        if plugin_names:
            plugins_glyph = f'{c_plugins}{BOLD}{GLYPH_PLUGINS}  {self.R}' if show_icons else ''
            extras.append(f'{plugins_glyph}{self.SKILLS}{plugin_names}{self.R}')
        line = f' {self.LABEL}|{self.R} '.join(extras)
        # With icons off, no glyph reserves the row's usual 2-col left
        # margin -- add the same single literal space the path/tokens rows
        # fall back to, so this row's leading value lines up with them.
        return f' {line}' if (line and not show_icons) else line

    def tool_counts_row(self, counts: dict[str, tuple[int, int]], width: int, *, fill: float = 1.0) -> str:
        """Greedy-filled per-tool ``Name main/sub`` counts as a full-width line.

        Entries are ordered by combined ``(main + sub)`` total descending with an
        alphabetical tie-break, painted ``main`` bright / ``/`` dim / ``sub`` faint,
        and filled into the inner content width (``width - 4``) with a 3-space gap.
        When tool TYPES remain unshown an overflow ``+k`` is appended (k = unshown
        type count, never the call sum); the last fitted entry is dropped if needed
        so the marker is never clipped. Returns a single line with no internal ``│``.
        """
        content_w = max(1, width - 4)
        gap       = 3
        items     = sorted(counts.items(), key=lambda kv: (-(kv[1][0] + kv[1][1]), kv[0]))
        total     = len(items)
        shown: list[tuple[str, int]] = []  # (colored, plain_width)
        used = 0
        for name, (main, sub) in items:
            plain = f'{name} {main}/{sub}'
            w     = _visible_width(plain)
            add   = w + (gap if shown else 0)
            if used + add > content_w:
                break
            colored = (
                f'{self.white_brt}{name}{self.R} '
                f'{self.TOK}{main}{self.R}'
                f'{self.LABEL}/{self.R}'
                f'{FAINT}{sub}{self.R}'
            )
            shown.append((colored, w))
            used += add
        parts = [c for c, _ in shown]
        if len(shown) < total:
            # Make room for the +k marker, dropping trailing entries as needed.
            # Each drop turns a shown type into an unshown one, so k recomputes.
            while True:
                k     = total - len(shown)
                mw    = _visible_width(f'+{k}')
                extra = (gap + mw) if shown else mw
                if used + extra <= content_w or not shown:
                    break
                _, w = shown.pop()
                used -= w + (gap if shown else 0)
            k     = total - len(shown)
            parts = [c for c, _ in shown]
            parts.append(f'{self.LABEL}+{k}{self.R}')
        return (' ' * gap).join(parts)

    SUBAGENT_TOK_W = 6  # fmt_tok('999.9K') is 6 chars; reserve to avoid jitter

    def _activity_clr(self, activity: str) -> str:
        'Shell-command text keeps the dim command colour; every other activity text is brighter.'
        return self.CTX_DIM if activity.startswith(SHELL_ACTIVITY_PREFIX) else self.ACTIVITY_BRT

    def _row_activity(self, sub: RunningSubagent) -> str:
        'A row pre-formatted log text when present, else its live activity.'
        return sub.log_text or agent_status_text(sub.last_activity)

    def _subagent_desc_tint(
        self, desc_text: str, desc_max: int, is_done: bool,
    ) -> tuple[str, int]:
        """Truncate + colour-tint a subagent row's description field.

        Shared by `subagent_row`'s anchored and right-aligned branches, which
        differ only in how `desc_max` (the column budget for the description)
        is derived. Returns `(sep_desc, sep_desc_w)`: the rendered
        ' · <description>' segment (empty if there's no room) and its visible
        width (0 when empty).
        """
        if not desc_text or desc_max <= 0:
            return '', 0
        if _visible_width(desc_text) > desc_max:
            desc_text = cut_width(desc_text, desc_max - 1) + '…'  # U+2026 HORIZONTAL ELLIPSIS
        desc_w = _visible_width(desc_text)
        if is_done:
            # Strikethrough the description (not the type/model/token fields)
            # to mark the task itself as finished; SGR-only, applied after
            # truncation so it never perturbs the width math above.
            sep_desc = (
                f' {self.CTX_DIM}·{self.R} '
                f'{self.CTX_DIM}{STRIKE}{ITALIC}{desc_text}{UNSTRIKE}{self.R}'
            )
        else:
            sep_desc = f' {self.LABEL}·{self.R} {self.CTX}{ITALIC}{desc_text}{self.R}'
        return sep_desc, 3 + desc_w

    def _shell_value_clr(self, name: str, c: AgentUsage) -> str:
        if c.unknown_resources and name in ('cpu', 'mem'):
            return self.CTX_DIM
        if name == 'cpu' and c.cpu_percent is not None and c.cpu_percent > SHELL_CPU_WARN_PERCENT:
            return CLR_WARN
        if name == 'mem' and c.rss_kb > SHELL_MEMORY_WARN_MB * 1024:
            return CLR_WARN
        return self.CTX_DIM

    def agent_usage_plan(
        self, usage: dict[str, AgentUsage], opts: ResourceUsageConfig, *, labelled: bool,
    ) -> UsagePlan | None:
        """Column maths for the subagent resource columns, or None when nothing would show.

        Same number formats, gap and warn thresholds as the shell commands section.
        Column widths follow the widest value (or label, when labels are on).
        With labels on, an empty `usage` still yields the label-width columns, so
        a main-only agent row keeps the same labelled columns as a cohort row.
        """
        if not usage and not labelled:
            return None
        agents = list(usage.values())
        specs: tuple[tuple[str, bool, Callable[[AgentUsage], str]], ...] = (
            ('cpu',  opts.cpu != 'disabled' and (not agents or any(u.cpu_percent is not None or u.unknown_resources for u in agents)),
             lambda u: UNKNOWN_VALUE if u.unknown_resources else f'{u.cpu_percent:.0f}%' if u.cpu_percent is not None else ''),
            ('mem',  opts.memory != 'disabled', lambda u: UNKNOWN_VALUE if u.unknown_resources else _fmt_rss(u.rss_kb)),
            ('time', opts.elapsed != 'disabled', lambda u: fmt_duration(u.elapsed_s)),
        )
        fields = []
        for name, on, fmt in specs:
            if on:
                vals = {aid: fmt(u) for aid, u in usage.items()}
                fields.append((
                    name,
                    max([_visible_width(name) if labelled else 0]
                        + [_visible_width(v) for v in vals.values()]),
                    vals,
                ))
        if not fields:
            return None
        cells = {
            aid: (' ' * SHELL_COL_GAP).join(
                f'{self._shell_value_clr(name, u)}{vals[aid].rjust(w)}{self.R}' for name, w, vals in fields)
            for aid, u in usage.items()
        }
        inner_w = sum(w for _, w, _ in fields) + SHELL_COL_GAP * (len(fields) - 1)
        return UsagePlan(SHELL_COL_GAP + inner_w, cells, ' ' * inner_w, [(n, w) for n, w, _ in fields])

    def command_row(
        self,
        stem: str,
        command: str,
        *,
        last: bool,
        content_width: int,
        stats_w: int,
        resource: str,
        resource_w: int,
        dur_w: int,
    ) -> str:
        """One background command line under its owning agent.

        Left: the duration gutter (blank) and `stem`, the tree's continuing
        vertical runs (already coloured). The cpu/mem/time block and the
        command cell then sit at the same columns `subagent_row` gives an
        agent row with the same `stats_w` and `resource_w`. The command cell
        is `├╌ bg[command]` (`└╌` for the owner's `last` line). A command that
        does not fit is cut inside the brackets: `bg[comm…]`.
        """
        line = f'{" " * dur_w} {stem}'
        line += ' ' * max(0, stats_w - _visible_width(line))
        if resource_w and content_width - _visible_width(line) >= resource_w:
            line += f'{" " * SHELL_COL_GAP}{resource}'
        act_w = content_width - _visible_width(line) - SUBAGENT_STATS_ACTIVITY_GAP
        if act_w > 0:
            line += f' {self.LABEL}{MIDDLE_DOT}{self.R} {self._command_cell(command, act_w, last=last)}'
        return line + ' ' * max(0, content_width - _visible_width(line))

    def _command_cell(self, command: str, width: int, *, last: bool) -> str:
        'The `└╌ bg[command]` cell of a background command line, at most `width` columns.'
        elbow = f'{"└" if last else "├"}{BOX_H_DASH2}'
        head  = f'{elbow} {SHELL_BG_LABEL}['
        room  = width - _visible_width(head) - 1  # closing bracket
        text  = _cap_text(command)
        if room < 1:  # no room for the brackets: plain cut
            return f'{self.CTX_DIM}{fit_activity(f"{head}{text}]", "", width)}{self.R}'
        if _visible_width(text) > room:
            text = cut_width(text, room - 1) + ELLIPSIS
        return (f'{CLR_GREY_DIM}{elbow}{self.R} {self.LABEL}{SHELL_BG_LABEL}{self.R}'
                f'{self.CTX_DIM}[{text}]{self.R}')

    def subagent_row(
        self,
        sub: RunningSubagent,
        content_width: int,
        *,
        twoline: bool = False,
        session_inout: int = 0,
        stats_col: int | None = None,
        tree_prefix: str = '',
        tree_depth: int | None = None,
        tree_single: bool = False,
        tree_desc_col: int | None = None,
        tree_activity_col: int | None = None,
        tree_model_w: int | None = None,
        tree_lines_w: int | None = None,
        tree_dur_w: int | None = None,
        lines: tuple[int, int] | None = None,
        oneline_name_w: int | None = None,
        oneline_model_w: int | None = None,
        oneline_lines_w: int | None = None,
        resource: str = '',
        resource_w: int = 0,
    ) -> str:
        """One agent row: two-line / tree form when `twoline`, else the one-line collapse.

        `content_width` is the full row width; `stats_col`, `tree_desc_col` and
        `tree_activity_col` are absolute offsets from the row start (see
        `layout.tree_columns`). The tree elbow in `tree_prefix` renders inline,
        `<time> <elbow> <name>`, so it is part of the front-field budget.
        `resource` is the styled cpu/mem/time cell; `resource_w` includes its
        leading gap.
        """
        state         = self._row_state(sub, content_width, tree_prefix, tree_depth, tree_dur_w)
        resource_cell = _Cell(resource, resource_w)
        if twoline:
            tree = _TreeColumns(
                stats_col, tree_single, tree_desc_col, tree_activity_col, tree_model_w, tree_lines_w,
            )
            return self._twoline_row(state, sub, tree, lines, resource_cell)
        cohort = _OnelineColumns(oneline_name_w, oneline_model_w, oneline_lines_w)
        return self._oneline_row(state, sub, cohort, lines, resource_cell)

    def _row_state(
        self,
        sub: RunningSubagent,
        content_width: int,
        tree_prefix: str,
        tree_depth: int | None,
        tree_dur_w: int | None,
    ) -> _RowState:
        'The values both forms of `subagent_row` derive from the agent itself.'
        # Depth 0 (direct children of the never-rendered main thread) is bold,
        # deeper tree rows regular, flat rows (no depth) italic. The depth is
        # passed in: every tree prefix starts with an elbow, so the glyph alone
        # cannot tell the depths apart.
        if tree_depth == 0:
            name_style = BOLD
        elif tree_depth is None:
            name_style = ITALIC
        else:
            name_style = ''
        now       = time.time()
        status    = subagent_status(sub)
        is_done   = subagent_is_terminal(status)
        run_count = getattr(sub, 'run_count', 0)
        # Pad the timer to the cohort's measured width (see
        # `layout.tree_duration_width`): past one hour it grows from `M:SS` to
        # `H:MM:SS` and would shift that row's columns right of its siblings.
        dur_s = subagent_dur_str(sub, now)
        if tree_dur_w:
            dur_s = dur_s.rjust(tree_dur_w)
        # Display form keeps any bracketed context-size suffix (e.g. 'sonnet[1m]')
        # from agent frontmatter; colour lookup still keys off the bare family.
        short_model = model_display(sub.model)
        model_clr   = self.model_colour(sub.model)
        ctx_clr     = self.risk_zone_color(sub.total_input)
        c_marker    = rainbow_at(rainbow_step(), 12)
        # Shared with layout's column-width measurement, capped the same way so
        # one pathological agent type cannot push the other columns off the row.
        type_text = subagent_type_label(sub)
        if _visible_width(type_text) > SUBAGENT_NAME_MAX:
            type_text = cut_width(type_text, SUBAGENT_NAME_MAX - 1) + ELLIPSIS
        prefix_w = _visible_width(tree_prefix)
        return _RowState(
            content_width = content_width,
            status        = status,
            is_done       = is_done,
            is_resumed    = (not is_done) and (getattr(sub, 'resumed', False) or run_count >= 1),
            # SGR 9 is zero-width, so `mark` is applied at paint time only and
            # never shifts the width math. Glyphs, elbows and padding stay plain.
            mark          = strike if is_done else str,
            done_clr      = self.safe if status == 'completed' else self.alert,
            name_style    = name_style,
            dur_s         = dur_s,
            type_text     = type_text,
            short_model   = short_model,
            model_clr     = model_clr,
            ctx_clr       = ctx_clr,
            resume_clr    = c_marker,
            # `tree_prefix` carries its own colour codes and resets, so it is used as-is.
            elbow         = tree_prefix if prefix_w else '',
            prefix_w      = prefix_w,
        )

    def _name_cell(self, state: _RowState, name: str) -> str:
        '`<time> <elbow><name>`: a finished row greys and strikes the frozen timer and the name.'
        if state.is_done:
            return (f'{self.CTX_DIM}{state.mark(state.dur_s)}{self.R} '
                    f'{state.elbow}{self.CTX_DIM}{state.name_style}{state.mark(name)}{self.R}')
        return f'{self.CTX}{state.dur_s}{self.R} {state.elbow}{self.SKILLS}{state.name_style}{name}{self.R}'

    def _mid_marker(self, state: _RowState) -> str:
        """The one-column name/model separator, which doubles as the run-state marker.

        '✓'/'✗' when finished (never struck, so pass-vs-fail stays readable),
        '↺' on a resumed run, a plain '·' while running.
        """
        if state.is_done:
            return f'{state.done_clr}{subagent_marker_glyph(state.status)}{self.R}'
        if state.is_resumed:
            return f'{state.resume_clr}{BOLD}{GLYPH_SUBAGENT_RESUME}{self.R}'
        return f'{self.LABEL}{MIDDLE_DOT}{self.R}'

    def _twoline_front(self, state: _RowState, tree: _TreeColumns) -> _Cell:
        """Line 1's front field: `<time> <elbow> <name>`, plus `<marker> <model>` in tree-single mode.

        Tree-single pads the model to the cohort's widest label (`model_w`);
        outside it the model stays in the stats cluster.
        """
        front_model_gap = 3 if tree.single else 0  # ' X ' marker/separator before the model field
        front_model_str = ''
        if tree.single:
            front_model_str = pad_right(state.short_model, tree.model_w) if tree.model_w else state.short_model
        front_model_w = _visible_width(front_model_str)
        # dur_s is NOT fixed-width ('3m36s' is 5 chars, '40m23s' is 6): measure it.
        dur_w     = _visible_width(state.dur_s)
        type_text = state.type_text
        front_w   = (dur_w + 1 + state.prefix_w + _visible_width(type_text)
                     + front_model_gap + front_model_w)
        # Tree view: pad the type field so every row's ' · description' starts at
        # the same column regardless of prefix depth or type-name length.
        if tree.desc_col is not None:
            front_w = max(front_w, tree.desc_col - 1)  # -1: leading space of ' · '
            type_text = pad_right(type_text, max(
                0, front_w - dur_w - 1 - state.prefix_w - front_model_gap - front_model_w,
            ))
        front_c = self._name_cell(state, type_text)
        if tree.single:
            model_field_clr = self.CTX_DIM if state.is_done else state.model_clr
            front_c += f' {self._mid_marker(state)} {model_field_clr}{state.mark(front_model_str)}{self.R}'
        return _Cell(front_c, front_w)

    def _stats_width(self, tree: _TreeColumns, front_w: int, target_w: int) -> int:
        """The column the stats cluster right-aligns to on line 1.

        Tree-single leaves a log column to the cluster's right, so the cohort's
        log text starts at one offset; other forms flush to the content width.
        """
        if not tree.single:
            return target_w
        if tree.activity_col is not None:
            # Caller-anchored: the ' · ' separator lands the log text at activity_col.
            return max(front_w + 1, min(target_w, tree.activity_col - SUBAGENT_STATS_ACTIVITY_GAP))
        # No cohort anchor: size the reserve off the pre-prefix width so its
        # position is identical at every tree depth.
        activity_reserve = min(48, target_w // 3)
        return max(front_w + 1, target_w - activity_reserve)

    def _lines_field(
        self, state: _RowState, tree: _TreeColumns, lines: tuple[int, int] | None,
    ) -> str:
        """The `<read> / <changed>` field of the two-line stats cluster, '' when omitted.

        A zero or missing side is blank at the width its value would take. Tree-
        single always keeps the field so cohort rows stay aligned; the flat form
        drops it when the agent has no lines at all.
        """
        read_lc, changed_lc = lines if lines is not None else (0, 0)
        if tree.single:
            # `lines_w` is the cohort's measured max (`layout.tree_lines_width`);
            # 5 is fmt_tok_fixed's guaranteed ceiling.
            lines_w = tree.lines_w if tree.lines_w is not None else 5
            read_s, changed_s = fmt_lines_pair(read_lc, changed_lc, width=lines_w, fixed=True)
        else:
            if lines is None or not (read_lc or changed_lc):
                return ''
            read_s, changed_s = fmt_lines_pair(read_lc, changed_lc, fixed=True)
        read_part    = read_s if (lines is not None and read_lc) else ' ' * _visible_width(read_s)
        changed_part = changed_s if (lines is not None and changed_lc) else ' ' * _visible_width(changed_s)
        return f'{state.mark(read_part)} / {state.mark(changed_part)}'

    def _stats_cluster(
        self,
        state: _RowState,
        sub: RunningSubagent,
        tree_single: bool,
        lines_field: str,
        show_model: bool,
    ) -> str:
        """The dot-led stats cluster: '· tok · lines' in tree-single, else '· lines · tok · model'.

        `render.metrics.subagent_cluster_field_offsets` mirrors this order for
        the header-label anchors. The lines field takes the log column's grey,
        not the token count's risk-zone tint.
        """
        d = self.CTX_DIM if state.is_done else self.LABEL
        # `fmt_tok_fixed` (3 significant figures, at most 5 chars) keeps every
        # row's token reading the same width.
        tok_field = fmt_tok_fixed(sub.total_input).rjust(5)
        tok_clr   = d if state.is_done else state.ctx_clr
        tok       = f'{tok_clr}{state.mark(tok_field)}{self.R}'
        loc       = [f'{self.CTX_DIM}{lines_field}{self.R}'] if lines_field else []
        if tree_single:
            fields = [tok, *loc]
        else:
            fields = [*loc, tok]
            if show_model:
                model_clr_use = d if state.is_done else state.model_clr
                fields.append(f'{model_clr_use}{state.mark(pad_left(state.short_model, 6))}{self.R}')
        dot = f'{MIDDLE_DOT} '
        sep = f' {d}{dot}{self.R}'
        return f'{d}{dot}{self.R}' + sep.join(fields)

    def _describe_and_cluster(
        self,
        state: _RowState,
        sub: RunningSubagent,
        tree: _TreeColumns,
        lines: tuple[int, int] | None,
        front: _Cell,
    ) -> str:
        """Line 1 up to the stats cluster: front, description, cluster.

        The cluster anchors at `stats_col` when its protected floor fits to the
        right of it, else right-aligns. The description truncates first.
        """
        stats_w     = self._stats_width(tree, front.width, state.content_width)
        lines_field = self._lines_field(state, tree, lines)

        def build_cluster(show_model: bool) -> str:
            return self._stats_cluster(state, sub, tree.single, lines_field, show_model)

        # Tree-single has no floor: its model lives in the front field.
        floor_w   = 0 if tree.single else _visible_width(build_cluster(False))
        stats_col = tree.stats_col
        desc_text = sub.description or ''

        if stats_col is not None and (stats_w - stats_col) >= floor_w:
            avail   = stats_w - stats_col  # slack to the right of the anchor
            cluster = _best_fit_cluster(build_cluster, lambda cand: _visible_width(cand) <= avail)
            # The description stops before the stats column with a 1-col gap.
            desc_max = stats_col - front.width - 3 - 1  # ' · ' is 3 cols
            sep_desc, sep_desc_w = self._subagent_desc_tint(desc_text, desc_max, state.is_done)
            pad1  = max(1, stats_col - front.width - sep_desc_w)
            line1 = f'{front.text}{sep_desc}{" " * pad1}{cluster}'
            return line1 + ' ' * max(0, stats_w - _visible_width(line1))

        cluster = _best_fit_cluster(
            build_cluster,
            lambda cand: front.width + 1 + _visible_width(cand) <= stats_w,
        )
        cluster_w = _visible_width(cluster)
        desc_max  = stats_w - front.width - cluster_w - 1 - 3  # 1-col gap + ' · '
        sep_desc, sep_desc_w = self._subagent_desc_tint(desc_text, desc_max, state.is_done)
        pad1 = max(1, stats_w - front.width - sep_desc_w - cluster_w)
        return f'{front.text}{sep_desc}{" " * pad1}{cluster}'

    def _twoline_row(
        self,
        state: _RowState,
        sub: RunningSubagent,
        tree: _TreeColumns,
        lines: tuple[int, int] | None,
        resource: _Cell,
    ) -> str:
        'Duration-first line 1, then either the tree-single log column or a second log line.'
        front = self._twoline_front(state, tree)
        line1 = self._describe_and_cluster(state, sub, tree, lines, front)
        if tree.single:
            return self._append_log_column(state, sub, line1, resource)
        return f'{line1}\n{self._continuation_line(state, sub)}'

    def _append_log_column(
        self, state: _RowState, sub: RunningSubagent, line1: str, resource: _Cell,
    ) -> str:
        """Tree-single: append the resource cell and the log column after the stats cluster.

        The log is the last elastic field. Its ' · ' separator is drawn even when
        the log is blank, so the column stays continuous down the cohort, and is
        omitted when the row has no room for it.
        """
        target_w = state.content_width
        gap      = SUBAGENT_STATS_ACTIVITY_GAP
        dot_clr  = self.CTX_DIM if state.is_done else self.LABEL
        if resource.width and target_w - _visible_width(line1) >= resource.width:
            line1 = f'{line1}{" " * SHELL_COL_GAP}{resource.text}'
        avail_act = target_w - _visible_width(line1)
        if avail_act >= gap:
            activity = self._row_activity(sub)
            act_clr  = self._activity_clr(activity)
            activity = fit_activity(activity, sub.log_suffix, avail_act - gap)
            if state.is_done:
                activity = _strike_activity(activity)  # after truncation
            line1 = f'{line1} {dot_clr}{MIDDLE_DOT}{self.R} {act_clr}{activity}{self.R}'
        return line1 + ' ' * max(0, target_w - _visible_width(line1))

    def _continuation_line(self, state: _RowState, sub: RunningSubagent) -> str:
        'Line 2: the log only, indented by the tree prefix so it sits under the front field.'
        target_w2 = max(1, state.content_width - state.prefix_w)
        avail2    = max(0, target_w2 - 6)  # '   '(3) + └ + '  '(2)
        activity  = self._row_activity(sub)
        act_clr2  = self._activity_clr(activity)
        activity  = fit_activity(activity, sub.log_suffix, avail2)
        left2_w   = 6 + _visible_width(activity)  # measured before the strike
        if state.is_done:
            activity = _strike_activity(activity)  # after truncation
        left2 = (
            f'   {self.CTX_DIM}{GLYPH_CONTINUATION}{self.R}  '
            f'{act_clr2}{activity}{self.R}'
        )
        line2 = f'{left2}{" " * max(0, target_w2 - left2_w)}'
        return f'{" " * state.prefix_w}{line2}' if state.prefix_w else line2

    def _oneline_front(
        self, state: _RowState, sub: RunningSubagent, cohort: _OnelineColumns,
    ) -> _Cell:
        """`<time> <elbow> <name> <marker> <model> · <tok>`, never wider than the row.

        Name and model are fixed-width fields sized to the cohort's widest. Under
        width pressure the name field shrinks first (floor 8), then the model
        field, from cohort-wide inputs only, so rows stay column-aligned.
        """
        target_w = state.content_width
        dot_clr  = self.CTX_DIM if state.is_done else self.LABEL
        tok_clr  = self.CTX_DIM if state.is_done else state.ctx_clr
        tok      = fmt_tok_fixed(sub.total_input).rjust(5)
        tok_w    = 3 + 5  # ' · ' + fixed 5-wide tok field

        type_text     = state.type_text
        name_field_w  = cohort.name_w or (state.prefix_w + _visible_width(type_text))
        model_field_w = cohort.model_w or _visible_width(state.short_model)
        over = (_visible_width(state.dur_s) + 1 + name_field_w + 3 + model_field_w
                + tok_w - target_w)
        if over > 0:
            shrink        = min(over, max(0, name_field_w - 8))  # 8: name floor
            name_field_w -= shrink
            over         -= shrink
        if over > 0:
            model_field_w = max(1, model_field_w - over)
        avail_type = max(1, name_field_w - state.prefix_w)
        if _visible_width(type_text) > avail_type:
            type_text = cut_width(type_text, avail_type - 1) + ELLIPSIS
        type_text = pad_right(type_text, avail_type)
        if _visible_width(state.short_model) > model_field_w:
            model_field = cut_width(state.short_model, max(1, model_field_w - 1)) + ELLIPSIS
        else:
            model_field = pad_right(state.short_model, model_field_w)

        model_clr = self.CTX_DIM if state.is_done else state.model_clr
        front = self._name_cell(state, type_text)
        front += (f' {self._mid_marker(state)} {model_clr}{state.mark(model_field)}{self.R}'
                  f' {dot_clr}{MIDDLE_DOT}{self.R} {tok_clr}{state.mark(tok)}{self.R}')
        width = _visible_width(front)
        if width > target_w:
            front = _middle_ellipsis(front, target_w)
            width = _visible_width(front)
        return _Cell(front, width)

    def _add_oneline_loc(
        self,
        state: _RowState,
        front: _Cell,
        lines: tuple[int, int] | None,
        lines_w: int | None,
    ) -> _Cell:
        """Append the lines read/changed pair when it fits past the front.

        No column is reserved for it, but once it fits it is placed before the
        log, so the log is the field that loses the slack.
        """
        read_lc, changed_lc = lines if lines is not None else (0, 0)
        if lines is None or not (read_lc or changed_lc):
            return front
        width_n = lines_w if lines_w is not None else 0
        read_s, changed_s = fmt_lines_pair(read_lc, changed_lc, width=width_n, fixed=True)
        loc_field   = f'{state.mark(read_s)} / {state.mark(changed_s)}'
        loc_field_w = _visible_width(loc_field)
        if state.content_width - front.width - 3 < loc_field_w:  # 3: ' · '
            return front
        dot_clr = self.CTX_DIM if state.is_done else self.LABEL
        return _Cell(
            f'{front.text} {dot_clr}{MIDDLE_DOT}{self.R} {self.CTX_DIM}{loc_field}{self.R}',
            front.width + 3 + loc_field_w,
        )

    def _oneline_log(self, state: _RowState, sub: RunningSubagent, used_w: int) -> _Cell:
        'The trailing log segment: running agents only, and only with 12 or more columns free.'
        if state.is_done:
            return _Cell('', 0)
        avail = state.content_width - used_w - 3  # ' · '
        if avail < 12:
            return _Cell('', 0)
        activity = self._row_activity(sub)
        act_clr  = self._activity_clr(activity)
        activity = fit_activity(activity, sub.log_suffix, avail)
        if not activity:
            return _Cell('', 0)
        return _Cell(
            f' {self.LABEL}{MIDDLE_DOT}{self.R} {act_clr}{activity}{self.R}',
            3 + _visible_width(activity),
        )

    def _oneline_row(
        self,
        state: _RowState,
        sub: RunningSubagent,
        cohort: _OnelineColumns,
        lines: tuple[int, int] | None,
        resource: _Cell,
    ) -> str:
        'The narrow/medium collapse: front, lines pair, resource cell, then the elastic log.'
        front = self._oneline_front(state, sub, cohort)
        front = self._add_oneline_loc(state, front, lines, cohort.lines_w)
        if resource.width and state.content_width - front.width >= resource.width:
            front = _Cell(f'{front.text}{" " * SHELL_COL_GAP}{resource.text}', front.width + resource.width)
        log = self._oneline_log(state, sub, front.width)
        pad = max(0, state.content_width - front.width - log.width)
        return f'{front.text}{log.text}{" " * pad}'

    def workflow_header(self, run: RunningWorkflow, content_width: int) -> str:
        """Group header for a workflow run.

        With a known phase list the header renders the phases inline as a
        dot-separated trail — ``▸  <name>  P1 · ❯P2 · P3`` — where the phase
        matching ``run.phase`` is highlighted (SKILLS colour, ``❯`` prefix) and
        the rest dimmed; an empty ``run.phase`` (live run) dims all of them with
        no marker. Without a phase list it falls back to the ``[<phase>]``
        bracket form (omitted when no phase is known).

        The name keeps a minimum width: when the phase trail is wide the trail
        itself is truncated with ``…`` before the name shrinks below that floor.
        The whole line is clamped to ``content_width`` as a final safety net.
        """
        step  = rainbow_step()
        c_hdr = rainbow_at(step, 4)
        glyph_w = 3  # ▸ + two spaces

        if run.phases:
            phase_seg = self._workflow_phase_list(run)
            # Reserve a name floor so a long phase trail truncates first.
            name_floor = min(_visible_width(run.name), WF_NAME_MIN)
            trail_max  = content_width - glyph_w - name_floor - WF_PHASE_GAP
            if _visible_width(phase_seg) > max(0, trail_max):
                phase_seg = _middle_ellipsis(phase_seg, max(1, trail_max))
            phase_seg = f'  {phase_seg}'
        elif run.phase:
            phase_seg = f'  {self.LABEL}[{self.R}{self.CTX}{run.phase}{self.R}{self.LABEL}]{self.R}'
        else:
            phase_seg = ''

        name_max = max(1, content_width - glyph_w - _visible_width(phase_seg))
        name     = _middle_ellipsis(run.name, name_max)
        line     = f'{c_hdr}{BOLD}{GLYPH_WF_HEADER}{self.R}  {self.SKILLS}{name}{self.R}{phase_seg}'
        if _visible_width(line) > content_width:
            line = _middle_ellipsis(line, content_width)
        return line

    def _workflow_phase_list(self, run: RunningWorkflow) -> str:
        """Dot-separated phase trail: current phase highlighted, rest dimmed.

        The current phase (``run.phase``) gets the SKILLS colour and a ``❯``
        marker; every other phase — and all phases when ``run.phase`` is empty —
        renders in ``CTX_DIM``. Separator dots are dim throughout.
        """
        sep   = f' {self.CTX_DIM}{WF_PHASE_DOT}{self.R} '
        parts = []
        for title in run.phases:
            if run.phase and title == run.phase:
                parts.append(f'{self.SKILLS}{GLYPH_WF_CURRENT}{title}{self.R}')
            else:
                parts.append(f'{self.CTX_DIM}{title}{self.R}')
        return sep.join(parts)

    def workflow_summary(
        self, run: RunningWorkflow, content_width: int, *, hidden_agents: int = 0, show_icons: bool = True,
    ) -> str:
        """Summary footer for a workflow run: ``└  N agents · M done · <tok>``.

        ``hidden_agents`` (agents beyond the per-run cap) appends ``+K hidden``.
        Token total is the run's aggregate from the per-agent transcript parse.
        ``show_icons`` (default on) gates the leading corner glyph beside the
        ``N agents`` count; the rest of the line (all number-bearing) is
        unaffected since it carries no other glyphs.
        """
        step  = rainbow_step()
        c_sum = rainbow_at(step, 7)
        sep   = f' {self.LABEL}{MIDDLE_DOT}{self.R} '
        parts = [
            f'{self.CTX}{run.agent_count}{self.R} {self.LABEL}agents{self.R}',
            f'{self.CTX}{run.done_count}{self.R} {self.LABEL}done{self.R}',
            f'{self.CTX}{fmt_tok(run.total_tokens)}{self.R}',
        ]
        if hidden_agents > 0:
            parts.append(f'{self.LABEL}+{hidden_agents} hidden{self.R}')
        lead = f'{c_sum}{GLYPH_WF_SUMMARY}{self.R}  ' if show_icons else ''
        line = f'{lead}{sep.join(parts)}'
        if _visible_width(line) > content_width:
            line = _middle_ellipsis(line, content_width)
        return line

    def task_row(self, tasks: TaskList, content_width: int, *, compact: bool = False) -> list[str]:
        step    = rainbow_step()
        c_glyph = rainbow_at(step, 9)
        done    = tasks.completed
        total   = tasks.total
        count_s = f'{done}/{total}'
        now     = time.time()

        DIM = self.TOK_DIM  # dim grey for frozen timers + collapse lines
        BRT = self.CTX      # accent for the active task (stays lighter than white_brt on light themes)

        glyph_s = f'{c_glyph}{BOLD}{GLYPH_TASKS}{self.R}'
        count_p = f'{self.SKILLS}{count_s}{self.R}'

        # --- compact branch (narrow): glyph + done/total on the left, the active
        # task's live timer right-anchored to the content edge. The header is a
        # lone row (no per-task checklist below it to column-align against), so
        # the timer fills the otherwise-dead trailing space as a second anchor,
        # reading like the subagent rows. Falls back to the bare left cluster
        # when no task is actively timing.
        if compact:
            head   = f'{glyph_s}  {count_p}'
            active = tasks.active
            if active is None or active.started_at is None:
                return [head]
            live    = fmt_duration(now - active.started_at)
            right   = f'{BRT}{BOLD}{live}{self.R}'
            right_w = _visible_width(right)
            head_w  = _visible_width(head)
            # Reserve the floor gap; if left + gap + timer would overflow the
            # content width, truncate the left cluster with a middle ellipsis so
            # the timer stays flush right and the row never overruns the border.
            if head_w + TASK_HEADER_RIGHT_GAP_MIN + right_w > content_width:
                head   = _middle_ellipsis(head, max(1, content_width - TASK_HEADER_RIGHT_GAP_MIN - right_w))
                head_w = _visible_width(head)
            mid = max(TASK_HEADER_RIGHT_GAP_MIN, content_width - head_w - right_w)
            return [f'{head}{" " * mid}{right}']

        # --- full-list branch (wide/medium): header + windowed items ---
        elapsed   = total_elapsed(tasks, now)
        elapsed_s = fmt_duration(elapsed) if elapsed is not None else ''

        win = select_window(tasks)

        # Per-item timer strings (plain, for column-width maths), glyphs and
        # the 1-indexed task-number prefix. The number is kept separate from the
        # subject so it can be tinted like the glyph/timer (not the subject), and
        # it lets the window stay legible without `+N done` / `+N more` lines.
        rows: list[tuple[str, str, str, str]] = []  # (glyph, num, subject, timer_plain)
        for t in win.items:
            if t.status == 'completed':
                glyph = GLYPH_TASK_DONE
                subj  = t.subject
                timer = ''
                if t.started_at is not None and t.completed_at is not None:
                    timer = fmt_duration(t.completed_at - t.started_at)
            elif t.status == 'in_progress':
                glyph = GLYPH_TASK_ACTIVE
                subj  = t.active_form or t.subject
                timer = fmt_duration(now - t.started_at) if t.started_at is not None else ''
            else:
                glyph = GLYPH_TASK_PENDING
                subj  = t.subject
                timer = ''
            rows.append((glyph, f'{t.id}. ', subj, timer))

        # Fixed leading timer column = widest shown timer string, also covering
        # the header's Total Elapsed so the per-task timers right-align under it.
        timer_w = max(
            (_visible_width(tm) for *_, tm in rows if tm),
            default=0,
        )
        timer_w = max(timer_w, _visible_width(elapsed_s))

        # Header order: Total Elapsed first (right-aligned in the timer column so
        # it lines up with the per-task timers below), then glyph + done/total
        # count. The leading elapsed is omitted when never started.
        if elapsed_s:
            head_pad = ' ' * max(0, timer_w - _visible_width(elapsed_s))
            head     = f'{head_pad}{DIM}{elapsed_s}{self.R} {glyph_s}  {count_p}'
        else:
            head = f'{glyph_s}  {count_p}'

        # Inner content width supplied by the builder (the box's content area
        # at full width, or a narrower side-by-side left-column width). Item
        # rows are laid out to exactly this width so subjects truncate to fit.
        inner_w = content_width

        out: list[str] = [head]

        # Layout per item: [timer column] + gap + glyph(1) + '  ' + number + subject.
        # The timer column is a fixed leading width (`timer_w`), right-aligned
        # within itself so digits line up; a `gap` separates it from the glyph,
        # and two spaces separate the glyph from the task number. Pending/untimed
        # rows leave the timer column blank. The number+subject share a fixed
        # field width (the number always shown, the subject padded/truncated) so
        # all item rows share one total visible width.
        gap         = 1 if timer_w else 0
        field_w     = max(1, inner_w - 3 - gap - timer_w)  # col + gap + glyph + '  '

        for (glyph, num, subj, timer), t in zip(rows, win.items):
            if t.status == 'completed':
                g_clr  = DIM
                tm_clr = DIM
            elif t.status == 'in_progress':
                g_clr  = BRT + BOLD
                tm_clr = BRT + BOLD
            else:
                g_clr  = DIM
                tm_clr = ''

            avail = max(1, field_w - _visible_width(num))
            sw    = _visible_width(subj)
            if sw > avail:
                # Single-side ellipsis truncation by visible width.
                subj = cut_width(subj, avail - 1) + ELLIPSIS
                subj_pad = max(0, avail - _visible_width(subj))
            else:
                subj_pad = avail - sw

            line = ''
            if timer_w:
                tm_pad = max(0, timer_w - _visible_width(timer))
                line += ' ' * tm_pad
                line += f'{tm_clr}{timer}{self.R}' if timer else ' ' * _visible_width(timer)
                line += ' ' * gap
            # Glyph, two spaces, then the number tinted like the glyph/timer and
            # the subject in the standard content colour.
            line += f'{g_clr}{glyph}{self.R}  {g_clr}{num}{self.R}{self.CTX}{subj}{self.R}{" " * subj_pad}'
            out.append(line)

        return out

    RATE_W  = 6
    IN_W    = 6
    CACHE_W = 6
    OUT_W   = 6

    # Per-slot caps (in spaces) for the justify breathing room. Each slot fills
    # from its 1-space minimum toward the cap as slack allows; leftover slack
    # after every cap is met still feeds the rate/sparkline leader (as before).
    JUSTIFY_PAD_CAP = 4

    def tokens_cell(self, sess_in: int, sess_cache: int, sess_out: int, day_in: int, day_cache: int, day_out: int, session_id: str = '', show_day_stats: bool = True, show_icons: bool = True) -> tuple[str, str, str]:
        '''The tokens cell as its (input, cache, output) groups; the caller joins them with spaces.

        ``show_day_stats`` merges session/day per field as ``session/day`` with a
        paired cache parenthetical; off, the groups are session-only.
        '''
        in_active, out_active = TokenRate.recently_active(session_id)
        in_icon = out_icon = ''
        if show_icons:
            in_icon  = f'{ARROW_IN_ACTIVE} '  if in_active  else f'{ARROW_IN_IDLE} '   # both 2 cols
            out_icon = f'{ARROW_OUT_ACTIVE} ' if out_active else f'{ARROW_OUT_IDLE} '  # both 2 cols

        if show_day_stats:
            # `sess_in` is the cell's leading number: rjust'd to IN_W so it has
            # room to grow without shifting every column after it.
            return (
                f'{self.LABEL}{self.BOLDY}{in_icon}{self.R}'
                f'{self.TOK}{fmt_tok(sess_in).rjust(self.IN_W)}{self.R}{self.TOK_DAY_DIM}/{fmt_tok(day_in)}{self.R}',
                f'{self.TOK_DIM}({fmt_tok(sess_cache)}{self.R}'
                f'{self.TOK_DAY_DIM}/{fmt_tok(day_cache)}{self.R}'
                f'{self.TOK_DIM}){self.R}',
                f'{self.LABEL}{self.BOLDY}{out_icon}{self.R}'
                f'{self.TOK}{fmt_tok(sess_out)}{self.R}{self.TOK_DAY_DIM}/{fmt_tok(day_out)}{self.R}',
            )
        return (
            f'{self.LABEL}{self.BOLDY}{in_icon}{self.R}{self.TOK}{fmt_tok(sess_in).rjust(self.IN_W)}{self.R}',
            f'{self.TOK_DIM}({fmt_tok(sess_cache).rjust(self.CACHE_W)}){self.R}',
            f'{self.LABEL}{self.BOLDY}{out_icon}{self.R}{self.TOK}{fmt_tok(sess_out).rjust(self.OUT_W)}{self.R}',
        )

    def lines_cell(self, read: int, changed: int, show_icons: bool = True) -> str:
        '''The lines-of-code cell: session-total lines read and changed.

        With icons off there is no glyph to separate the two counters, so a `/`
        takes its place (the border's `r/w` label centres on it).
        '''
        # fmt_lines_pair's default width=0: a single row, no cohort alignment.
        read_s, changed_s = fmt_lines_pair(read, changed)
        read_icon, changed_icon = '', f' {self.LABEL}/{self.R} '
        if show_icons:
            read_icon    = f'{self.LABEL}{GLYPH_LINES_READ}  {self.R}'
            changed_icon = f'{self.LABEL}  {GLYPH_LINES_CHANGED}  {self.R}'
        return (f'{read_icon}{self.TOK}{read_s}{self.R}'
                f'{changed_icon}{self.TOK}{changed_s}{self.R}')

    def tokens_over_time(self, tok_rate: int, session_id: str, box_width: int, fill: float = 1.0, show_icons: bool = True) -> str:
        """Full-width content line: rate label + live sparkline leader.

        ``session_id`` empty (no
        history available) renders a blank span instead of a sparkline.
        """
        rate_icon    = f'{self.TOK_ICON}{ICON_TOK_RATE}  ' if show_icons else ''
        rate_label   = f'{rate_icon}{self.TOK}{fmt_tok(tok_rate)}{self.R}{self.LABEL} t/m{self.R}'
        rate_label_w = _visible_width(rate_label)

        bar_w = (box_width - 3) - rate_label_w
        if bar_w < 10:
            return rate_label
        if session_id:
            # 1 second per char (D4): span the most recent bar_w seconds, one
            # char each (window == bar_w → 1s buckets). History is
            # oldest→newest, so reverse it to put the newest (live) bucket on
            # the LEFT, next to the t/m label — sparkline_1row dims that
            # now-leftmost cell.
            spark_history = TokenRate.history(session_id, bar_w, float(bar_w))[::-1]
            spark = self.sparkline_1row(spark_history, live=True)
        else:
            spark = ' ' * bar_w
        return f'{rate_label}{spark}'

    def context_bar(self, fill_ratio: float) -> str:
        ratio = min(max(fill_ratio, 0.0), 1.0)
        filled = int(ratio * 30)
        bar_filled = BarChars.FILLED * filled
        bar_empty = BarChars.EMPTY * (30 - filled)
        if ratio >= 0.9:
            color = self.alert
        elif ratio >= 0.7:
            color = self.warn
        else:
            color = self.safe
        return f'{color}{bar_filled}{self.R}{self.BAR_EMPTY}{bar_empty}{self.R}'

    def context_bar_color(self, fill_ratio: float) -> str:
        ratio = min(max(fill_ratio, 0.0), 1.0)
        if ratio >= 0.9:
            return self.alert
        elif ratio >= 0.7:
            return self.warn
        else:
            return self.safe

    _EMPTY_FADE_256 = re.compile(r'\x1b\[38;5;(\d+)m')
    _EMPTY_FADE_RGB = re.compile(r'\x1b\[38;2;(\d+);(\d+);(\d+)m')

    def _empty_fade_colors(self) -> list[str]:
        # 3-step ramp going from a dim shade up to BAR_EMPTY, so the fill→empty
        # seam blends instead of butting a coloured glyph against flat grey.
        # "Dim" is nearer the terminal background, which is darker only on a dark
        # theme: darkening a pale track walks away from the background instead
        # and lands as a dark smudge against the fill. Which side the track is on
        # is BG_LUM_THRESHOLD's question, the same one the pill foreground flip in
        # render/gradient.py asks.
        m = self._EMPTY_FADE_256.search(self.BAR_EMPTY)
        if m:
            n = int(m.group(1))
            # A grey's level *is* its luma, so converting the xterm greyscale
            # index (232..255 → level 8..238) puts this branch on that same scale.
            if 8 + (n - 232) * 10 >= BG_LUM_THRESHOLD:
                return [f'\033[38;5;{min(255, n + k)}m' for k in (6, 4, 2)]
            return [f'\033[38;5;{max(232, n - k)}m' for k in (6, 4, 2)]
        m = self._EMPTY_FADE_RGB.search(self.BAR_EMPTY)
        if m:
            r, g, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
            lum = (r * 299 + g * 587 + b * 114) // 1000
            a = 255 if lum >= BG_LUM_THRESHOLD else 0
            return [
                f'\033[38;2;{int(a + (r - a) * k)};{int(a + (g - a) * k)};'
                f'{int(a + (b - a) * k)}m'
                for k in (0.3, 0.5, 0.7)
            ]
        return [self.BAR_EMPTY] * 3

    def _empty_section(self, empty: int, blend: bool = True) -> str:
        if empty <= 0:
            return ''
        if not blend:
            return f'{self.BAR_EMPTY}{BarChars.EMPTY * empty}'
        fade  = self._empty_fade_colors()
        n     = min(len(fade), empty)
        parts = [f'{fade[i]}{BarChars.EMPTY}' for i in range(n)]
        if empty > n:
            parts.append(f'{self.BAR_EMPTY}{BarChars.EMPTY * (empty - n)}')
        return ''.join(parts)

    def context_bar_colors(self, n: int) -> tuple[list[tuple[int, int, int]], tuple[int, int, int]]:
        """Cell backgrounds of the wide context bar: `n` band colours and the track.

        Bands run along the theme's safe -> warn -> alert colours, adjusted in
        lightness by `band_rgbs`. The track is `BAR_EMPTY`, lifted a little on
        a dark theme so it stays visible there.
        """
        stops = [ansi_rgb(esc) for esc in (self.safe, self.warn, self.alert)]
        track = ansi_rgb(self.BAR_EMPTY)
        lum   = (track[0] * 299 + track[1] * 587 + track[2] * 114) // 1000
        if lum < BG_LUM_THRESHOLD:
            track = mix_rgb(track, (255, 255, 255), 0.10)
        return band_rgbs(stops, track, n), track

    def _context_cells(
        self,
        used:             int,
        bar_w:            int,
        scale:            int,
        soft_limit:       int,
        state_labels:     Sequence[str] | None,
        state_thresholds: Sequence[int] | None,
    ) -> str:
        """The wide context bar: exactly `bar_w` cells with the text drawn on them.

        The bar's length is `scale` tokens (0: unknown, so no fill, percentage,
        markers or word). Markers, band colours and the word use the same token
        positions: `state_thresholds`, or `default_context_positions`. The amount text is at the right end. No
        marker or word is drawn in the amount or in the one blank beside it.

        The fill is measured in eighths of a cell and the leading-edge cell is a
        partial block. A cell holding text or a marker cannot be partial: it is
        filled from half a cell up (the first cell: from any usage). A marker on
        an unfilled cell has the theme's `ctx_marker_unfilled` colour.
        """
        if bar_w <= 0:
            return ''
        chars  = [' '] * bar_w
        amount = fmt_tok(used)
        fill   = 0  # eighths of a cell
        marks: list[int] = []
        positions = tuple(state_thresholds or default_context_positions(soft_limit, scale))
        if scale > 0:
            pct    = f'({used / scale * 100:.0f}%)'
            amount = f'{amount} {pct}'
            if used >= scale:
                fill = bar_w * 8
            elif used > 0:
                fill = max(1, min(used * bar_w * 8 // scale, bar_w * 8 - 1))
            if soft_limit > 0:
                marks = [p * bar_w // scale for p in positions]
        # Markers and the word go in [0, hi); `start` is the amount's.
        start  = max(0, bar_w - len(amount) - 1)
        hi     = start - 1
        marked = {at for at in marks if 0 <= at < hi}
        for at in marked:
            chars[at] = GLYPH_CTX_MARKER

        text: set[int] = set()  # cells holding the word or the amount
        if state_labels and scale > 0 and soft_limit > 0:
            idx    = min(context_state_index(used, positions), len(state_labels) - 1)
            word   = state_labels[idx]
            word_w = _visible_width(word)
            at     = max(marks[idx - 1] if idx else 0, 1)  # one blank before the word
            at     = min(at, hi - word_w)
            if at >= 1:
                text.update(range(at, at + word_w))
                for ch in word:
                    ch_w = _visible_width(ch)
                    if not ch_w:
                        chars[at - 1] += ch
                        continue
                    chars[at:at + ch_w] = [ch, *[''] * (ch_w - 1)]
                    at += ch_w

        span = range(start, min(start + len(amount), bar_w))
        text.update(span)
        for i in span:
            chars[i] = amount[i - start]

        bands, track = self.context_bar_colors(len(positions) + 1)
        parts: list[str] = []
        last = ''
        for i, ch in enumerate(chars):
            if not ch:  # second column of a wide character
                continue
            eighths = min(max(fill - i * 8, 0), 8)
            if 0 < eighths < 8 and (i in text or i in marked):
                eighths = 8 if eighths >= 4 or i == 0 else 0
            band = bands[sum(at <= i for at in marks)]
            bg   = band if eighths == 8 else track
            if 0 < eighths < 8:
                ch, fg = GLYPH_CTX_EIGHTHS[eighths - 1], band
            elif i in marked and i not in text and eighths == 0:
                fg = self.theme.ctx_marker_unfilled
            else:
                fg = text_rgb_on(bg)
            style = SGR_BG_FG_RGB % (*bg, *fg)
            if style != last:
                parts.append(style)
                last = style
            parts.append(ch)
        return f'{"".join(parts)}{self.R}'

    def context_line(
        self,
        ctx:              ContextWindow,
        bar_w:            int,
        scale:            int,
        soft_limit:       int = DEFAULT_SOFT_LIMIT,
        exceeds_200k:     bool = False,
        state_labels:     Sequence[str] | None = None,
        state_thresholds: Sequence[int] | None = None,
        show_icons:       bool = True,
    ) -> str:
        """Wide context cell: `!200K` badge and icon, then a `bar_w`-cell bar.

        `scale` is the token count at the bar's right end (the auto-compact
        window). `state_labels` adds the current state's word; the threshold
        markers are drawn either way. `state_thresholds` overrides the default
        marker positions, in tokens.
        """
        fill_ratio, _ = _ctx_fill_ratio(ctx, soft_limit)
        used          = _ctx_used_tokens(ctx)

        badge = f'{CLR_WARN}!200K{self.R} ' if exceeds_200k else ''
        clr   = self.risk_zone_color(used)
        if fill_ratio >= 1.0:
            clr = BOLD + clr
        icon = f'{clr}{GLYPH_HOURGLASS}{self.R} ' if show_icons else ''
        bar  = self._context_cells(used, bar_w, scale, soft_limit, state_labels, state_thresholds)
        return f'{badge}{icon}{bar}'

    def context_line_compact(
        self,
        ctx: ContextWindow,
        available: int,
        soft_limit: int = DEFAULT_SOFT_LIMIT,
        exceeds_200k: bool = False,
    ) -> str:
        fill_ratio, pct_soft = _ctx_fill_ratio(ctx, soft_limit)
        total_tokens         = _ctx_used_tokens(ctx)

        badge   = f'{CLR_WARN}!200K{self.R} ' if exceeds_200k else ''
        badge_w = 6 if exceeds_200k else 0

        if fill_ratio >= 1.0:
            a      = BOLD + self.risk_zone_color(total_tokens)
            prefix = f'{a}{pct_soft:.0f}%{self.R} '
            bar_w  = max(0, max(4, available - _visible_width(prefix) - 3) - badge_w)
            filled = int(min(fill_ratio, 1.0) * bar_w)
            empty  = max(0, bar_w - filled - (1 if filled < bar_w else 0))
            bar    = f'{self.gradient_bar(filled, bar_w)}{self.R}{a}{BarChars.EMPTY * empty}{self.R}'
            return f' {badge}{prefix}{bar}'

        bar_clr = self.risk_zone_color(total_tokens)
        prefix  = f'{bar_clr}{BOLD}{pct_soft:.0f}%{self.R} '
        bar_w   = max(0, max(4, available - _visible_width(prefix) - 3) - badge_w)
        filled  = int(fill_ratio * bar_w)
        empty   = max(0, bar_w - filled - (1 if filled < bar_w else 0))
        bar     = f'{self.gradient_bar(filled, bar_w)}{self.R}{self._empty_section(empty, blend=filled > 0)}{self.R}'
        return f' {badge}{prefix}{bar}'

    SPEC_GRADIENTS: Sequence[tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]] = [
        ((20, 60, 200),  (30, 200, 180),  (220, 255, 120)),     # Ocean    blue → teal → pale green
        ((60, 20, 160),  (240, 60, 140),  (255, 200, 60)),      # Sunset   indigo → magenta → gold
        ((10, 80, 120),  (120, 220, 40),  (240, 240, 60)),      # Forest   navy → lime → yellow
        ((80, 20, 200),  (240, 100, 220), (255, 200, 160)),     # Lavender purple → hot-pink → peach
        ((140, 20, 30),  (240, 120, 20),  (255, 230, 80)),      # Ember    dark-red → orange → yellow
        ((30, 40, 140),  (60, 200, 240),  (220, 240, 255)),     # Arctic   navy → cyan → white
        ((90, 30, 10),   (220, 120, 30),  (255, 220, 100)),     # Copper   brown → orange → gold
        ((160, 10, 50),  (240, 100, 160), (255, 220, 220)),     # Rose     wine → pink → cream
        ((10, 90, 100),  (60, 220, 160),  (220, 255, 180)),     # Mint     dark-teal → mint → pale-yellow
        ((40, 10, 140),  (220, 40, 200),  (60, 220, 240)),      # Nebula   violet → magenta → cyan
        ((140, 30, 200), (40, 180, 240),  (60, 230, 120)),      # Aurora   violet → cyan → green
        ((60, 0, 20),    (220, 60, 20),   (255, 220, 40)),      # Volcano  black-red → orange → yellow
    ]

    SPEC_MID_MIN_WIDTH = 20

    def _spec_rgb_at(self, t: float, idx: int, three_stops: bool = True) -> tuple[int, int, int]:
        stops: tuple[tuple[int, int, int], ...] = self.SPEC_GRADIENTS[idx % len(self.SPEC_GRADIENTS)]
        if not three_stops:
            stops = (stops[0], stops[-1])
        n = len(stops)
        seg = max(0.0, min(1.0, t)) * (n - 1)
        s0 = min(int(seg), n - 2)
        s1 = s0 + 1
        u = seg - s0
        c0, c1 = stops[s0], stops[s1]
        return (
            int(c0[0] + (c1[0] - c0[0]) * u),
            int(c0[1] + (c1[1] - c0[1]) * u),
            int(c0[2] + (c1[2] - c0[2]) * u),
        )

    def spec_gradient_bar(self, filled: int, bar_w: int, idx: int) -> str:
        if filled <= 0 or bar_w <= 0:
            return ''
        denom = max(1, bar_w - 1)
        three_stops = bar_w >= self.SPEC_MID_MIN_WIDTH
        parts = []
        for i in range(filled):
            r, g, b = self._spec_rgb_at(i / denom, idx, three_stops)
            parts.append(f'\033[38;2;{r};{g};{b}m{BarChars.HEAVY}')
        return ''.join(parts)

    def openspec_bar(self, name: str, done: int, total: int, box_width: int = 80, title_w: int = 25) -> str:
        idx = zlib.crc32(name.encode()) % len(self.SPEC_GRADIENTS)
        pct = done * 100 // total
        if _visible_width(name) > title_w:
            title = pad_right(cut_width(name, max(1, title_w - 3)) + '...', title_w)
        else:
            title = pad_right(name, title_w)
        suffix_visible = 7 + len(str(done)) + len(str(total))
        bar_w = max(4, (box_width - 3) - (title_w + 1) - suffix_visible)
        filled = done * bar_w // total
        empty = bar_w - filled

        bar_filled = self.spec_gradient_bar(filled, bar_w, idx)
        if filled > 0 and empty > 0:
            denom = max(1, bar_w - 1)
            three_stops = bar_w >= self.SPEC_MID_MIN_WIDTH
            cr, cg, cb = self._spec_rgb_at(filled / denom, idx, three_stops)
            r, g, b = int(cr * 0.45), int(cg * 0.45), int(cb * 0.45)
            bar_filled += f'\033[38;2;{r};{g};{b}m{BarChars.HEAVY}'
            empty -= 1
        bar_empty = f'{self.spec_empty_ansi}{BarChars.HEAVY * empty}\033[0m'

        return (
            f'{CLR_WHITE_BRT}{ITALIC}{title}{RESET}{self.R} '
            f'{bar_filled}{self.R}{bar_empty}'
            f' {self.LABEL}{done}/{total}{self.R} {BOLD}{pct:>3d}%{RESET}'
        )

    def burndown_trend(
        self, used_pct: float, resets_at: int, window_minutes: int, warmup_minutes: int,
        now: float | None = None, show_icons: bool = True,
    ) -> str:
        delta = burndown_delta(used_pct, resets_at, window_minutes, warmup_minutes, now=now)
        if delta is None:
            return ''
        abs_delta = abs(delta)
        # Map delta onto the fill gradient: t=0 (green) at max under-burn,
        # t=0.5 (yellow-orange midpoint) at neutral, t=1 (red/purple) at max over-burn.
        t = max(0.0, min(1.0, 0.5 + delta / 50.0))
        colour = self.gradient.gradient_color(t)
        glyph = GLYPH_BURN_FAST if delta > 0 else GLYPH_BURN_SLOW  # colour modulation carries over/under-burn direction
        glyph_part = f'{glyph} ' if show_icons else ''
        sign  = '-' if delta < 0 else '+'
        return f'{colour}{glyph_part}{sign}{abs_delta:.1f}%{self.R}'

    def helper(self, five_hour: RateBucket, gap: int = 1, show_icons: bool = True) -> str:
        # ``gap`` is the inter-stat separator width (countdown↔pct, pct↔trend).
        # It widens to give the justified top row breathing room; the glyph→stat
        # spacing lives in the caller and is unaffected.
        sp      = ' ' * gap
        pct_clr = self.fill_colour(float(five_hour.used_percentage or 0))
        pct_str = f'{float(five_hour.used_percentage or 0):.1f}'
        try:
            if not five_hour.resets_at:
                if not five_hour.used_percentage:
                    return GLYPH_UNLIMITED
                return f'{pct_clr}{pct_str}%{self.R}{sp}{self.COMMIT}{GLYPH_UNLIMITED}'
            resets_at = datetime.fromtimestamp(five_hour.resets_at).astimezone()
            delta = resets_at - datetime.now().astimezone().replace(microsecond=0)
            if delta.total_seconds() <= 0:
                if not five_hour.used_percentage:
                    return GLYPH_UNLIMITED
                return f'{pct_clr}{pct_str}%{self.R}{sp}{self.COMMIT}{GLYPH_UNLIMITED}'
            total_s   = int(delta.total_seconds())
            h, rem    = divmod(total_s, 3600)
            m         = rem // 60
            countdown = f'(-{h}:{m:02d})'
            trend = self.burndown_trend(
                float(five_hour.used_percentage or 0),
                five_hour.resets_at,
                FIVE_HOUR_MINUTES,
                FIVE_HOUR_WARMUP_MINUTES,
                show_icons=show_icons,
            )
            trend_part = f'{sp}{trend}' if trend else ''
            return f'{self.COMMIT}{countdown}{self.R}{sp}{pct_clr}{pct_str}%{self.R}{trend_part}'
        except Exception as e:
            return f'{e.__class__.__name__}, {str(e)}'

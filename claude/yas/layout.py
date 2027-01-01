"""Layout pipeline: RowSpec, LayoutSpec, build_narrow/medium/wide, render_layout."""

from __future__ import annotations

import copy
import time
from typing import Callable, Collection, NamedTuple

from yas.config import Config
from yas.compact_window import auto_compact_window
from yas.constants import (
    CONTEXT_BAR_MIN_W,
    SKILLS_CELL_MIN_W,
    _ANSI_RE,
    BOX_H,
    BOX_H_DASH4,
    BOX_V,
    BOX_V_DASH4,
    SHELL_COL_GAP,
    CLR_WARN,
    CLR_WHITE_BRT,
    DEFAULT_SOFT_LIMIT,
    ELLIPSIS,
    GLYPH_CONFIG_WARN,
    GLYPH_RENAMED,
    GLYPH_WF_DIVIDER,
    RESET,
    SUBAGENT_DESC_FLOOR,
    SUBAGENT_NAME_MAX,
    SUBAGENT_ONELINE_MIN_W,
    SUBAGENT_RETENTION_SECONDS,
    SUBAGENT_STATS_ACTIVITY_GAP,
    SUBAGENT_TREE_PLAN_PAD,
    SUBAGENT_TREE_PLAN_WIDTH,
    subagent_is_terminal,
    subagent_status,
    TOPROW_JUSTIFY_OUTER_CAP,
    TASKS_SIDE_AGENT_MIN_W,
    TASKS_SIDE_MIN_WIDTH,
    TOOL_COUNTS_LABEL,
    TREE_PREFIX_BASE_W,
    TREE_PREFIX_STEP_W,
    TWO_COL_WF_WIDTH,
    WORKFLOW_AGENT_CAP,
    WORKFLOW_RUN_CAP,
)
from yas.info import SessionView, _fmt_elapsed_clock
from yas.info.git import GitInfo
from yas.info.shell_commands import MAIN_AGENT_ID, AgentUsage, ShellCommand
from yas.info.subagents import (
    Activity,
    RunningSubagent,
    RunningSubagents,
    cap_tree_groups,
    read_last_prompt_ts,
    tree_order_full,
)
from yas.info.tasks import TaskList
from yas.render.metrics import (
    subagent_cluster_field_offsets,
    subagent_cluster_width,
    subagent_dur_str,
    subagent_type_label,
)
from yas.render.pill import Pill
from yas.render.gradient import model_display
from yas.renderer import (
    Renderer,
    UsagePlan,
    _ctx_used_tokens,
    agent_status_parts,
    clear_label_start,
)
from yas.render.text import _ansi_byte_offset, _visible_width, _token_offsets, clip_visible, cut_width, fmt_tok_fixed
from yas.tokens import TickRecord

# Characters that can start a dirty-status block in the plain-text path string.
# The block is always preceded by a single space so we search for ' ' + one of
# these. Untracked (•), modified (*), deleted (-), and renamed (GLYPH_RENAMED).
_DIRTY_CHARS = frozenset('•*-' + GLYPH_RENAMED)

# The branch-separator glyph used in path_git / path_git_compact.
_BRANCH_SEP = '∈'   # U+2208 ELEMENT OF (plain Unicode, not PUA)

# Visible width of the '  │  ' divider between top-row cells.
_VSEP_W = 5


class _TopRowShed(NamedTuple):
    """Winning state from `build_wide`'s top-row shed ladder (`_shed_toprow`).

    `line_path` is empty until the ladder has picked a path.
    """
    line_path:         str
    target_w:          int
    right_w:           int
    right_text:        str
    helper_5h:         str
    helper_7d:         str
    has_7d:            bool
    cache_content:     str
    cache_section_w:   int
    elapsed_content:   str
    elapsed_section_w: int
    cost_content:      str
    cost_section_w:    int


class RowSpec:
    __slots__ = (
        'kind', 'content', 'bg_lead', 'bg_trail', 'pill_flush', 'ups', 'downs',
        'pill', 'pill_edge', 'right_pill', 'labels', 'label_spans',
    )

    def __init__(
        self,
        kind:       str,  # 'top_border', 'bottom_border', 'separator', 'separator_dim', 'content'
        content:    str = '',
        bg_lead:    str = '',
        bg_trail:   str = '',
        pill_flush: bool = False,
        ups:        tuple[int, ...] = (),
        downs:      tuple[int, ...] = (),
        pill:       Pill | None = None,
        pill_edge:  str = 'bottom',
        right_pill: str = '',
        labels:     list[tuple[str, int]] | None = None,
        # One inclusive (lo, hi) column span per label. Non-empty keeps each
        # label inside its span and off junctions ('separator_dim' only).
        label_spans: list[tuple[int, int]] | None = None,
    ) -> None:
        self.kind       = kind
        self.content    = content
        self.bg_lead    = bg_lead
        self.bg_trail   = bg_trail
        self.pill_flush = pill_flush
        self.ups        = ups
        self.downs      = downs
        self.pill       = pill
        self.pill_edge  = pill_edge
        self.right_pill = right_pill
        self.labels     = labels if labels is not None else []
        self.label_spans = label_spans if label_spans is not None else []


class LayoutSpec:
    __slots__ = ('width', 'fill', 'session_id', 'rows')

    def __init__(
        self,
        width:      int,
        fill:       float,
        session_id: str,
        rows:       list[RowSpec] | None = None,
    ) -> None:
        self.width      = width
        self.fill       = fill
        self.session_id = session_id
        self.rows       = rows if rows is not None else []


def append_error_row(rows: list[RowSpec], cfg: Config, width: int, r: Renderer) -> None:
    """Append a compact yas.toml config-error row above the bottom border.

    No-op when ``cfg`` has no errors. The row is plain content (no elbows or
    dividers); the closing border's elbows shift up onto a dim separator placed
    above the row, so the box math is unchanged. Truncated to the render width
    via ``_visible_width`` so a long list of rejected knobs never breaks the box.
    """
    if not cfg.errors:
        return
    names = ', '.join(cfg.errors)
    text  = f'{GLYPH_CONFIG_WARN} yas.toml: {len(cfg.errors)} values ignored ({names})'
    avail = max(1, width - 4)  # inner content area between "│ " and " │"
    if _visible_width(text) > avail:
        text = cut_width(text, avail - 1) + ELLIPSIS
    bottom = rows.pop()  # the bottom_border RowSpec
    rows.append(RowSpec('separator_dim', ups=bottom.ups))
    rows.append(RowSpec('content', content=f'{CLR_WARN}{text}{RESET}'))
    rows.append(RowSpec('bottom_border'))


def plan_content_width(lines: list[str]) -> int:
    """Intrinsic visible width of a rendered task checklist.

    ``Renderer.task_row`` lays its item rows out to exactly the width it is
    handed, so ``_visible_width`` of a rendered line always reports that width
    rather than the width the content actually needs. Strip the ANSI first (a
    trailing ``RESET`` sits after the padding, so a bare ``rstrip`` would miss
    it), then drop trailing blanks, and take the widest remaining line.
    """
    return max((_visible_width(_ANSI_RE.sub('', line).rstrip()) for line in lines), default=0)


def _fit_column(line: str, col_w: int) -> str:
    """Pad or truncate *line* to exactly ``col_w`` visible columns.

    A rendered column is normally already `<= col_w` (it was asked to render
    at that width), and the common case is a pad. But some renderer helpers
    apply their own internal floor to a sub-field — e.g. `Renderer.task_row`'s
    per-item ``avail = max(1, field_w - _visible_width(num))`` guarantees at
    least 1 subject character even when the numbered-prefix alone already
    consumes the whole `field_w` — which can render 1 column WIDER than the
    `content_width` it was handed. Left unguarded, that single overlong row
    desyncs the shared column width every other row in the block agrees on,
    which is exactly what shifts the interior divider `│` by a column for
    just the affected rows (header/border stay put; only the overlong rows
    drift). Truncating here keeps every row in the zipped block agreeing on
    the same column width regardless of what an individual renderer call
    produced, without touching the renderer.
    """
    vis = _visible_width(line)
    if vis > col_w:
        # A wide char straddling the limit is dropped, so the cut may need a pad.
        plain = cut_width(_ANSI_RE.sub('', line), col_w)
        line  = f'{line[:_ansi_byte_offset(line, len(plain))]}{RESET}'
        vis   = _visible_width(plain)
    if vis < col_w:
        return f'{line}{" " * (col_w - vis)}'
    return line


def zip_columns(
    left_lines: list[str],
    right_lines: list[str],
    left_w: int,
    right_w: int,
    divider: str,
) -> list[str]:
    """Combine two rendered columns into side-by-side content rows (D3).

    Each column is rendered independently to its own content width; this zips
    them top-aligned to ``max(len(left), len(right))`` rows, padding the shorter
    column with blank rows of its own width so the divider and the right edge
    stay straight. Every combined row is ``{left} {divider} {right}`` — one pad
    space on each side of the gradient ``│`` — and spans the full inner width.
    Width is enforced via ``_fit_column`` (pads short lines, truncates any
    that overran their column) so ``left_w``/``right_w`` are a hard contract
    every zipped row agrees on — see ``_fit_column`` for why a row can arrive
    overlong. Padding/truncation uses ``_visible_width`` so ANSI/glyph runs
    don't skew the columns.
    """
    height = max(len(left_lines), len(right_lines))
    rows: list[str] = []
    for i in range(height):
        left  = left_lines[i]  if i < len(left_lines)  else ''
        right = right_lines[i] if i < len(right_lines) else ''
        left  = _fit_column(left, left_w)
        right = _fit_column(right, right_w)
        rows.append(f'{left} {divider} {right}')
    return rows


def subagent_cap(view: SessionView) -> int:
    """Subagent rows allowed below main: `[agents] tree_max_height` counts the
    main row, which every agent section renders first."""
    return max(0, view.cfg.agents.tree_max_height - 1)


def select_visible_cohort(
    visible_subs: list[RunningSubagent],
    cap: int,
    *,
    now: float | None = None,
    retention: float = SUBAGENT_RETENTION_SECONDS,
) -> list[RunningSubagent]:
    """Apply retention, cascade-clear, then the display cap to a raw cohort.

    Retention: a terminal (non-running) row drops outright once
    ``retention`` seconds have passed since its ``end_ts`` — a
    maximum, not a guarantee; the cap below can still evict it sooner.

    Cascade clear: once a parent reaches any terminal status, every
    descendant still showing 'running' is forced to the parent's terminal
    status (and end_ts) too. This is sound by construction — a notification
    only fires once an agent has no live children, so a 'running' descendant
    at that point is a missed notification, not live work — and it prevents
    a stale child from pinning a finished parent's cohort open forever.

    Eviction: defers to ``cap_tree_groups`` (whole-group eviction,
    oldest-completion-first, never separating a live parent from a running
    child). This keeps every running row before evicting any terminal one,
    and terminal rows are always evicted oldest-``end_ts``-first regardless
    of which terminal state they ended in.
    """
    if now is None:
        now = time.time()
    if cap <= 0:  # `cap_tree_groups` always keeps one root
        return []

    visible_subs = [
        sub for sub in visible_subs
        if not subagent_is_terminal(subagent_status(sub))
        or now - sub.finished_ts <= retention
    ]

    by_id: dict[str, RunningSubagent] = {}
    for sub in visible_subs:
        if sub.agent_id:
            by_id[sub.agent_id] = sub
            by_id[sub.agent_id.removeprefix('agent-')] = sub

    def terminal_ancestor(sub: RunningSubagent) -> RunningSubagent | None:
        seen: set[int] = set()
        parent = by_id.get(sub.parent_id) if sub.parent_id else None
        while parent is not None and id(parent) not in seen:
            if subagent_is_terminal(subagent_status(parent)):
                return parent
            seen.add(id(parent))
            parent = by_id.get(parent.parent_id) if parent.parent_id else None
        return None

    for sub in visible_subs:
        if subagent_is_terminal(subagent_status(sub)):
            continue
        ancestor = terminal_ancestor(sub)
        if ancestor is None:
            continue
        try:
            sub.status  = subagent_status(ancestor)
            sub.end_ts  = ancestor.end_ts
        except AttributeError:
            pass  # `.status` isn't a slot on this build yet — nothing to cascade.

    # Cap by whole parent+descendant group so a still-running parent can't be
    # evicted while a finished child (later timestamp) lingers and fills the
    # cap's slice.
    return cap_tree_groups(visible_subs, cap)


def tree_columns_str(continues: tuple[bool, ...], active: tuple[bool, ...]) -> str:
    'One `│`/`┊`/blank column per ancestor level: a vertical run while the ancestor has later siblings.'
    return ''.join(
        f'{CLR_WHITE_BRT}{(BOX_V if act else BOX_V_DASH4) if cont else " "}{RESET}'
        for cont, act in zip(continues, active)
    )


def subagent_cells(
    visible_subs: list[RunningSubagent],
) -> list[tuple[RunningSubagent, str, int]]:
    """Pair each visible subagent with its box-drawing tree prefix and depth.

    Reorders parent-first via ``tree_order_full`` and draws a real connector
    per node — including depth-0 top-level agents, which branch off the
    main thread (an implicit parent that's never rendered as a row of its
    own), so they draw an elbow/branch glyph exactly like any other
    sibling group:

    - one ``│``/``┊``/``' '`` column per ancestor above the parent, drawn
      when that ancestor has more siblings following it (the line must keep
      running to reach them), else a blank column;
    - the node's own elbow, ``└`` for a last child, ``├`` otherwise;
    - the node's own branch glyph, ``┬`` when it has children, ``─``/``┈``
      for a leaf.

    Every column/branch/fill run renders bright white (``CLR_WHITE_BRT``) —
    colour no longer differentiates finished from running subagents. Only the
    GLYPH follows activity: a segment that still leads to a running subagent
    uses the SOLID box-drawing glyphs (``─`` horizontal, ``│`` vertical); a
    segment that leads only to finished subagents uses the DASHED glyphs
    (``┈`` horizontal, ``┊`` vertical). Corners/junctions (``└``/``├``/``┬``)
    stay solid glyph-wise regardless of activity (a dashed corner reads worse
    and there's no ambiguity to resolve there). Where a column is shared
    across multiple rows (a trunk that later forks toward both a finished and
    a still-running branch), active wins on the GLYPH — that shared segment
    draws solid because at least one downstream row needs it to.

    Names STAIRCASE rather than all lining up in one shared column: each
    row's raw connector (ancestor columns + elbow + branch) is padded with
    ``┈`` up to ``TREE_PREFIX_BASE_W + depth * TREE_PREFIX_STEP_W`` (own
    depth, not the cohort max), so a top-level agent's name starts 2
    columns left of its own children's, which starts 2 columns left of
    THEIR children's, and so on — the classic indented-tree look, not a
    single shared gutter. The trailing ``int`` is the node's own
    ``tree_order_full`` depth (0 for a top-level agent), threaded through to
    ``Renderer.subagent_row`` as ``tree_depth`` so it can choose BOLD (depth
    0) vs ITALIC (depth 1+) for the name without re-deriving depth by
    sniffing the prefix string, and to callers like ``tree_columns`` that
    need the cohort's widest prefix (the deepest row's) to anchor the
    description/model/stats columns straight despite the staircase.
    """
    cells: list[tuple[RunningSubagent, str, int]] = []
    for sub, depth, last, has_children, ancestor_continues, ancestor_active, own_active in tree_order_full(
        visible_subs,
    ):
        own_h = BOX_H if own_active else BOX_H_DASH4
        cols   = tree_columns_str(ancestor_continues, ancestor_active)
        elbow  = f'{CLR_WHITE_BRT}{"└" if last else "├"}{RESET}'
        branch = f'{CLR_WHITE_BRT}{"┬" if has_children else own_h}{RESET}'
        raw    = cols + elbow + branch
        # +1 reserves the single trailing separator space (not fill) ahead
        # of the name, so the raw connector + fill + that space together
        # land on exactly the target width.
        target_w = TREE_PREFIX_BASE_W + depth * TREE_PREFIX_STEP_W
        fill_n   = max(0, target_w - _visible_width(raw) - 1)
        fill     = f'{CLR_WHITE_BRT}{own_h * fill_n}{RESET}' if fill_n else ''
        cells.append((sub, f'{raw}{fill} ', depth))
    return cells


def tree_desc_content_width(cells: list[tuple[RunningSubagent, str, int]]) -> int:
    """Widest `sub.description` string across a tree cohort's visible rows.

    Used by `tree_columns` to size the description column to what the cohort
    actually needs (content-measured) rather than a fixed guarantee/fraction
    of the terminal width — the same "measure, don't assume" pattern as
    `tree_model_width`/`tree_lines_width`. A subagent's
    `description` is set once at spawn and doesn't change frame-to-frame
    (unlike `last_activity`, which does), so measuring it here carries none
    of the jitter risk that measuring the activity snippet would.
    """
    return max((_visible_width(sub.description or '') for sub, _, _ in cells), default=0)


def tree_duration_width(cells: list[tuple[RunningSubagent, str, int]]) -> int:
    """Widest duration string across a tree cohort's visible rows.

    `subagent_dur_str` is not fixed-width: it rolls from ``M:SS`` to
    ``H:MM:SS`` at one hour, so a long-running agent's timer is two columns
    wider than a fresh child's. Rendering each row's duration at its own
    width pushes that row's elbow/name (and every column after it) two
    columns right, which is exactly the ragged tree the cohort-wide value
    prevents. `subagent_row` right-justifies every row's duration to this
    measured width.
    """
    now = time.time()
    return max((_visible_width(subagent_dur_str(sub, now)) for sub, _, _ in cells), default=0)


def tree_columns(
    cells: list[tuple[RunningSubagent, str, int]],
    width: int,
    *,
    cluster_full_w: int = 0,
    model_w: int = 0,
    dur_w: int = 0,
) -> tuple[int, int, int]:
    """Compute the (desc_col, stats_col, activity_col) anchors for tree-single rows.

    ``desc_col`` is the widest (prefix + duration + type + model) front-field
    across the cohort, plus the leading gap before ' · description' — so
    every row's description starts at the same absolute column regardless of
    its own prefix depth, type-name length, or model-label width (the
    renderer pads the shorter rows' type field to match). ``model_w`` is the
    cohort's `tree_model_width` — the model field now lives in the front
    cluster (`<time> <elbow> <name> <model>`), not the stats cluster, so it
    must be folded into this front-field measurement.

    Priority (inverted from the earlier design): the description/activity text
    is the ELASTIC side of the row and truncates first as the terminal
    narrows; the lines/share%/tok stats cluster is protected and sheds only
    once the description is already at its floor (`SUBAGENT_DESC_FLOOR`). So
    ``stats_col`` — where the cluster's leading '·' lands — is placed at
    ``desc_col + 3 + min(cohort's longest actual description, available room)``:
    it grows with the description's real content (never truncating on a wide
    terminal just because of a fixed cap) but never pads the column out past
    what the longest description needs (no dead gutter on a wide terminal
    with short descriptions either). ``cluster_full_w`` (the fully-populated
    cluster's measured width — see `render.metrics.subagent_cluster_width`)
    is what "available room" is computed against: room is only handed to the
    description once the full cluster plus a minimal activity gap are
    accounted for; past that, the description is held at its floor and the
    cluster starts shedding fields instead (see the "anchored" branch of
    `Renderer.subagent_row`).

    ``dur_w`` is the cohort-wide duration-field width (see
    `tree_duration_width`); when supplied, every row's front field is measured
    at that width, matching the right-justified timer `subagent_row` paints.
    """
    now      = time.time()
    desc_col = 0
    desc_content_w = tree_desc_content_width(cells)
    for sub, prefix, _ in cells:
        prefix_w = _visible_width(prefix)
        # dur_s is NOT fixed-width (fmt_dur grows an extra digit past 9
        # minutes/hours: '3m36s' is 5 chars, '40m23s' is 6) — measure the
        # actual string `subagent_row` will render, or a long-running parent
        # row silently claims one column less than it needs and every
        # shorter-duration child row drifts left of it. See subagent_dur_str.
        # The name is measured via `subagent_type_label` (the same string
        # `subagent_row` renders) capped at SUBAGENT_NAME_MAX
        # (the renderer truncates past that); +3 + model_w: the ' X <model>'
        # field after the name, where X is the run-state marker/separator
        # glyph (0 when model_w is 0, e.g. an empty cohort) — keep all of it
        # in lockstep with `subagent_row`'s own front_w formula.
        row_dur_w  = dur_w or _visible_width(subagent_dur_str(sub, now))
        model_gap  = 3 if model_w else 0  # ' X ' marker/separator ahead of the model field
        name_w     = min(_visible_width(subagent_type_label(sub)), SUBAGENT_NAME_MAX)
        front_w    = row_dur_w + 1 + name_w + model_gap + model_w  # dur + ' ' + type + marker + model
        desc_col   = max(desc_col, prefix_w + front_w + 1)  # +1: leading space of ' · '

    # Everything after `desc_col + 3` (the ' · ' before the description) is up
    # for grabs between the description, the cluster, and the activity gap.
    # Reserve the full cluster plus a minimal activity gap (room for at least
    # a bare activity glyph plus a few characters of text) first; whatever's
    # left is what the description is allowed to grow into, capped by what it
    # actually needs so a short cohort of descriptions never gets padded out
    # into a gutter. (The model field lives in the front cluster now, not
    # here — see `render.metrics.subagent_cluster_width` — so this floor is
    # sized for the activity segment alone, independent of tok/loc.)
    activity_floor = 16  # bare activity glyph + a few characters of text
    room_after_desc_col = max(0, width - desc_col - 3)
    room_for_desc        = max(0, room_after_desc_col - cluster_full_w - activity_floor)
    desc_w = min(desc_content_w, max(SUBAGENT_DESC_FLOOR, room_for_desc))
    # Never grow past the row's own width (degenerate very-narrow case).
    desc_w = max(0, min(desc_w, room_after_desc_col))
    stats_col = desc_col + 3 + desc_w

    # The activity column starts after the cluster's full width plus the
    # constant stats/activity gap, so wider terminals — where the description
    # didn't need all its "room for full cluster" allotment — hand the extra
    # space straight to the activity column instead of leaving it as a dead
    # gutter between the description and the cluster. Floored at
    # `stats_col + activity_floor` (room for a bare activity glyph plus a few
    # characters of text) and capped at the row's own width.
    activity_col = max(stats_col + activity_floor, stats_col + cluster_full_w + SUBAGENT_STATS_ACTIVITY_GAP)
    activity_col = min(activity_col, width)  # never past the row's target width
    # Degenerate very-narrow case: clamping activity_col down to `width` can
    # leave less than the activity-floor gap between it and stats_col (the
    # description was already squeezed to its floor and there still isn't
    # room). Pull stats_col back in step so the gap invariant callers rely on
    # (`activity_col >= stats_col + 16`) always holds — the description
    # degrades below its floor rather than the whole row producing
    # nonsensical overlapping columns.
    if activity_col < stats_col + activity_floor:
        stats_col = max(desc_col + 3, activity_col - activity_floor)
    return desc_col, stats_col, activity_col


def oneline_name_width(cells: list[tuple[RunningSubagent, str, int]]) -> int:
    """Widest branch-prefix + type-label run across a cohort's rows.

    Passed to `Renderer.subagent_row` as `oneline_name_w` so the one-line
    collapse form pads every row's name field to a common width — the
    ' · model' column then starts at the same offset down the cohort,
    mirroring the twoline form's `tree_desc_col` alignment.
    """
    return max(
        (_visible_width(prefix)
         + min(_visible_width(subagent_type_label(sub)), SUBAGENT_NAME_MAX)
         for sub, prefix, _ in cells),
        default=0,
    )


def tree_model_width(cells: list[tuple[RunningSubagent, str, int]]) -> int:
    """Widest model label actually present in this tree cohort (measured,
    not fixed).

    The tree row embeds the model field directly in the front cluster
    (`<time> <elbow> <name> <model>`, ahead of the description), padded to
    this width so every row's model column starts and ends at the same
    offset down the cohort — but the column itself grows/shrinks with
    whichever models are actually running, rather than reserving a fixed
    width sized for a worst-case label like `'sonnet[1m]'` regardless of
    cohort content. `default=0` covers the empty-cohort case.
    """
    return max((_visible_width(model_display(sub.model)) for sub, _, _ in cells), default=0)


def lines_for(view: SessionView, sub: RunningSubagent) -> tuple[int, int] | None:
    """Self-scoped read/changed pair for one row, main thread included."""
    if sub.agent_id == MAIN_AGENT_ID:
        return view.tool_counts.main_lines
    return view.tool_counts.per_agent.get(sub.jsonl_path)


def tree_lines_width(
    cells: list[tuple[RunningSubagent, str, int]],
    per_agent: dict[str, tuple[int, int]],
    main_lines: tuple[int, int] = (0, 0),
) -> int:
    """Widest `fmt_tok` string any cohort row's read/changed count needs.

    Passed to `Renderer.subagent_row` as `tree_lines_w` so the Lines Read/
    Changed field reserves only as much column width as this cohort's actual
    counts require, instead of always assuming `fmt_tok`'s full 6-char ceiling
    (`'999.9B'`) — the same "measure, don't assume" fix already applied to the
    duration field (`subagent_dur_str`), since `fmt_tok`'s output is equally
    NOT fixed-width. Falls back to 1 for an all-idle cohort (no lines data at
    all), so a idle row's blank-field width still matches a populated one.
    """
    widths = []
    for sub, _, _ in cells:
        pair = main_lines if sub.agent_id == MAIN_AGENT_ID else per_agent.get(sub.jsonl_path)
        if pair is None:
            continue
        read, changed = pair
        widths.append(len(fmt_tok_fixed(read)))
        widths.append(len(fmt_tok_fixed(changed)))
    return max(widths, default=1)


def oneline_right_floor(cells: list[tuple[RunningSubagent, str, int]], now: float | None = None) -> int:
    """Untruncated content width for the narrow-tier oneline subagent column.

    Mirrors ``Renderer.subagent_row``'s own oneline-form width formula
    (``<dur> <elbow> <name> <marker> <model> · <tok>``) so the caller can hand
    the column exactly the width needed to render every row's duration, type
    label, and model with no truncation — before falling back to letting the
    row's own internal ladder shrink name/model under further pressure. Used
    by ``build_narrow``'s plan/subagent side-by-side split to give the
    subagent column priority 3 (type, model) precedence over the plan
    column's priority 4 (item name): the plan column is squeezed toward its
    own floor first, and this column only drops below its natural width once
    that floor is hit and there still isn't enough room.
    """
    if not cells:
        return 0
    if now is None:
        now = time.time()
    dur_w   = max(_visible_width(subagent_dur_str(sub, now)) for sub, _, _ in cells)
    name_w  = oneline_name_width(cells)
    model_w = tree_model_width(cells)
    # +1: the space between duration and name/elbow; +3: ' <marker> ' between
    # name and model; +8: ' · ' plus the fixed 5-wide tok field (mirrors
    # `tok_n_w` in `Renderer.subagent_row`'s oneline branch).
    return dur_w + 1 + name_w + 3 + model_w + 8


def workflow_divider_col(width: int) -> int:
    """1-indexed visual column of the two-column workflow divider ``┊``.

    ``border_line`` draws the box ``│`` at col 1 and a lead space at col 2, so
    content begins at col 3; within the content the divider sits at index
    ``half_w + 2`` (a ``  │  `` block after the left half). Used by
    ``build_workflow_rows`` to embed the dashed bar in every row of the block
    and to colour it from the border gradient at this column. The bar floats
    free — no ``┬``/``┴`` elbows bracket it.
    """
    half_w = ((width - 4) - 5) // 2
    return 3 + half_w + 2


def build_workflow_rows(
    view: SessionView,
    width: int,
    r: Renderer,
    *,
    per_agent: bool,
    fill: float = 1.0,
) -> list[RowSpec]:
    """Content RowSpecs for the visible workflow runs (no leading separator).

    Returns [] when no run is visible. Each visible run contributes a header
    row, optionally up to ``WORKFLOW_AGENT_CAP`` per-agent rows (when
    ``per_agent`` — wide layouts only; narrow/medium collapse to header+summary),
    and a summary footer. Agents beyond the cap fold into the footer's
    ``+K hidden``; runs beyond ``WORKFLOW_RUN_CAP`` fold into a single
    ``+N more workflows`` content row.

    In two-column mode (``per_agent`` and ``width >= TWO_COL_WF_WIDTH``) the
    column divider ``┊`` (a dashed vertical, softer than the solid box ``│``)
    is embedded in *every* row of the block — header,
    paired/odd agent rows, summary and overflow — so the bar runs unbroken from
    the header down to the summary. The rows carry no internal separators, and
    the dashed bar floats free of the frame: ``build_wide`` threads no
    ``┬``/``┴`` elbow onto the separator above or the border below it.
    """
    last_prompt_ts = read_last_prompt_ts(view.session.session_id)
    runs = view.workflows.visible(time.time(), last_prompt_ts)
    if not runs:
        return []
    shown       = runs[:WORKFLOW_RUN_CAP]
    hidden_runs = len(runs) - len(shown)
    inner       = width - 4
    two_col     = per_agent and width >= TWO_COL_WF_WIDTH
    out: list[RowSpec] = []

    if two_col:
        half_w    = (inner - 5) // 2
        div_color = r.grad_at(workflow_divider_col(width) - 1, width, fill=fill)
        divider   = f'  {div_color}{GLYPH_WF_DIVIDER}{RESET}  '

        def left_only(text: str) -> str:
            # Left-half content padded to the divider, then the bar; the right
            # half is left blank for border_line to pad. Keeps the divider column
            # straight under the header, summary and overflow rows.
            return f'{text}{" " * max(0, half_w - _visible_width(text))}{divider}'

        for run in shown:
            out.append(RowSpec('content', content=left_only(r.workflow_header(run, half_w))))
            agents        = run.agents[-WORKFLOW_AGENT_CAP:]  # most recent, chronological (first_timestamp asc)
            hidden_agents = run.agent_count - len(agents)
            # Pair agents column-major: left column is agents[:ceil(n/2)] (most
            # recent, chronological), right column is the rest, paired by row
            # index. An odd trailing agent renders in the left column with a
            # blank right half so it stays inside the L/R section and the
            # divider stays unbroken.
            left_count   = (len(agents) + 1) // 2  # ceil: left column gets the extra agent
            left_agents  = agents[:left_count]
            right_agents = agents[left_count:]
            dur_w        = tree_duration_width([(a, '', 0) for a in agents])
            for i in range(len(left_agents)):
                left_raw = r.subagent_row(
                    left_agents[i], half_w, twoline=True, session_inout=0, tree_dur_w=dur_w,
                )
                left_lines = [f'{ln}{" " * max(0, half_w - _visible_width(ln))}' for ln in left_raw.split('\n')]
                if i < len(right_agents):
                    right_raw = r.subagent_row(
                        right_agents[i], half_w, twoline=True, session_inout=0, tree_dur_w=dur_w,
                    )
                    right_lines = [f'{ln}{" " * max(0, half_w - _visible_width(ln))}' for ln in right_raw.split('\n')]
                else:
                    right_lines = [' ' * half_w] * len(left_lines)
                for j in range(len(left_lines)):
                    out.append(RowSpec('content', content=f'{left_lines[j]}{divider}{right_lines[j]}'))
            out.append(RowSpec('content', content=left_only(r.workflow_summary(run, half_w, hidden_agents=hidden_agents, show_icons=view.cfg.show_icons))))
        if hidden_runs > 0:
            out.append(RowSpec('content', content=left_only(f'{r.LABEL}+{hidden_runs} more workflows{r.R}')))
        return out

    for run in shown:
        out.append(RowSpec('content', content=r.workflow_header(run, inner)))
        hidden_agents = 0
        if per_agent:
            agents        = run.agents[-WORKFLOW_AGENT_CAP:]  # most recent, chronological (first_timestamp asc)
            hidden_agents = run.agent_count - len(agents)
            dur_w = tree_duration_width([(a, '', 0) for a in agents])
            for sub in agents:
                for line in r.subagent_row(
                    sub, inner, twoline=width > 100, session_inout=0, tree_dur_w=dur_w,
                ).split('\n'):
                    out.append(RowSpec('content', content=line))
        out.append(RowSpec('content', content=r.workflow_summary(run, inner, hidden_agents=hidden_agents, show_icons=view.cfg.show_icons)))
    if hidden_runs > 0:
        out.append(RowSpec('content', content=f'{r.LABEL}+{hidden_runs} more workflows{r.R}'))
    return out


# Shell data is best effort: an unreadable transcript/process table or a
# malformed command entry must not take the statusline down. Anything else is
# a real bug and should surface instead of silently emptying the section.
_SHELL_LAYOUT_ERRORS = (OSError, ValueError, KeyError, TypeError)


def usage_plan(
    view: SessionView, r: Renderer, cells: list[tuple[RunningSubagent, str, int]],
    *, labelled: bool, room: int, floor: int,
    usage: dict[str, AgentUsage] | None = None, extra_ids: Collection[str] = (),
) -> UsagePlan | None:
    """Resource columns for the visible agent rows, or None to omit them.

    None when no visible agent owns a process (or is thinking), or when the
    columns would leave a row fewer than `floor` of its `room` columns (the
    columns give way, never the row). `usage` overrides the default
    per-subagent source with a pre-resolved map (the agents style, where the
    main session also has a row). `extra_ids` are further keys of `usage` that
    take a column value without being a row of `cells` (background command lines).
    """
    try:
        ids = {sub.agent_id for sub, _, _ in cells} | set(extra_ids)
        source = view.subagent_usage if usage is None else usage
        picked = {aid: u for aid, u in source.items() if aid in ids}
        plan = r.agent_usage_plan(picked, view.cfg.agents.resource_usage, labelled=labelled)
    except _SHELL_LAYOUT_ERRORS:
        return None
    return plan if plan is not None and room - plan.width >= floor else None


def attach_usage(lines: list[str], sub: RunningSubagent, plan: UsagePlan | None, row_w: int) -> list[str]:
    'Pad each line of a row rendered at `row_w - plan.width` and append its resource block (blank except on the first line).'
    if plan is None:
        return lines
    body = row_w - plan.width
    gap = ' ' * SHELL_COL_GAP
    own = plan.cells.get(sub.agent_id, plan.blank)
    return [f'{_fit_column(line, body)}{gap}{own if i == 0 else plan.blank}' for i, line in enumerate(lines)]


def attach_labels(
    rows: list[RowSpec],
    labels: list[tuple[str, int]],
    *,
    kind: str = 'separator_dim',
    ups: tuple[int, ...] = (),
) -> None:
    """Put `labels` on the separator above the next rows, adding one if needed.

    The label row doubles as the next section's rule when a separator already
    sits directly above; an `ups` elbow means that separator belongs to the
    previous section and a fresh one is required.
    """
    if rows and rows[-1].kind.startswith('separator') and not ups:
        rows[-1].labels.extend(labels)
    else:
        rows.append(RowSpec(kind, ups=ups, labels=labels))


def _activity_row(sub: RunningSubagent, usage: AgentUsage | None) -> RunningSubagent:
    """Copy of `sub` with its status text set in `log_text` (the log column).

    `with_activity` has already rewritten `last_activity` from live-process
    ownership; `agent_status_parts` maps that activity plus live `usage` to the
    one status string. The description is never touched.
    """
    text, suffix = agent_status_parts(sub.last_activity, usage)
    if not text:
        return sub
    clone = copy.copy(sub)
    clone.log_text = text
    clone.log_suffix = suffix
    return clone


def main_agent_subagent(view: SessionView, usage: AgentUsage | None) -> RunningSubagent:
    """Synthetic, `subagent_row`-compatible row for the main Claude session.

    The name is `main` in both modes. The status goes through the same
    `agent_status_text` formatter as a subagent row and lands in `log_text`:
    a current non-Bash tool call or text reply, else a live Bash command
    (`Bash[...] +N`), waiting on a live child, or thinking; a stale Bash call
    still renders `Bash[...]`. A live usage state (command, waiting,
    thinking) takes priority over a text reply.
    """
    activity = view.main_activity
    row = RunningSubagent(
        agent_type       = 'main',
        description      = '',
        billed_in        = 0,
        output           = 0,
        first_timestamp  = activity.first_ts or view.now,
        model            = view.session.model_name,
        total_input      = view.session.context_window.total_input_tokens,
        last_activity    = activity.activity,
        mtime            = activity.mtime or view.now,
        agent_id         = MAIN_AGENT_ID,
        status           = 'running',
    )
    live = usage is not None and bool(usage.command or usage.waiting or usage.thinking)
    if activity.kind == 'text' and live:
        row.last_activity = Activity('', '', {})
    return _activity_row(row, usage)


def agents_cells(
    view: SessionView, visible_subs: list[RunningSubagent],
) -> tuple[list[tuple[RunningSubagent, str, int]], dict[str, AgentUsage]]:
    'Main first, then the visible subagents in tree order, with activity labels applied.'
    usage = view.agent_usage
    cells: list[tuple[RunningSubagent, str, int]] = [
        (main_agent_subagent(view, usage.get(MAIN_AGENT_ID)), '', 0),
    ]
    cells.extend(
        (_activity_row(sub, usage.get(sub.agent_id)), prefix, depth)
        for sub, prefix, depth in subagent_cells(visible_subs)
    )
    return cells, usage


TreeOrder = list[tuple[RunningSubagent, int, bool, bool, tuple[bool, ...], tuple[bool, ...], bool]]


def command_stems(order: TreeOrder) -> dict[str, str]:
    """Agent-column text of the command lines under main and under each agent.

    Only the tree's vertical runs that continue past the line: one column per
    ancestor level, the agent's own column (a run while the agent has later
    siblings) and its children's column (a run while it has child agents).
    Main has only the children's column. A column is solid when a live agent
    still follows below it, as in `subagent_cells`.
    """
    stems = {MAIN_AGENT_ID: tree_columns_str((bool(order),), (any(entry[6] for entry in order),))}
    for i, (sub, depth, last, has_children, continues, active, _) in enumerate(order):
        later = False
        child = False
        for nxt in order[i + 1:]:
            if nxt[1] < depth:
                break
            later = later or (nxt[1] == depth and nxt[6])
        for nxt in order[i + 1:]:
            if nxt[1] <= depth:
                break
            child = child or (nxt[1] == depth + 1 and nxt[6])
        stems[sub.agent_id] = tree_columns_str(
            continues + (not last, has_children), active + (later or child, child),
        )
    return stems


def visible_commands(
    view: SessionView, visible_subs: list[RunningSubagent], order: TreeOrder,
) -> dict[str, tuple[ShellCommand, ...]]:
    """Background commands to show, in tree order, within `[agents] tree_max_height`.

    The height counts main, every agent row and every command line. Agent rows
    are never given up for command lines: the lines take only the height the
    agents leave over, and the ones last in tree order are hidden first.
    """
    try:
        owned = view.background_commands
    except _SHELL_LAYOUT_ERRORS:
        return {}
    budget = max(0, view.cfg.agents.tree_max_height - 1 - len(visible_subs))
    out: dict[str, tuple[ShellCommand, ...]] = {}
    for owner in (MAIN_AGENT_ID, *(entry[0].agent_id for entry in order)):
        keep = owned.get(owner, ())[:budget]
        if keep:
            out[owner] = keep
            budget -= len(keep)
    return out


def command_line_key(owner: str, index: int) -> str:
    'Key of one command in the usage map the resource columns are planned from.'
    return f'{owner}\0command{index}'


def command_lines(
    r: Renderer,
    commands: dict[str, tuple[ShellCommand, ...]],
    stems: dict[str, str],
    plan: UsagePlan | None,
    *, inner: int, stats_w: int, dur_w: int,
) -> dict[str, list[str]]:
    'Rendered command lines per owner, each exactly `inner` columns wide.'
    out: dict[str, list[str]] = {}
    for owner, cmds in commands.items():
        out[owner] = [
            _fit_column(r.command_row(
                stems[owner],
                cmd.line_text,
                last=i == len(cmds) - 1,
                content_width=inner, stats_w=stats_w, dur_w=dur_w,
                resource=plan.cells.get(command_line_key(owner, i), plan.blank) if plan else '',
                resource_w=plan.width if plan else 0,
            ), inner)
            for i, cmd in enumerate(cmds)
        ]
    return out


def agents_rows(
    view: SessionView, r: Renderer, width: int, visible_subs: list[RunningSubagent],
    *, labelled: bool, per_agent: dict[str, tuple[int, int]], twoline: bool,
    ups: tuple[int, ...] = (),
) -> tuple[list[str], list[tuple[str, int]]]:
    """Content rows for the agents style, plus separator labels.

    Main is always the first row. Every row carries its current activity in the
    description area and shares one resource-column plan (`cpu`/`mem`/`time`)
    at the row's right end, so the numbers line up across main and subagents.

    `ups` are the 1-indexed border columns holding `┴` elbows on the separator
    that will carry the labels. A label slides within its own data column to
    avoid them, because the border renderer would otherwise displace it away
    from the column it names.
    """
    inner = width - 4
    order = tree_order_full(visible_subs)
    wanted = visible_commands(view, visible_subs, order) if twoline else {}
    cells, usage = agents_cells(view, visible_subs)
    command_usage = {
        command_line_key(owner, i): AgentUsage.of((cmd,))
        for owner, cmds in wanted.items() for i, cmd in enumerate(cmds)
    }
    plan = usage_plan(
        view, r, cells, labelled=labelled, room=inner,
        floor=max(SUBAGENT_ONELINE_MIN_W, oneline_right_floor(cells)),
        usage={**usage, **command_usage}, extra_ids=command_usage.keys(),
    )
    uw      = plan.width if plan else 0
    model_w = tree_model_width(cells)
    dur_w   = tree_duration_width(cells)
    name_w  = oneline_name_width(cells)
    lines: list[str] = []
    if twoline:
        lines_w = tree_lines_width(cells, per_agent, view.tool_counts.main_lines)
        cluster_w = subagent_cluster_width(lines_w)
        desc_col, stats_col, activity_col = tree_columns(
            cells, inner - uw, cluster_full_w=cluster_w, model_w=model_w, dur_w=dur_w,
        )
        if desc_col + cluster_w > inner:
            # The lines field does not fit after the front field: drop it (and
            # its label) for the whole cohort, keeping the token count.
            lines_w = 0
            cluster_w = subagent_cluster_width(lines_w)
            desc_col, stats_col, activity_col = tree_columns(
                cells, inner - uw, cluster_full_w=cluster_w, model_w=model_w, dur_w=dur_w,
            )
        # The cluster must end inside the row. A cohort with no room for the
        # description gives up its ' · ' columns, down to one space after the
        # front field.
        stats_col = min(stats_col, max(desc_col, inner - cluster_w))
        # Where `subagent_row` ends the stats cluster, and so where the
        # resource block and the command column of a command line start.
        cmd_stats_w = min(inner, activity_col - SUBAGENT_STATS_ACTIVITY_GAP)
        cmd_res_w   = uw if inner - cmd_stats_w >= uw else 0
        if wanted and inner - cmd_stats_w - cmd_res_w - SUBAGENT_STATS_ACTIVITY_GAP < 1:
            # No command column at this width: no command lines either.
            wanted = {}
        cmd_lines = command_lines(
            r, wanted, command_stems(order), plan, inner=inner, stats_w=cmd_stats_w, dur_w=dur_w,
        )
        for sub, prefix, depth in cells:
            lines.extend(r.subagent_row(
                sub, inner, twoline=True, session_inout=0, stats_col=stats_col,
                tree_prefix=prefix, tree_depth=depth, tree_single=True,
                tree_desc_col=desc_col, tree_activity_col=activity_col,
                tree_model_w=model_w, tree_lines_w=lines_w, tree_dur_w=dur_w,
                lines=(view.tool_counts.main_lines if sub.agent_id == MAIN_AGENT_ID
                       else per_agent.get(sub.jsonl_path)),
                resource=plan.cells.get(sub.agent_id, plan.blank) if plan else '',
                resource_w=uw,
            ).split('\n'))
            lines.extend(cmd_lines.get(sub.agent_id, ()))
    else:
        for sub, prefix, depth in cells:
            lines.extend(attach_usage(
                r.subagent_row(
                    sub, inner - uw, twoline=False, session_inout=0,
                    tree_prefix=prefix, tree_depth=depth,
                    oneline_name_w=name_w, oneline_model_w=model_w,
                    tree_dur_w=dur_w,
                ).split('\n'),
                sub, plan, inner,
            ))
    labels: list[tuple[str, int]] = [('agent', 11)] if labelled else []
    if twoline and labelled:
        # Label the main/subagent stats cluster ('· tok · read / changed') from
        # the same anchors and offsets the rows use, so main-only and cohort
        # layouts carry identical labels at identical columns.
        tok_off, lines_off = subagent_cluster_field_offsets(lines_w)
        # The offsets count from the cluster's leading space; the '·' anchor
        # (`stats_col`) is one column to its right. 1-indexed field starts:
        tok_start   = 3 + stats_col + tok_off - 1
        lines_start = 3 + stats_col + lines_off - 1
        # 'tokens' is one wider than its 5-column field: right-aligned by
        # default, free to slide one column either side of the field. An elbow
        # inside the field never shortens it: with no free start it keeps its
        # preferred column and the border renderer draws it whole over the
        # elbow (it abbreviates only to keep clear of another label).
        lo, hi = tok_start - 1, tok_start
        tok_at = clear_label_start(tok_start - 1, len('tokens'), lo, hi, ups)
        labels.append(('tokens', tok_start - 1 if tok_at is None else tok_at))
        if lines_w:
            loc_at = clear_label_start(
                lines_start, len('loc'), lines_start, lines_start + 2 * lines_w, ups,
            )
            labels.append(('loc', lines_start if loc_at is None else loc_at))
    if plan is not None and labelled:
        if twoline:
            stats_w = max(0, activity_col - SUBAGENT_STATS_ACTIVITY_GAP)
            labels.extend(plan.labels(3 + stats_w, ups))
            # The activity text (icon, then command / status) starts two columns
            # past the '·' that follows the resource block.
            cmd_start = 3 + stats_w + uw + 3
            cmd_at = clear_label_start(cmd_start, len('command'), cmd_start, cmd_start + 8, ups)
            labels.append(('command', cmd_start if cmd_at is None else cmd_at))
        else:
            labels.extend(plan.labels(3 + inner - uw))
    return lines, labels


def _context_bar_painter(view: SessionView, r: Renderer, soft_limit: int) -> Callable[[int], str]:
    """The context cell of every layout, as a function of the bar's cell width.

    A width of 0 gives only what precedes the bar.
    """
    cfg = view.cfg
    ctx = view.session.context_window
    # Resolved once: it reads the settings file.
    scale = auto_compact_window(
        ctx.context_window_size, view.session.model.id,
        _ctx_used_tokens(ctx), ctx.used_percentage,
    )

    def paint(bar_w: int) -> str:
        return r.context_line(
            ctx, bar_w, scale, soft_limit,
            state_labels=cfg.context_labels if cfg.context_state else None,
            state_thresholds=cfg.context_thresholds, show_icons=cfg.show_icons,
        )

    return paint


def _context_bar_width(cfg: Config, avail: int) -> int:
    """Cells the context bar takes out of `avail`, capped by
    ``context_bar_max_width``."""
    return max(0, min(max(CONTEXT_BAR_MIN_W, cfg.context_bar_max_width), avail))


def _compact_context_cell(view: SessionView, width: int, r: Renderer, soft_limit: int) -> str:
    """The context row of the narrow and medium layouts, with the same
    1-column right margin as wide row 2."""
    paint = _context_bar_painter(view, r, soft_limit)
    return paint(_context_bar_width(view.cfg, width - 4 - _visible_width(paint(0))))


def build_narrow(
    view: SessionView,
    width: int,
    r: Renderer,
    soft_limit: int = DEFAULT_SOFT_LIMIT,
) -> LayoutSpec:
    session = view.session

    ctx          = session.context_window
    total_tokens = ctx.total_input_tokens + ctx.total_output_tokens
    fill         = min(total_tokens / soft_limit, 1.0)

    effort_for_bg = session.effort.level if session.thinking.enabled else ''
    pill_pct      = r._model_bg_pct(effort_for_bg)
    pill_anchor, pill_shift = r._model_anchor_pair(session.model_name) if pill_pct else ((0, 0, 0), (0, 0, 0))

    max_right    = max(8, width // 2)
    rate_text, right_text, right_w = r.model_right_section_compact(
        session.model_name, session.rate_limits, max_right, effort_for_bg,
        show_icons=view.cfg.show_icons,
    )
    line_context = _compact_context_cell(view, width, r, soft_limit)

    pill: Pill | None = None
    if pill_pct:
        pill = Pill(start=width - right_w + 1, end=width, anchor=pill_anchor, shift=pill_shift, pct=pill_pct)

    tasks     = view.tasks
    subagents = view.subagents
    last_prompt_ts = read_last_prompt_ts(session.session_id)
    visible_subs   = subagents.visible(time.time(), last_prompt_ts, view.cfg.agents.finished_display_seconds)
    visible_subs = select_visible_cohort(
        visible_subs, subagent_cap(view), retention=view.cfg.agents.finished_display_seconds,
    )
    spec = LayoutSpec(width=width, fill=fill, session_id=session.session_id)
    if pill_pct:
        rows: list[RowSpec] = [
            RowSpec('top_border', pill=pill),
            RowSpec('content', content=rate_text, right_pill=right_text),
            RowSpec('separator_dim', pill=pill),
        ]
    else:
        rate_w = _visible_width(rate_text)
        pad    = max(1, (width - 4) - rate_w - right_w)
        full   = f'{rate_text}{" " * pad}{right_text}'
        rows = [
            RowSpec('top_border'),
            RowSpec('content', content=full),
            RowSpec('separator_dim'),
        ]
    if tasks.is_visible():
        for line in r.task_row(tasks, width - 4, compact=True):
            rows.append(RowSpec('content', content=line))
        rows.append(RowSpec('separator_dim'))
    lines, labels = agents_rows(
        view, r, width, visible_subs, labelled=view.cfg.labels,
        per_agent={}, twoline=True,
    )
    if labels:
        attach_labels(rows, labels)
    rows.extend(RowSpec('content', content=line) for line in lines)
    rows.append(RowSpec('separator_dim'))
    wf_rows = build_workflow_rows(view, width, r, per_agent=False)
    if wf_rows:
        rows.extend(wf_rows)
        rows.append(RowSpec('separator_dim'))
    rows.append(RowSpec('content', content=line_context))
    rows.append(RowSpec('bottom_border'))
    append_error_row(rows, view.cfg, width, r)
    spec.rows = rows
    return spec


def build_medium(
    view: SessionView,
    width: int,
    r: Renderer,
    soft_limit: int = DEFAULT_SOFT_LIMIT,
) -> LayoutSpec:
    session = view.session

    ctx          = session.context_window
    total_tokens = ctx.total_input_tokens + ctx.total_output_tokens
    fill         = min(total_tokens / soft_limit, 1.0)

    effort_for_bg = session.effort.level if session.thinking.enabled else ''
    pill_pct      = r._model_bg_pct(effort_for_bg)
    pill_anchor, pill_shift = r._model_anchor_pair(session.model_name) if pill_pct else ((0,0,0), (0,0,0))

    git          = view.git
    line_context = _compact_context_cell(view, width, r, soft_limit)

    max_right    = max(8, width // 2)
    rate_text, right_text, right_w = r.model_right_section_compact(
        session.model_name, session.rate_limits, max_right, effort_for_bg,
        show_icons=view.cfg.show_icons,
    )

    spec = LayoutSpec(width=width, fill=fill, session_id=session.session_id)

    vsep_w   = 5
    rate_w   = _visible_width(rate_text)
    target_w = (width - 4) - vsep_w - rate_w - right_w
    line_path = r.fit_path(
        session.short_pwd, git, target_w, compact_only=True,
        show_icons=view.cfg.show_icons,
    )
    path_w   = _visible_width(line_path)

    pill: Pill | None = None
    if pill_pct:
        pill = Pill(start=width - right_w + 1, end=width, anchor=pill_anchor, shift=pill_shift, pct=pill_pct)

    path_div_col = 3 + path_w + 2
    vsep = r.vsep_block(path_div_col, width, fill=fill, leader=True)
    content = f'{line_path}{vsep}{rate_text}'
    if pill_pct:
        top_row     = RowSpec('top_border', downs=(path_div_col,), pill=pill)
        content_row = RowSpec('content', content=content, right_pill=right_text)
        sep_row     = RowSpec('separator_dim', ups=(path_div_col,), pill=pill)
    else:
        pad = max(1, (width - 3) - (path_w + vsep_w + rate_w + right_w))
        full = f'{content}{" " * pad}{right_text}'
        top_row     = RowSpec('top_border', downs=(path_div_col,))
        content_row = RowSpec('content', content=full)
        sep_row     = RowSpec('separator_dim', ups=(path_div_col,))
    tasks     = view.tasks
    subagents = view.subagents
    last_prompt_ts = read_last_prompt_ts(session.session_id)
    visible_subs   = subagents.visible(time.time(), last_prompt_ts, view.cfg.agents.finished_display_seconds)
    visible_subs = select_visible_cohort(
        visible_subs, subagent_cap(view), retention=view.cfg.agents.finished_display_seconds,
    )
    rows: list[RowSpec] = [top_row, content_row, sep_row]
    if tasks.is_visible():
        for line in r.task_row(tasks, width - 4):
            rows.append(RowSpec('content', content=line))
        rows.append(RowSpec('separator_dim'))
    lines, labels = agents_rows(
        view, r, width, visible_subs, labelled=view.cfg.labels,
        per_agent={}, twoline=True,
    )
    if labels:
        attach_labels(rows, labels)
    rows.extend(RowSpec('content', content=line) for line in lines)
    rows.append(RowSpec('separator_dim'))
    wf_rows = build_workflow_rows(view, width, r, per_agent=False)
    if wf_rows:
        rows.extend(wf_rows)
        rows.append(RowSpec('separator_dim'))
    rows.append(RowSpec('content', content=line_context))
    rows.append(RowSpec('bottom_border'))
    append_error_row(rows, view.cfg, width, r)
    spec.rows = rows
    return spec


SKILLS_LABEL = 'skills + plugins'

# Left-to-right cell order of wide row 2: the only place the order is defined.
# The tests also run ('context', 'tokens', 'loc', 'skills').
WIDE_ROW2_ORDER: tuple[str, ...] = ('tokens', 'loc', 'context', 'skills')


class _ContextRow(NamedTuple):
    line: str
    cols: tuple[int, ...]           # border columns of the cell dividers
    labels: list[tuple[str, int]]   # for the separator above the row
    spans: list[tuple[int, int]]    # the cell of each label


def _context_row(
    view: SessionView,
    tick: TickRecord,
    width: int,
    r: Renderer,
    soft_limit: int,
    fill: float,
) -> _ContextRow:
    """Wide row 2: tokens, loc, context bar and skills+plugins cells, in
    ``WIDE_ROW2_ORDER``.

    The bar takes the available width up to ``cfg.context_bar_max_width``
    while skills is held at ``SKILLS_CELL_MIN_W``; skills gets what is left
    over, clipped with an ellipsis. The bar is never under ``CONTEXT_BAR_MIN_W``
    while another cell is shown. When space is short it shrinks to that first,
    then skills is dropped, then loc, then tokens. Space no cell uses is left
    blank after the last cell.
    """
    session = view.session
    usage   = view.transcript_usage
    log     = tick.token_log
    cfg     = view.cfg
    context = _context_bar_painter(view, r, soft_limit)

    skill_display = ','.join(s.split(':', 1)[-1] for s in view.skills.names)
    # lstrip: the no-icons row margin is not needed inside a cell.
    skills = r.plugins_skills(
        len(view.skills.names), skill_display, session.workspace.plugins, show_icons=cfg.show_icons,
    ).lstrip(' ')
    # With nothing loaded the cell stays, blank, under its header.
    blank_skills = not skills
    if blank_skills:
        skills = ' ' * (len(SKILLS_LABEL) if cfg.labels else SKILLS_CELL_MIN_W)
    groups = r.tokens_cell(
        usage.billed_in, usage.cache_read, usage.out,
        log.day_in, log.day_cache_read, log.day_out,
        session.session_id, cfg.show_day_stats, cfg.show_icons,
    )
    # Reading `view.tool_counts` forces its transcript scan on every wide render
    # (design.md Decision 6).
    loc = r.lines_cell(view.tool_counts.lines_read, view.tool_counts.lines_changed, cfg.show_icons)

    sep_w     = 4   # '  │ '
    group_ws  = [_visible_width(g) for g in groups]
    tokens_w  = sum(group_ws) + 2
    loc_w     = _visible_width(loc)
    prefix_w  = _visible_width(context(0))   # badge and icon
    row_w     = width - 4   # content width less a 1-column right margin
    room      = row_w - prefix_w - CONTEXT_BAR_MIN_W
    tok_need  = sep_w + tokens_w
    loc_need  = sep_w + loc_w
    skill_min = sep_w + SKILLS_CELL_MIN_W

    show_tokens = tok_need <= room
    show_loc    = tok_need + loc_need <= room
    show_skills = tok_need + loc_need + skill_min <= room

    fixed_w = (tok_need if show_tokens else 0) + (loc_need if show_loc else 0)
    avail   = row_w - prefix_w - fixed_w - (skill_min if show_skills else 0)
    bar_w   = _context_bar_width(cfg, avail)

    spare = row_w - prefix_w - fixed_w - bar_w
    if show_skills:
        skills_room = spare - sep_w
        skills      = skills[:skills_room] if blank_skills else clip_visible(skills, skills_room)
        # Short content still holds the minimum, so justify cannot take it.
        spare      -= sep_w + max(_visible_width(skills), SKILLS_CELL_MIN_W)
    # Justify widens the two tokens gaps out of the cells no other cell took.
    extra = 0
    if show_tokens and cfg.justify and cfg.show_day_stats:
        extra = max(0, min(spare, 2 * (r.JUSTIFY_PAD_CAP - 1)))
    gap1, gap2 = 1 + (extra + 1) // 2, 1 + extra // 2
    tokens = f'{groups[0]}{" " * gap1}{groups[1]}{" " * gap2}{groups[2]}'

    shown = {'context': context(bar_w)}
    if show_tokens:
        shown['tokens'] = tokens
    if show_loc:
        shown['loc'] = loc
    if show_skills:
        shown['skills'] = skills
    cells = [(name, shown[name]) for name in WIDE_ROW2_ORDER if name in shown]

    line = cells[0][1]
    cols: list[int] = []
    for _, cell in cells[1:]:
        col = _visible_width(line) + 5
        cols.append(col)
        line = f'{line}{r.vsep_block(col, width, fill=fill, leader=True)}{cell}'
    if not cfg.labels:
        return _ContextRow(line, tuple(cols), [], [])

    # Each anchor comes from its own cell's start column; the separator moves a
    # label that collides, within its cell.
    cells_span = [(lo + 1, hi - 1) for lo, hi in zip([1, *cols], [*cols, width])]
    labels: list[tuple[str, int]] = []
    spans:  list[tuple[int, int]] = []

    def place(label: str, anchor: int, cell: int) -> None:
        labels.append((label, anchor))
        spans.append(cells_span[cell])

    def centred(label: str, text: str, start: int, fallback: int, cell: int) -> None:
        slash = _ANSI_RE.sub('', text).find('/')
        place(label, fallback if slash == -1 else start + slash - len(label) // 2, cell)

    for i, ((name, _), start) in enumerate(zip(cells, [3, *(col + 2 for col in cols)])):
        if name == 'tokens':
            at = start
            for label, group, group_w, gap in zip(('input', 'cache', 'output'), groups, group_ws, (gap1, gap2, 0)):
                centred(label, group, at, at, i)
                at += group_w + gap
        elif name == 'loc':
            place('loc', start - 1, i)
            centred('r/w', loc, start, start - 1, i)
        else:
            place('context' if name == 'context' else SKILLS_LABEL, start, i)
    return _ContextRow(line, tuple(cols), labels, spans)


# NamedTuple, not a frozen dataclass: dataclass generates its methods at every process start.
class _TopRowInputs(NamedTuple):
    """Everything the top row is built from that does not change while shedding."""
    view:      SessionView
    r:         Renderer
    width:     int
    pill_pct:  int
    git:       GitInfo
    sess_cost: float
    day_cost:  float
    elapsed:   str
    clear_str: str
    cache_cd:  tuple[float, int] | None


class _ShedState(NamedTuple):
    """What the top row still shows at one rung of the shed ladder."""
    include_7d: bool   # priority 6 — shed before the path shrinks
    timer_mode: str    # priority 5
    cache_on:   bool   # priority 2
    model_form: str    # priority 1
    cost_on:    bool


def _clear_timer(view: SessionView) -> str:
    clear_epoch = view.clear_epoch
    if clear_epoch is None:
        return ''
    clear_ms = max(0.0, view.now - clear_epoch) * 1000
    return _fmt_elapsed_clock(int(clear_ms))


def _toprow_sections(inp: _TopRowInputs, state: _ShedState) -> _TopRowShed:
    """Render every top-row section except the path (`line_path` is left empty)."""
    view, r, session = inp.view, inp.r, inp.view.session
    helper_5h, helper_7d, right_text, right_w = r.model_right_section(
        session.model_name, session.model_thinking, session.rate_limits,
        session.effort.level if session.thinking.enabled else '',
        fast_mode=session.fast_mode, show_icons=view.cfg.show_icons,
        include_7d=state.include_7d, model_form=state.model_form,
    )
    helper_5h_w = _visible_width(helper_5h)
    has_7d      = bool(helper_7d)
    helper_7d_w = _visible_width(helper_7d) if has_7d else 0
    # Icons off + labels on: the `⁵ʰ`/`⁷ᵈ` window tags ride the top
    # border, 2 glyph-columns wide, so each section's value needs a
    # permanent 2-column reservation ahead of it (tag + one fill
    # column) or `remain`/`used` reads flush against the tag at any
    # width -- not just when `justify` happens to have spare slack
    # to spend on it. Fold the reservation into the width budget
    # here, unconditionally, so path sizing already leaves
    # room for it rather than a later pass trying to claw it back.
    tag_pad  = 2 if (view.cfg.labels and not view.cfg.show_icons) else 0
    helper_w = helper_5h_w + tag_pad + (4 + helper_7d_w + tag_pad if has_7d else 0)

    cache_content   = ''
    cache_section_w = 0
    if state.cache_on and inp.cache_cd is not None:
        cache_content, cache_w = r.cache_section(*inp.cache_cd, show_icons=view.cfg.show_icons)
        cache_section_w = _VSEP_W + cache_w

    cost_content   = ''
    cost_section_w = 0
    if state.cost_on:
        cost_content, cost_w = r.cost_section(inp.sess_cost, inp.day_cost, view.cfg.show_day_stats, show_icons=view.cfg.show_icons)
        cost_section_w = _VSEP_W + 1 + cost_w

    if state.timer_mode == 'full':
        elapsed_content, elapsed_cw = r.elapsed_section(inp.elapsed, inp.clear_str, show_icons=view.cfg.show_icons)
    elif state.timer_mode == 'clearonly':
        elapsed_content, elapsed_cw = r.elapsed_section('', inp.clear_str, show_icons=view.cfg.show_icons)
    else:
        elapsed_content, elapsed_cw = '', 0
    elapsed_section_w = (elapsed_cw + 3) if state.timer_mode != 'none' else 0

    target_w = (inp.width - 4) - _VSEP_W - elapsed_section_w - helper_w - cache_section_w - cost_section_w - right_w
    # The cache cell has one more leading space than cache_section_w
    # counts. The pill row has a spare column for it; without a pill the
    # gap before the model text needs it.
    if cache_section_w and not inp.pill_pct:
        target_w -= 1

    return _TopRowShed(
        '', target_w, right_w, right_text, helper_5h, helper_7d,
        has_7d, cache_content, cache_section_w, elapsed_content, elapsed_section_w,
        cost_content, cost_section_w,
    )


def _next_shed_before_path_shrinks(state: _ShedState, clear_str: str) -> _ShedState | None:
    """Shed 7d, then the timer (one tier at a time). None when both are gone."""
    if state.include_7d:
        return state._replace(include_7d=False)
    if state.timer_mode == 'full':
        return state._replace(timer_mode='clearonly' if clear_str else 'none')
    if state.timer_mode == 'clearonly':
        return state._replace(timer_mode='none')
    return None


def _shed_toprow(inp: _TopRowInputs) -> _TopRowShed:
    """Walk the top-row precedence ladder until the path fits.

    HIGHEST retained first (dropped LAST): 1 five-hour token stats,
    2 cache countdown, 3 branch name, 4 dir name, 5 session timer,
    6 seven-day token stats, 7 changes (dirty), 8 commit. So the drop order
    as width shrinks is: cost -> commit -> changes -> 7d -> timer -> dir ->
    branch -> cache -> 5h. The cost cell (when `show_cost` allows one) is
    dropped before anything else, leaving the row as it is without cost.
    Priorities 3/4/7/8 (branch/dir/changes/commit) live
    inside `Renderer.fit_path`'s own include/omit ladder (renderer.py) —
    driven here in two phases so 6/5 (7d/timer) get a chance to shed
    BEFORE the path itself starts shrinking past "commit+changes dropped,
    dir still full width" (phase 1), and only fall to the path's own
    compact -> branch-only -> glyph-only rungs (phase 2, `compact_only`)
    once 7d and the timer are both gone. Cache (2) and the model pill (1)
    are the last resorts, applied only once the path has hit its
    glyph-only floor and there is still nothing left to shed.
    """
    view, r, session = inp.view, inp.r, inp.view.session
    state = _ShedState(
        include_7d = True,
        timer_mode = 'full' if (inp.elapsed or inp.clear_str) else 'none',
        cache_on   = inp.cache_cd is not None,
        model_form = 'full',
        cost_on    = view.cfg.show_cost is True or (view.cfg.show_cost == 'auto' and not session.has_rate_limits),
    )

    while True:
        sections = _toprow_sections(inp, state)
        target_w = sections.target_w

        # Phase 1: try the path with dir still at full width (priorities 8/7
        # — commit, then commit+changes — shed within this phase; the dir
        # itself, priority 4, is not touched yet).
        dirfull = (
            r.path_git(session.short_pwd, inp.git, show_icons=view.cfg.show_icons),
            r.path_git(session.short_pwd, inp.git, show_commit=False, show_icons=view.cfg.show_icons),
            r.path_git(session.short_pwd, inp.git, show_commit=False, show_dirty=False, show_icons=view.cfg.show_icons),
        )
        # Cost is dropped before anything else, commit included.
        if state.cost_on:
            if _visible_width(dirfull[0]) <= target_w:
                return sections._replace(line_path=dirfull[0])
            state = state._replace(cost_on=False)
            continue
        fit = next((c for c in dirfull if _visible_width(c) <= target_w), None)
        if fit is not None:
            return sections._replace(line_path=fit)

        # Dir-full path doesn't fit even with commit+changes dropped: shed
        # the next lower-priority section (7d, then the timer) before
        # letting the path itself shrink.
        shed = _next_shed_before_path_shrinks(state, inp.clear_str)
        if shed is not None:
            state = shed
            continue

        # 7d and the timer are both gone; the path now degrades through its
        # own compact -> branch-only -> glyph-only ladder (priorities 4, 3).
        compact = r.fit_path(
            session.short_pwd, inp.git, target_w, compact_only=True,
            show_icons=view.cfg.show_icons,
        )
        if _visible_width(compact) <= target_w:
            return sections._replace(line_path=compact)

        # Even the glyph-only floor overflows: shed cache (2), then narrow
        # the model pill (1) — the last resorts. The five-hour stats
        # themselves are never dropped, only the pill around them.
        if state.cache_on:
            state = state._replace(cache_on=False)
            continue
        if state.model_form == 'full':
            state = state._replace(model_form='short')
            continue
        # Nothing left to shed (extreme-narrow edge case): accept the
        # glyph-only-floor overflow rather than fall through with no
        # path at all — this is the guaranteed last resort.
        return sections._replace(line_path=compact)


class _Slack(NamedTuple):
    """Extra columns each top-row section gets, and the 5h/7d separator gaps."""
    path:     int = 0
    elapsed:  int = 0
    h5_left:  int = 0
    h5_right: int = 0
    h7_left:  int = 0
    h7_right: int = 0
    cache:    int = 0
    cost:     int = 0
    last:     int = 0
    gap_5h:   int = 1
    gap_7d:   int = 1


def _split_slack(total_slack: int, n: int) -> list[int]:
    """Split `total_slack` across `n` slots; only the last one is uncapped.

    Cap every slot except the last at TOPROW_JUSTIFY_OUTER_CAP: without a cap,
    `total_slack` scales linearly with `width` once nothing is being shed
    (proven — see constants.py's docstring on this constant for the empirical
    A/B evidence), so an equal N-way split turns into several
    individually-growing, uncapped blank runs scattered across the row. Any
    slack a capped slot can't absorb rolls forward into the LAST slot (ahead of
    the model pill) instead of widening its own run — so there is at most one
    uncapped run in this row, not N of them.
    """
    extra_per, remainder = divmod(total_slack, n)
    extras: list[int] = []
    rollover = 0
    for i in range(n):
        share = extra_per + (1 if i < remainder else 0) + rollover
        if i < n - 1:
            capped   = min(TOPROW_JUSTIFY_OUTER_CAP, share)
            rollover = share - capped
            extras.append(capped)
        else:
            extras.append(share)  # last slot: uncapped, absorbs all rollover
    return extras


def _justify_slack(shed: _TopRowShed, total_slack: int, tagged: bool) -> _Slack:
    """Distribute horizontal slack across the active top-row sections
    (path, [elapsed], 5h, [7d], [cache], [cost], last-slot).

    `tagged` is labels on with icons off: the window tags need outer padding.
    """
    has_elapsed = shed.elapsed_section_w > 0
    has_cache   = shed.cache_section_w > 0
    n = 3 + (1 if has_elapsed else 0) + (1 if shed.has_7d else 0) + (1 if has_cache else 0) + (1 if shed.cost_section_w else 0)
    extras = iter(_split_slack(total_slack, n))
    path    = next(extras)
    elapsed = next(extras) if has_elapsed else 0

    # Spend each helper section's slack first as inter-stat breathing room
    # (separators widen from 1 toward a 3-char cap, symmetric within the
    # section), then centre whatever remains as outer padding. The section's
    # total width is unchanged — inner growth is matched by outer shrink — so
    # the divider columns are unaffected. The 5h section has two
    # separators (countdown↔pct, pct↔trend); 7d has one (pct↔trend).
    # Window tags (icons off): `⁵ʰ`/`⁷ᵈ` ride the top border right after
    # each section's leading ┬ (see `_usage_labels`), so `remain`'s own
    # anchor -- the value's real first column -- must clear the tag's 2
    # glyph-columns or the anchor lands on a column the tag already wrote,
    # dropping the label outright. Route ALL of this section's slack to
    # outer padding (skip the inner-gap widening) so there's always
    # room; symmetric outer padding also reads better than a lopsided
    # inner gap in labelled-no-icon mode.
    h5_extra = next(extras)
    gap_5h   = 1 if tagged else 1 + min(2, h5_extra // 2)   # ≤3; both 5h separators at this width
    h5_outer = h5_extra if tagged else h5_extra - 2 * (gap_5h - 1)
    h5_left  = h5_outer // 2
    gap_7d   = 1
    h7_left  = h7_right = 0
    if shed.has_7d:
        h7_extra = next(extras)
        gap_7d   = 1 if tagged else 1 + min(2, h7_extra)    # ≤3; the single 7d separator
        h7_outer = h7_extra if tagged else h7_extra - (gap_7d - 1)
        # RHS has 2 more built-in spaces than LHS (sep_rate trailing=1 vs
        # explicit-space+cache_vsep-lead=3), so bias the split left by 1.
        h7_left  = (h7_outer + 2) // 2
        h7_right = h7_outer - h7_left
    cache = next(extras) if has_cache else 0
    cost  = next(extras) if shed.cost_section_w else 0
    return _Slack(
        path=path, elapsed=elapsed, h5_left=h5_left, h5_right=h5_outer - h5_left,
        h7_left=h7_left, h7_right=h7_right, cache=cache, cost=cost, last=next(extras),
        gap_5h=gap_5h, gap_7d=gap_7d,
    )


def _floor_tag_room(slack: _Slack, has_7d: bool) -> _Slack:
    """Structural floor for the window tags, not a by-product of slack.

    The `⁵ʰ`/`⁷ᵈ` tags are 2 glyph-columns wide, so `remain`/`used`'s own
    anchor -- the value's real first column -- must clear both of those PLUS
    one more column, or the border reads `┬⁷ᵈused` with the tag and label
    flush against each other (or worse, the anchor lands on a column the tag
    already wrote and the label is dropped outright). Unconditional -- this is
    NOT gated on `justify`/slack: with `justify` off (or with zero slack),
    `h5_left`/`h7_left` never get a chance to earn this room from the N-way
    split, so the base 2 columns has to be added here regardless. The width
    budget already reserved space for it (`tag_pad` folded into `helper_w`
    before path sizing), so this never needs to borrow or grow the row.
    """
    h7_left = max(slack.h7_left, 2) if has_7d else slack.h7_left
    return slack._replace(h5_left=max(slack.h5_left, 2), h7_left=h7_left)


def _pad_path(line_path: str, extra: int) -> str:
    """Widen `line_path` by `extra` columns.

    With a git block, half goes before the ∈ separator, half after the
    branch/commit and before the dirty-status indicator (or at the end when
    absent). Without one, simple append.
    """
    plain = _ANSI_RE.sub('', line_path)
    sep_i = plain.find(_BRANCH_SEP)
    if sep_i == -1:
        return f'{line_path}{" " * extra}'
    dirty_i = _dirty_block_offset(plain, sep_i)
    # Split: half before ∈, half before dirty (or at end).
    left  = extra // 2
    right = extra - left
    # Byte offsets in the ANSI string for the two insertion points.
    b_sep = _ansi_byte_offset(line_path, sep_i)
    if dirty_i == -1:
        return line_path[:b_sep] + ' ' * left + line_path[b_sep:] + ' ' * right
    b_dirt = _ansi_byte_offset(line_path, dirty_i)
    return line_path[:b_sep] + ' ' * left + line_path[b_sep:b_dirt] + ' ' * right + line_path[b_dirt:]


def _dirty_block_offset(plain: str, sep_i: int) -> int:
    """Index of the ' ' that starts the dirty block after the ∈ separator, or -1.

    The leading-space requirement keeps a '-' inside a branch name from matching.
    """
    for i in range(sep_i + 1, len(plain) - 1):
        if plain[i] == ' ' and plain[i + 1] in _DIRTY_CHARS:
            return i
    return -1


def _balance_elapsed(content: str, section_w: int, extra: int) -> tuple[str, int]:
    """Centre the elapsed cell, giving it `extra` more columns.

    `content` may already carry asymmetric leading padding baked in by the
    renderer's fixed-width `rjust` (elapsed_section right-justifies to a
    constant cell width). Strip that baked-in run of leading spaces and fold it
    back into the slack pool before splitting, so the TOTAL whitespace either
    side of the visible digits ends up balanced -- not just the slack added
    here. This applies even with no slack: a sibling section (e.g. `fit_path`
    crossing a growth threshold) can consume the entire row's slack in the same
    pass, while the elapsed cell's own baked-in asymmetry is still present and
    otherwise never gets corrected.
    """
    plain      = _ANSI_RE.sub('', content)
    baked_left = len(plain) - len(plain.lstrip(' '))
    if baked_left:
        b_end   = _ansi_byte_offset(content, baked_left)
        content = content[:b_end].rstrip(' ') + content[b_end:]
    total_pad = baked_left + extra
    if not total_pad:
        return content, section_w
    # Ceiling on the left: an odd `total_pad` biases the extra column ahead of
    # `clear` rather than into the clear<->session gap, keeping the leading
    # margin from reading thinner than the section's other outer paddings.
    left = (total_pad + 1) // 2
    return f'{" " * left}{content}{" " * (total_pad - left)}', section_w + extra


def _justify_toprow(inp: _TopRowInputs, shed: _TopRowShed) -> tuple[_TopRowShed, _Slack]:
    """Apply `cfg.justify` to the shed result: widened path, helpers and elapsed.

    Falls through silently when there is no slack (D3).
    """
    cfg         = inp.view.cfg
    tagged      = cfg.labels and not cfg.show_icons
    total_slack = shed.target_w - _visible_width(shed.line_path)
    slack       = _Slack()
    if cfg.justify and total_slack > 0:
        slack = _justify_slack(shed, total_slack, tagged)
        if slack.gap_5h != 1 or slack.gap_7d != 1:
            # `_rate_helpers` always computes BOTH helpers regardless of
            # `include_7d` (that gate lives in the caller, `model_right_section`,
            # not here) -- so unconditionally reassigning `helper_7d` from this
            # call would resurrect a 7d section the shed loop already dropped
            # for width (`has_7d=False`), and that resurrected text would leak
            # straight into the helper text un-padded -- silently overflowing
            # the row by the 7d section's full width. Only accept the widened
            # helper_7d when 7d is actually still active.
            helper_5h, helper_7d = inp.r._rate_helpers(
                inp.view.session.rate_limits, slack.gap_5h, slack.gap_7d, show_icons=cfg.show_icons,
            )
            shed = shed._replace(helper_5h=helper_5h, helper_7d=helper_7d if shed.has_7d else shed.helper_7d)
        if slack.path:
            shed = shed._replace(line_path=_pad_path(shed.line_path, slack.path))
    if tagged:
        slack = _floor_tag_room(slack, shed.has_7d)
    if cfg.justify and shed.elapsed_section_w > 0:
        content, section_w = _balance_elapsed(shed.elapsed_content, shed.elapsed_section_w, slack.elapsed)
        shed = shed._replace(elapsed_content=content, elapsed_section_w=section_w)
    return shed, slack


class _TopRow(NamedTuple):
    """The assembled top row, with the columns its borders and labels need."""
    middle:          str                 # path | [elapsed |] helper [| cache] [| cost]
    path_w:          int
    helper_w:        int
    shed:            _TopRowShed         # justified sections; cache/cost already padded
    padded_5h:       str
    padded_7d:       str
    path_div_col:    int
    elapsed_div_col: int | None
    sep_rate_col:    int | None
    cache_div_col:   int | None
    cost_div_col:    int | None

    @property
    def helper_anchor(self) -> int:
        return self.elapsed_div_col if self.elapsed_div_col is not None else self.path_div_col

    @property
    def cols(self) -> tuple[int, ...]:
        """Every │ in the content row must have a matching ┬/┴ on the borders
        above and below."""
        cols = (self.path_div_col, self.elapsed_div_col, self.sep_rate_col, self.cache_div_col, self.cost_div_col)
        return tuple(c for c in cols if c is not None)


def _assemble_top_row(inp: _TopRowInputs, shed: _TopRowShed, slack: _Slack, fill: float) -> _TopRow:
    r, width, cfg     = inp.r, inp.width, inp.view.cfg
    tagged            = cfg.labels and not cfg.show_icons
    elapsed_section_w = shed.elapsed_section_w
    path_w            = _visible_width(shed.line_path)

    path_div_col = 3 + path_w + 2
    vsep         = r.vsep_block(path_div_col, width, fill=fill, leader=True)

    elapsed_div_col: int | None = None
    elapsed_vsep = ''
    if elapsed_section_w:
        elapsed_div_col = path_div_col + elapsed_section_w
        elapsed_vsep    = r.vsep_block(elapsed_div_col, width, fill=fill, leader=True, lead=1)

    helper_anchor = elapsed_div_col if elapsed_div_col is not None else path_div_col

    # Build the helper section from the 5h and (optional) 7d sub-sections.
    # When 7d is active, join them with a proper vsep │ that receives ┬/┴ elbows.
    # helper content starts at absolute col helper_anchor + 2 (one col for trailing
    # space of the preceding vsep block; then content at +2 after that │ col).
    padded_5h = shed.helper_5h
    if slack.h5_left or slack.h5_right:
        padded_5h = f'{" " * slack.h5_left}{padded_5h}{" " * slack.h5_right}'
    sep_rate_col: int | None = None
    sep_rate_vsep = ''
    if shed.has_7d:
        sep_rate_col  = helper_anchor + 2 + _visible_width(padded_5h) + 2
        sep_rate_vsep = r.vsep_block(sep_rate_col, width, fill=fill, leader=True)
    padded_7d = shed.helper_7d
    if slack.h7_left or slack.h7_right:
        padded_7d = f'{" " * slack.h7_left}{padded_7d}{" " * slack.h7_right}'
    helper_text = f'{padded_5h}{sep_rate_vsep}{padded_7d}'
    helper_w    = _visible_width(helper_text)

    if slack.cache:
        # Sibling cells (session/5h/7d) settle near a 3-column left margin
        # after their vsep. cache_vsep's trailing already supplies 2 of
        # those, so 1 more space matches the convention; the rest of the
        # slack goes to the right, same as the "value hugs the divider,
        # padding trails" shape the other cells converge on at this width.
        # In icons-off/labels-on mode, `middle`'s own literal leading space
        # (ahead of cache_vsep, below) plus cache_vsep's 2-space trailing
        # already puts the value flush at the section's 2-column margin, so
        # the extra column growing the left margin further would overshoot
        # the value's target column relative to the `cache` border label --
        # route it all to the right there instead.
        left = 0 if tagged else min(slack.cache, 1)
        shed = shed._replace(
            cache_content   = f'{" " * left}{shed.cache_content}{" " * (slack.cache - left)}',
            cache_section_w = shed.cache_section_w + slack.cache,
        )

    cache_div_col = helper_anchor + helper_w + _VSEP_W if shed.cache_section_w else None
    cache_vsep    = r.vsep_block(cache_div_col, width, fill=fill, leader=False) if cache_div_col else ''

    # The leading space before cache_vsep is the +1 in cache_div_col accounting.
    middle = f'{shed.line_path}{vsep}'
    if elapsed_section_w:
        middle = f'{middle}{shed.elapsed_content}{elapsed_vsep}'
    middle = f'{middle}{helper_text}'
    if shed.cache_section_w:
        middle = f'{middle} {cache_vsep}{shed.cache_content}'
    cost_div_col: int | None = None
    if shed.cost_section_w:
        # Same shape as the cache cell: a space, a 2-space lead, then │.
        cost_div_col = 3 + _visible_width(middle) + 3
        left         = 0 if tagged else min(slack.cost, 1)
        shed = shed._replace(
            cost_content   = f'{" " * left}{shed.cost_content}{" " * (slack.cost - left)}',
            cost_section_w = shed.cost_section_w + slack.cost,
        )
        middle = f'{middle} {r.vsep_block(cost_div_col, width, fill=fill, leader=False)}{shed.cost_content}'

    return _TopRow(
        middle, path_w, helper_w, shed, padded_5h, padded_7d,
        path_div_col, elapsed_div_col, sep_rate_col, cache_div_col, cost_div_col,
    )


def _changes_labels(top: _TopRow) -> list[tuple[str, int]]:
    """`changes`: over the git dirty block.

    The dirty block sits at the right end of the path content (justify pads
    before it, so it always abuts the path divider), leaving only a few fill
    columns to its right — too few for the 7-glyph word. So RIGHT-align the
    label to the dirty block's right edge (path content end, column
    `2 + path_w`); it extends left over the branch fill and shows in full.
    """
    plain = _ANSI_RE.sub('', top.shed.line_path)
    sep_i = plain.find(_BRANCH_SEP)
    if sep_i == -1 or _dirty_block_offset(plain, sep_i) == -1:
        return []
    # +3, not +1: the dirty block's right edge is column `2 + path_w`, but the
    # path's own trailing 2-space margin (baked into
    # `path_div_col = 3 + path_w + 2`) sits between that edge and the divider --
    # so a +1 anchor lands 2 columns short of flush against the ┬.
    return [('changes', max(3, 2 + top.path_w - len('changes') + 3))]


def _elapsed_labels(top: _TopRow, show_icons: bool, clear_str: str) -> list[tuple[str, int]]:
    """Measured from the rendered timers.

    With a clear timer the cell is [glyph, clear, session] (the clear-only
    degradation tier drops the trailing session token); with no clear timer it
    is just the session clock. `clear` is emitted ONLY when the clear timer is
    displayed — never over a value that isn't there.
    """
    if not top.shed.elapsed_section_w:
        return []
    offsets = _token_offsets(_ANSI_RE.sub('', top.shed.elapsed_content))
    base    = top.path_div_col + 2
    if not clear_str:
        return [('session', base + offsets[0])] if offsets else []
    # When show_icons hides the leading GLYPH_CLEAR, the token walk starts one
    # position later — index 0 is the clear value itself rather than the glyph
    # — so clear/session shift left by one, mirroring `_usage_labels`.
    shift = 0 if show_icons else -1
    return [
        (label, base + offsets[i + shift])
        for label, i in (('clear', 1), ('session', 2))
        if len(offsets) >= i + 1 + shift
    ]


def _usage_labels(top: _TopRow, show_icons: bool) -> list[tuple[str, int]]:
    """5h and 7d cells: the window over the glyph, then one label per sub-value.

    5h tokens are [glyph, …]: the full countdown form is
    [glyph, (-h:mm), used%, burn-glyph, burn%] (distinguished by the
    countdown's leading '('); the compact form is [glyph, used%, ∞] and
    carries only `used`. When show_icons hides the leading glyph, the token
    walk starts one position later — index 0 is the value itself rather than
    the glyph — so the whole label sequence shifts left by one (`shift`).
    """
    labels: list[tuple[str, int]] = []
    shift      = 0 if show_icons else -1
    plain      = _ANSI_RE.sub('', top.padded_5h)
    offsets    = _token_offsets(plain)
    base       = top.helper_anchor + 2
    burn_label = 'burn rate' if show_icons else 'rate'
    # No icon to carry the "which window" cue (show_icons off): the window tag
    # rides the top border itself, right after the section's own leading ┬, one
    # column ahead of where the icon would have sat.
    if not show_icons:
        labels.append(('5h', top.helper_anchor + 1))
    if offsets and show_icons:
        labels.append(('5h', base + offsets[0]))
    if offsets and len(offsets) >= 2 + shift:
        second = plain[offsets[1 + shift]]
        if second == '(':
            labels.append(('remain', base + offsets[1 + shift]))
            if len(offsets) >= 3 + shift:
                labels.append(('used', base + offsets[2 + shift]))
            if len(offsets) >= 4 + shift:
                labels.append((burn_label, base + offsets[3 + shift]))
        elif second != '∞':
            labels.append(('used', base + offsets[1 + shift]))

    if not top.shed.has_7d or top.sep_rate_col is None:
        return labels
    # 7d tokens: [glyph, used%, burn-glyph, burn%].
    offsets = _token_offsets(_ANSI_RE.sub('', top.padded_7d))
    base    = top.sep_rate_col + 2
    if not show_icons:
        labels.append(('7d', top.sep_rate_col + 1))
    if not offsets:
        return labels
    if show_icons:
        labels.append(('7d', base + offsets[0]))
    if len(offsets) >= 2 + shift:
        labels.append(('used', base + offsets[1 + shift]))
    if len(offsets) >= 3 + shift:
        labels.append((burn_label, base + offsets[2 + shift]))
    return labels


def _value_label(label: str, content: str, div_col: int) -> list[tuple[str, int]]:
    """Anchor `label` on the value's own first glyph, so left-padding growth
    doesn't drift it off the value.

    Content starts 3 cols after the cell's divider col. +1 past the value's own
    first column: the superscript glyph is visually narrower than the digit it
    sits above, so nudging one column right centres it over the value.
    """
    offsets = _token_offsets(_ANSI_RE.sub('', content))
    return [(label, div_col + 3 + offsets[0] + 1)] if offsets else []


def _top_labels(view: SessionView, top: _TopRow, clear_str: str) -> list[tuple[str, int]]:
    """Section labels (cfg.labels): superscript captions overlaid onto the top
    border above the path/model row.

    Each anchor is measured from the *rendered* content below it (ANSI
    stripped, value token offsets), so a label's first glyph sits over the
    value it names regardless of that value's width. Labels are appended
    left-to-right; the border primitive truncates/drops them at any elbow,
    corner, session id, or pill so a wrong column is cosmetic-only.
    """
    if not view.cfg.labels:
        return []
    show_icons = view.cfg.show_icons
    labels = _changes_labels(top)
    labels += _elapsed_labels(top, show_icons, clear_str)
    labels += _usage_labels(top, show_icons)
    if top.shed.cache_section_w and top.cache_div_col is not None:
        labels += _value_label('cache', top.shed.cache_content, top.cache_div_col)
    if top.cost_div_col is not None:
        labels += _value_label('cost', top.shed.cost_content, top.cost_div_col)
    return labels


def _header_rows(
    top: _TopRow, labels: list[tuple[str, int]], pill: Pill | None, last_extra: int, width: int,
) -> list[RowSpec]:
    """The top border and the path/model content row."""
    shed = top.shed
    if pill is not None:
        return [
            RowSpec('top_border', downs=top.cols, pill=pill, labels=labels),
            RowSpec('content', content=f'{top.middle}{" " * last_extra}', right_pill=shed.right_text),
        ]
    # Measure with the cell widths rather than `middle` alone: the elapsed vsep
    # is built with `lead=1` (4 visible cols, not the generic 5), so the sum
    # must not count a full vsep for it -- otherwise right_text (which carries
    # no trailing space of its own) lands flush against the closing border at
    # widths 79-81 (ascii/justify).
    pad = max(1, (width - 3) - (top.path_w + _VSEP_W + shed.elapsed_section_w + top.helper_w + shed.cache_section_w + (1 if shed.cache_section_w else 0) + shed.cost_section_w + shed.right_w))
    return [
        RowSpec('top_border', downs=top.cols, labels=labels),
        RowSpec('content', content=f'{top.middle}{" " * pad}{shed.right_text}'),
    ]


class _SectionRows:
    """Rows below row 2, with the elbow state threaded between sections.

    The first separator after row 2 threads `ups` back into its cell dividers
    and is drawn as the heavy "seam" marking the static->dynamic split. Only the
    first one — later inter-section separators keep their normal style. When
    nothing dynamic follows, no seam is drawn (the bottom border closes off).
    """

    def __init__(self, rows: list[RowSpec], pending_ups: tuple[int, ...]) -> None:
        self.rows         = rows
        self.pending_ups  = pending_ups
        self.seam_pending = True

    def sep_kind(self, normal: str) -> str:
        if self.seam_pending:
            self.seam_pending = False
            return 'separator_seam'
        return normal

    def separator(self, view: SessionView, label: str, kind: str = 'separator_dim') -> None:
        labels: list[tuple[str, int]] = [(label, 3)] if view.cfg.labels else []
        self.rows.append(RowSpec(self.sep_kind(kind), ups=self.pending_ups, labels=labels))


def _add_usage_sections(sections: _SectionRows, view: SessionView, tick: TickRecord, width: int, r: Renderer, fill: float) -> None:
    """Tool-use counts row and "tokens over time" row."""
    # Per-tool tool_use counts row (wide-only), directly under row 2.
    # Full-width content with no internal │, so it threads no ┬/┴ of its
    # own — the leading separator closes row 2's dividers.
    # Zero-state (no counted tool uses since /clear): omit both rows, leave
    # pending_ups intact so the next section inherits those ┴.
    tc = view.tool_counts
    if view.cfg.show_tool_uses and tc.counts:
        sections.separator(view, TOOL_COUNTS_LABEL)
        sections.rows.append(RowSpec('content', content=r.tool_counts_row(tc.counts, width, fill=fill)))
        sections.pending_ups = ()

    # Standalone "tokens over time" row (rate label + live sparkline), off by
    # default (`cfg.show_tokens_over_time`).
    if view.cfg.show_tokens_over_time:
        sections.separator(view, 'tokens over time')
        sections.rows.append(RowSpec('content', content=r.tokens_over_time(
            tick.tok_rate, view.session.session_id, width, fill=fill, show_icons=view.cfg.show_icons,
        )))
        sections.pending_ups = ()


def tasks_fit_beside_agents(width: int) -> bool:
    'Whether a wide box of `width` columns has room for the task list next to the agent section.'
    return width >= TASKS_SIDE_MIN_WIDTH


def _add_agent_sections(
    sections: _SectionRows, view: SessionView, subagents: RunningSubagents, tasks: TaskList,
    width: int, r: Renderer, fill: float,
) -> None:
    """Agent rows (main first), with the task list to their left when it fits.

    Every row carries its own command/thinking activity plus the shared
    cpu/mem/time columns; there is no separate shell commands section. A box too
    narrow for both columns omits the task list; it is never stacked.
    """
    last_prompt_ts = read_last_prompt_ts(view.session.session_id)
    visible_subs   = subagents.visible(time.time(), last_prompt_ts, view.cfg.agents.finished_display_seconds)
    visible_subs   = select_visible_cohort(
        visible_subs, subagent_cap(view), retention=view.cfg.agents.finished_display_seconds,
    )

    if tasks.is_visible() and tasks_fit_beside_agents(width):
        _add_split_section(sections, view, visible_subs, tasks, width, r, fill)
        return
    lines, labels = agents_rows(
        view, r, width, visible_subs, labelled=view.cfg.labels,
        per_agent=view.tool_counts.per_agent, twoline=True, ups=sections.pending_ups,
    )
    # Consume the seam slot even when the separator directly above already
    # serves as the section rule (no token rows at this width).
    attach_labels(sections.rows, labels, kind=sections.sep_kind('separator_dim'), ups=sections.pending_ups)
    sections.rows.extend(RowSpec('content', content=line) for line in lines)
    sections.pending_ups = ()


def _add_split_section(
    sections: _SectionRows, view: SessionView, visible_subs: list[RunningSubagent], tasks: TaskList,
    width: int, r: Renderer, fill: float,
) -> None:
    """Task list (left) and agent rows (right), top-aligned around one divider.

    The task column is as wide as its longest line, up to 45% of the box, and
    never takes the agent column below `TASKS_SIDE_AGENT_MIN_W`.
    """
    inner   = width - 4
    ceiling = min(SUBAGENT_TREE_PLAN_WIDTH, inner * 45 // 100, inner - 3 - TASKS_SIDE_AGENT_MIN_W)
    content = plan_content_width(r.task_row(tasks, ceiling))
    left_w  = min(content + SUBAGENT_TREE_PLAN_PAD, ceiling)
    right_w = inner - 3 - left_w
    divider_col = 3 + left_w + 1  # 1-indexed border column of the │
    shift       = left_w + 3      # the right column starts this far into the content

    # `agents_rows` lays out a box of its own: give it one whose content is
    # `right_w` wide, then move its label columns (and the elbows it must
    # avoid) between that box and this one.
    lines, labels = agents_rows(
        view, r, right_w + 4, visible_subs, labelled=view.cfg.labels,
        per_agent=view.tool_counts.per_agent, twoline=True,
        ups=tuple(col - shift for col in sections.pending_ups),
    )
    if view.cfg.labels:
        labels = [('plan', 3), *((label, col + shift) for label, col in labels)]
    sections.rows.append(RowSpec(
        sections.sep_kind('separator_dim'), ups=sections.pending_ups, downs=(divider_col,), labels=labels,
    ))
    divider = f'{r.grad_at(divider_col - 1, width, fill=fill)}{BOX_V}{RESET}'
    sections.rows.extend(
        RowSpec('content', content=line)
        for line in zip_columns(r.task_row(tasks, left_w), lines, left_w, right_w, divider)
    )
    sections.pending_ups = (divider_col,)


def _add_closing_sections(
    sections: _SectionRows, view: SessionView, openspec_bars: list[str], width: int, r: Renderer, fill: float,
) -> None:
    """Workflow cohort, openspec bars and the bottom border."""
    # Workflow cohort: each visible run as a header / per-agent rows / summary
    # block, after the subagent cohort and task row. The leading separator
    # closes off any still-pending dividers so the plain content rows below
    # carry no elbows.
    wf_rows = build_workflow_rows(view, width, r, per_agent=True, fill=fill)
    if wf_rows:
        # Two-column workflow blocks embed a dashed column divider in every row,
        # but it floats free of the frame — no ┬/┴ elbows thread it into the
        # separator above the header or the border below the summary. The dashed
        # bar reads as an internal hint rather than splitting the box in two.
        sections.separator(view, 'workflow')
        sections.rows.extend(wf_rows)
        sections.pending_ups = ()

    if not openspec_bars:
        sections.rows.append(RowSpec('bottom_border', ups=sections.pending_ups))
        return
    sections.separator(view, 'specs', kind='separator')
    sections.rows.extend(RowSpec('content', content=bar) for bar in openspec_bars)
    sections.rows.append(RowSpec('bottom_border'))


def _openspec_bars(changes: list[tuple[str, int, int]], width: int, r: Renderer) -> list[str]:
    title_cap = max(10, width - 45)
    title_w   = min(40, title_cap, max((len(n) for n, _, _ in changes), default=25))
    return [r.openspec_bar(name, d, t, width, title_w) for name, d, t in changes]


def build_wide(
    view: SessionView,
    tick: TickRecord,
    width: int,
    r: Renderer,
    soft_limit: int = DEFAULT_SOFT_LIMIT,
) -> LayoutSpec:
    session   = view.session
    day_cost  = tick.day_cost
    sess_cost = view.session_cost
    subagents = view.subagents
    tasks     = view.tasks
    changes   = view.changes
    elapsed   = view.elapsed
    git       = view.git

    ctx          = session.context_window
    total_tokens = ctx.total_input_tokens + ctx.total_output_tokens
    fill         = min(total_tokens / soft_limit, 1.0)

    effort_for_bg = session.effort.level if session.thinking.enabled else ''
    pill_pct      = r._model_bg_pct(effort_for_bg)
    pill_anchor, pill_shift = r._model_anchor_pair(session.model_name) if pill_pct else ((0,0,0), (0,0,0))

    openspec_bars = _openspec_bars(changes, width, r)

    cache_cd  = view.cache_countdown
    clear_str = _clear_timer(view)
    inp = _TopRowInputs(
        view=view, r=r, width=width, pill_pct=pill_pct, git=git, sess_cost=sess_cost,
        day_cost=day_cost, elapsed=elapsed, clear_str=clear_str, cache_cd=cache_cd,
    )
    shed, slack = _justify_toprow(inp, _shed_toprow(inp))

    pill: Pill | None = None
    if pill_pct:
        pill = Pill(start=width - shed.right_w + 1, end=width, anchor=pill_anchor, shift=pill_shift, pct=pill_pct)

    top  = _assemble_top_row(inp, shed, slack, fill)
    rows = _header_rows(top, _top_labels(view, top, clear_str), pill, slack.last, width)

    context_row = _context_row(view, tick, width, r, soft_limit, fill)
    rows.append(RowSpec('separator_dim', ups=top.cols, downs=context_row.cols, pill=pill, labels=context_row.labels, label_spans=context_row.spans))
    rows.append(RowSpec('content', content=context_row.line))

    sections = _SectionRows(rows, pending_ups=context_row.cols)
    _add_usage_sections(sections, view, tick, width, r, fill)
    _add_agent_sections(sections, view, subagents, tasks, width, r, fill)
    _add_closing_sections(sections, view, openspec_bars, width, r, fill)

    append_error_row(rows, view.cfg, width, r)
    spec = LayoutSpec(width=width, fill=fill, session_id=session.session_id)
    spec.rows = rows
    return spec


def render_layout(spec: LayoutSpec, r: Renderer, timing: str = '', version: str = '') -> list[str]:
    lines: list[str] = []
    for row in spec.rows:
        if row.kind == 'top_border':
            lines.append(r.border_top(spec.width, spec.session_id, downs=row.downs, fill=spec.fill, pill=row.pill, labels=tuple(row.labels)))
        elif row.kind == 'bottom_border':
            lines.append(r.border_bottom(spec.width, ups=row.ups, fill=spec.fill, timing=timing, version=version))
        elif row.kind == 'separator':
            lines.append(r.border_separator(spec.width, ups=row.ups, downs=row.downs, fill=spec.fill, labels=tuple(row.labels)))
        elif row.kind == 'separator_seam':
            # Static->dynamic split: a full-brightness solid rule (vs the dotted-dim
            # separators between dynamic sections). Renders via the solid separator.
            lines.append(r.border_separator(spec.width, ups=row.ups, downs=row.downs, fill=spec.fill, labels=tuple(row.labels)))
        elif row.kind == 'separator_dim':
            lines.append(r.border_separator_dim(spec.width, downs=row.downs, ups=row.ups, fill=spec.fill, pill=row.pill, pill_edge=row.pill_edge, labels=tuple(row.labels), label_spans=tuple(row.label_spans)))
        elif row.kind == 'content':
            lines.append(r.border_line(row.content, spec.width, fill=spec.fill, bg_lead=row.bg_lead, bg_trail=row.bg_trail, pill_flush=row.pill_flush, right_pill=row.right_pill))
    return lines

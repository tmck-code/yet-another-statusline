"""BorderRenderer: elbow/pill/fill math for top, bottom, separator, and line borders."""

from __future__ import annotations

from yas.constants import (
    BOX_ARC_BL,
    BOX_ARC_BR,
    BOX_ARC_TL,
    BOX_ARC_TR,
    BOX_CROSS,
    BOX_H,
    BOX_H_DASH,
    BOX_H_DASH2,
    BOX_H_DASH4,
    BOX_T_DOWN,
    BOX_T_LEFT,
    BOX_T_RIGHT,
    BOX_T_UP,
    BOX_V,
    ELLIPSIS,
    BOLD,
    BOLD_OFF,
    ITALIC,
    LABEL_ABBREVIATIONS,
    RESET,
)
from yas.render.gradient import GradientEngine
from yas.render.pill import Pill
from yas.render.text import _visible_width, superscript


# Junction glyphs a label may be drawn over (never corners or side tees).
_ELBOW_CHARS = frozenset((BOX_T_DOWN, BOX_T_UP, BOX_CROSS))


def _shrink_to_boundary(text: str, run_len: int) -> str | None:
    """Longest whole-word prefix of `text` (splitting on spaces, so a `/`
    surrounded by spaces is its own token) that, plus a trailing `ELLIPSIS`,
    fits within `run_len` visible columns. Returns `None` if not even the
    first token fits — this is a last-resort shrink, never a mid-word cut.
    """
    tokens = text.split(' ')
    for i in range(len(tokens), 0, -1):
        prefix = ' '.join(tokens[:i])
        cand = superscript(prefix) + ELLIPSIS
        if len(cand) <= run_len:
            return cand
    return None


def _fit_label(text: str, run_len: int) -> str | None:
    """Best renderable form of `text` that fits in `run_len` columns, or
    `None` if the label should be dropped. Tried in order:

    1. The label in full (no shrink needed).
    2. A caller-recognised abbreviation (`LABEL_ABBREVIATIONS`), in full.
    3. A word/separator-boundary-safe shrink of the abbreviation (if one
       exists) or, failing that, of the original text — a shortened prefix
       plus `ELLIPSIS`, built only from whole tokens so it never cuts a word
       in half.
    4. Dropped — no readable form fits this run.
    """
    sup = superscript(text)
    if len(sup) <= run_len:
        return sup
    abbrev = LABEL_ABBREVIATIONS.get(text, '')
    if abbrev:
        sup_abbrev = superscript(abbrev)
        if len(sup_abbrev) <= run_len:
            return sup_abbrev
        shrunk = _shrink_to_boundary(abbrev, run_len)
        if shrunk is not None:
            return shrunk
    return _shrink_to_boundary(text, run_len)


def _overlay_labels(chars: list[str], fills: list[bool], labels: tuple[tuple[str, int], ...]) -> None:
    """Overlay superscript labels onto fill-only columns of a 0-indexed buffer.

    Each label is `(text, start_col)` with `start_col` 1-indexed — the column
    it names, not a fixed print position. Elbows, corners, session id, and
    pill columns are never fill, so they split the border into runs of
    contiguous fill columns. Corners, session id and pill columns are never
    overwritten; an elbow is only overwritten as the last resort below.

    A label whose anchor doesn't sit in a fill run is dropped unless the
    displaced pass can place it. Placement runs in three passes, in label
    order within each, so an elbow alone never moves, shortens or drops a
    label away from the column it names:

    1. **Anchored** (`_place_at_anchor`): the full label fits whole on
       elbow-free fill starting exactly at its anchor, with a fill column to
       spare from every placed label.
    2. **Over elbows** (`_place_over_elbows`): otherwise, the full label is
       written whole at its anchor over the fill and `┬┴┼` cells it covers
       (one cell for one cell; uncovered elbows stay), keeping a border cell
       from every placed label and never touching a corner, session id or
       pill. Running after every elbow-free anchored placement means a label
       drawn over an elbow can never take cells an elbow-free label needs.
    3. **Displaced** (`_place_displaced`), only for labels blocked in 1-2 by
       another label, a corner, the session id or a pill: the whole position
       closest to the anchor keeping a gap from placed labels (elbows may be
       covered there if needed), then the abbreviation, then an ellipsis
       shrink that keeps the gap, else the label is dropped.

    Two labels are therefore never adjacent: a border cell always separates
    them. A gap is never made by truncating a label.
    """
    placed = [False] * len(chars)
    pending = [(t, c) for t, c in labels if not _place_at_anchor(chars, fills, placed, t, c - 1)]
    deferred = [
        (t, c) for t, c in pending
        if not (0 <= c - 1 < len(fills) and _place_over_elbows(chars, fills, placed, [superscript(t)], c - 1))
    ]
    for text, start_col in deferred:
        _place_displaced(chars, fills, placed, text, start_col - 1)


def _free_starts(fills: list[bool], size: int, floor: int, hi: int) -> list[int]:
    'Starts of the all-fill windows of `size` columns in 0-indexed `[floor, hi)`.'
    return [s for s in range(floor, min(hi, len(fills)) - size + 1) if all(fills[s:s + size])]


def _packs(fills: list[bool], forms: list[str], floor: int, hi: int) -> bool:
    'Whether every form fits in `[floor, hi)`, in order, a fill column apart.'
    for form in forms:
        starts = _free_starts(fills, len(form), floor, hi)
        if not starts:
            return False
        floor = starts[0] + len(form) + 1
    return True


def _overlay_cell_labels(
    chars:  list[str],
    fills:  list[bool],
    labels: tuple[tuple[str, int], ...],
    spans:  tuple[tuple[int, int], ...],
) -> None:
    """Overlay labels that each belong to a cell, never over a non-fill column.

    `spans[i]` is the inclusive 1-indexed column range of the cell `labels[i]`
    names. Labels are given left to right. Each takes the free position in its
    span nearest its anchor (ties go left), at least one column past the label
    before it, preferring positions that leave room for the rest of its cell.
    The full text is tried first, then its `LABEL_ABBREVIATIONS` entry; with
    room for neither the label is dropped.
    """
    floor = 0  # first 0-indexed column the next label may start on
    for i, ((text, col), (lo, hi)) in enumerate(zip(labels, spans)):
        rest = [superscript(t) for (t, _), span in zip(labels[i + 1:], spans[i + 1:]) if span == (lo, hi)]
        for form in filter(None, (text, LABEL_ABBREVIATIONS.get(text))):
            out    = superscript(form)
            size   = len(out)
            starts = _free_starts(fills, size, max(lo - 1, floor), hi)
            if starts:
                roomy = [s for s in starts if _packs(fills, rest, s + size + 1, hi)]
                start = min(roomy or starts, key=lambda s: (abs(s - (col - 1)), s))
                chars[start:start + size] = out
                floor = start + size + 1
                break


def _claim(chars: list[str], fills: list[bool], placed: list[bool], out: str, start: int) -> None:
    for offset, g in enumerate(out):
        chars[start + offset] = g
        fills[start + offset] = False  # claim the column so later labels yield to it
        placed[start + offset] = True


def _gap_run(fills: list[bool], placed: list[bool], run: tuple[int, int]) -> tuple[int, int]:
    """`run` trimmed by one column on each side that touches a placed label,
    so a label written inside it keeps a fill column from its neighbour.
    May be empty (start > end).
    """
    start, end = run
    if start - 1 >= 0 and placed[start - 1]:
        start += 1
    if end + 1 < len(placed) and placed[end + 1]:
        end -= 1
    return start, end


def _place_at_anchor(chars: list[str], fills: list[bool], placed: list[bool], text: str, idx: int) -> bool:
    """Write the full label starting exactly at `idx` on elbow-free fill if it
    fits there and keeps a fill column from every placed label. Returns
    whether it was placed.
    """
    if idx < 0 or idx >= len(fills) or not fills[idx]:
        return False
    out = superscript(text)
    end = idx + len(out)
    if end > len(fills) or not all(fills[idx:end]):
        return False
    if (idx > 0 and placed[idx - 1]) or (end < len(placed) and placed[end]):
        return False
    _claim(chars, fills, placed, out, idx)
    return True


def _reach(fills: list[bool], anchor: int, span: int, start: int, size: int) -> int | None:
    """How far a window of `size` columns at `start` is from `anchor`, or
    `None` if it is not an allowed home for the label. Windows covering a fill
    anchor are 0 away; a window starting right of a fill anchor must start
    inside the label's nominal span (`span` columns from the anchor) with at
    most one elbow in between. An
    anchor on a lone elbow (fill on both sides) allows windows on either side,
    at most `size` columns away. Anything else is not allowed.
    """
    end = start + size - 1
    if fills[anchor]:
        if start <= anchor <= end:
            return 0
        past = anchor < start < anchor + span and fills[anchor:start].count(False) <= 1
        return start - anchor if past else None
    lone = 0 < anchor < len(fills) - 1 and fills[anchor - 1] and fills[anchor + 1]
    dist = anchor - end if end < anchor else start - anchor
    return dist if lone and 0 < dist <= size else None


def _best_start(fills: list[bool], placed: list[bool], anchor: int, span: int, size: int, right_first: bool) -> int | None:
    """Start of the all-fill window of `size` columns nearest `anchor` (see
    `_reach`) that keeps one fill column from every placed label. Ties go to
    the smaller shift from the anchor, then to the right of the anchor when
    `right_first`, else the left. `None` if there is no such window.
    """
    n = len(fills)
    best: tuple[int, int, int, int] | None = None
    for s in range(max(0, anchor - 2 * size), min(n - size, anchor + span + size) + 1):
        if not all(fills[s:s + size]):
            continue
        if ((s > 0 and placed[s - 1]) or (s + size < n and placed[s + size])):
            continue
        reach = _reach(fills, anchor, span, s, size)
        if reach is None:
            continue
        key = (reach, abs(s - anchor), 0 if (s > anchor) == right_first else 1, s)
        if best is None or key < best:
            best = key
    return None if best is None else best[3]


def _place_displaced(chars: list[str], fills: list[bool], placed: list[bool], text: str, anchor: int) -> None:
    """Place a label that cannot sit at its anchor. For the full text, then
    its abbreviation (only if the full text cannot be placed at all):

    1. the elbow-free window closest to the anchor (`_reach`; at most the
       form's own width away from a lone-elbow anchor), keeping a fill column
       from placed labels (labels never touch). A tie goes right of the anchor
       when the label's nominal span crosses a non-fill column, else left;
    2. else the form drawn whole over the elbows at its anchor
       (`_place_over_elbows`).

    With neither, falls back to an ellipsis shrink in the anchor's run, else
    drops.
    """
    full = superscript(text)
    span = len(full)
    if not 0 <= anchor < len(fills):
        return
    right_first = not all(fills[anchor:anchor + span])
    # Full form first (elbow-free window, then drawn over the elbows), the
    # abbreviation only when the full form cannot be placed at all.
    forms = [full]
    if LABEL_ABBREVIATIONS.get(text):
        forms.append(superscript(LABEL_ABBREVIATIONS[text]))
    for form in forms:
        start = _best_start(fills, placed, anchor, span, len(form), right_first)
        if start is not None:
            _claim(chars, fills, placed, form, start)
            return
        if _place_over_elbows(chars, fills, placed, [form], anchor):
            return
    idx = _slide_off_elbow(fills, anchor)
    if idx is None:
        return  # anchor isn't on (or beside) a fill column -> drop
    run = _fill_run(fills, idx)
    run_start, run_end = _gap_run(fills, placed, run)
    if run_end < run_start:
        return
    if _fits_whole(text, run[1] - run[0] + 1) and not _fits_whole(text, run_end - run_start + 1):
        return  # whole only without the gap: drop rather than truncate for it
    out = _fit_label(text, run_end - run_start + 1)
    if out is None:
        return  # nothing readable fits this run; drop it
    # Shift left just enough to fit, never past the run's start and never
    # past the anchor (the label covers its column).
    start = max(min(max(idx, run_start), run_end - len(out) + 1), run_start)
    _claim(chars, fills, placed, out, start)


def _place_over_elbows(chars: list[str], fills: list[bool], placed: list[bool], forms: list[str], anchor: int) -> bool:
    """Last resort: write a whole form of the label over fill and elbow cells.

    No elbow-free window exists, so the label is drawn whole and overwrites the
    elbow glyphs (one cell for one cell, so the line width is unchanged); cells
    it does not cover keep their elbow. Forms are tried in order (full text,
    then its abbreviation); for each, the start nearest the anchor wins among
    starts whose span covers the anchor. Corners, session id, pill columns and
    placed labels are never overwritten, and a placed label keeps one cell of
    gap. Returns whether the label was placed.
    """
    n = len(fills)
    if not 0 <= anchor < n:
        return False
    for form in forms:
        size = len(form)
        for start in range(anchor, anchor - size, -1):
            end = start + size
            if start < 0 or end > n:
                continue
            if not all(fills[i] or chars[i] in _ELBOW_CHARS for i in range(start, end)):
                continue
            if (start > 0 and placed[start - 1]) or (end < n and placed[end]):
                continue
            _claim(chars, fills, placed, form, start)
            return True
    return False


def _fill_run(fills: list[bool], idx: int) -> tuple[int, int]:
    'Inclusive (start, end) of the contiguous fill run containing `idx`.'
    n = len(fills)
    run_start = idx
    while run_start - 1 >= 0 and fills[run_start - 1]:
        run_start -= 1
    run_end = idx
    while run_end + 1 < n and fills[run_end + 1]:
        run_end += 1
    return run_start, run_end


def _slide_off_elbow(fills: list[bool], idx: int) -> int | None:
    """Anchor index to use, or `None` to drop. A fill anchor is used as is. An
    anchor on a lone non-fill column (an elbow, with fill on both sides) slides
    one column right so the label starts just past the elbow; any wider
    non-fill region (session id, pill) still drops the label.
    """
    n = len(fills)
    if idx < 0 or idx >= n:
        return None
    if fills[idx]:
        return idx
    if 0 < idx < n - 1 and fills[idx - 1] and fills[idx + 1]:
        return idx + 1
    return None


def _fits_whole(text: str, run_len: int) -> bool:
    'True if `text` (or its abbreviation) fits `run_len` columns with no ellipsis shrink.'
    abbrev = LABEL_ABBREVIATIONS.get(text, '')
    return len(superscript(text)) <= run_len or (bool(abbrev) and len(superscript(abbrev)) <= run_len)


class BorderRenderer:
    def __init__(self, gradient: GradientEngine):
        self.gradient = gradient
        self.SESSION  = gradient.theme.session

    R = RESET

    def border_top(self, width: int, session_id: str = '', downs: tuple[int, ...] = (), fill: float = 1.0, pill: Pill | None = None, labels: tuple[tuple[str, int], ...] = ()) -> str:
        downs_set = set(downs)
        p = pill or Pill()
        def _ch(col: int) -> str:
            pc = p.border_char(col, 'top')
            if pc:
                return pc
            return BOX_T_DOWN if col in downs_set else BOX_H
        def _clr(col: int, pos: int) -> str:
            if p.active and p.start <= col <= p.end:
                return p.border_fg(col)
            return self.gradient.grad_at(pos, width, fill=fill)
        # Per-column base glyph + fill-only mask (1..width stored 0-indexed). A
        # column is fill only when it is plain '─' (overwritable by a label);
        # corners, elbows, session id, and pill columns are never fill.
        chars: list[str] = [''] * width
        fills: list[bool] = [False] * width
        # Colour prefix per column; session-id run is emitted as one block on
        # its first column so the ordered pass stays byte-identical to before.
        prefix: list[str] = [''] * width
        suffix: list[str] = [''] * width

        if p.active and p.start <= 1:
            prefix[0] = p.border_fg(p.start)
            chars[0] = p.border_char(p.start, 'top')
        else:
            prefix[0] = self.gradient.grad_at(0, width, fill=fill)
            chars[0] = BOX_ARC_TL
        if session_id:
            avail = max(0, width - 4)
            if p.active and p.end == width and p.start > 5:
                avail = max(0, min(avail, p.start - 5))
            sid = session_id if len(session_id) <= avail else session_id[:max(0, avail - 1)] + ELLIPSIS
            sid_w = _visible_width(sid)
            # cols 2 and 3 are fill-form '─'/'┬'/pill; the session id occupies
            # the next sid_w columns as a single coloured italic run.
            for col in (2, 3):
                prefix[col - 1] = _clr(col, col - 1)
                chars[col - 1] = _ch(col)
                fills[col - 1] = (chars[col - 1] == BOX_H)
            prefix[3] = self.SESSION + ITALIC
            chars[3] = sid
            suffix[3 + sid_w - 1] = '\033[23m'
            offset = 3 + sid_w
            rest = max(0, width - 4 - sid_w)
            for i in range(rest):
                col = offset + i + 1
                prefix[col - 1] = _clr(col, offset + i)
                chars[col - 1] = _ch(col)
                fills[col - 1] = (chars[col - 1] == BOX_H)
        else:
            for i in range(1, width - 1):
                col = i + 1
                prefix[col - 1] = _clr(col, i)
                chars[col - 1] = _ch(col)
                fills[col - 1] = (chars[col - 1] == BOX_H)

        if p.active and p.start <= width <= p.end:
            prefix[width - 1] = p.border_fg(width)
            chars[width - 1] = p.border_char(width, 'top')
        else:
            prefix[width - 1] = self.gradient.grad_at(width - 1, width, fill=fill)
            chars[width - 1] = BOX_ARC_TR

        _overlay_labels(chars, fills, labels)

        parts: list[str] = []
        for i in range(width):
            parts += [prefix[i], chars[i], suffix[i]]
        parts.append(self.R)
        return ''.join(parts)

    # Version-tag glyphs sweep from the theme grey (first char) to a
    # brighter-but-still-muted grey (last char) — a quiet ramp that stays
    # legible without shouting pure white against the border.
    VERSION_BRIGHT_RGB = (160, 160, 160)

    def border_bottom(self, width: int, ups: tuple[int, ...] = (), fill: float = 1.0, timing: str = '', version: str = '') -> str:
        ups_set = set(ups)
        chars: list[str] = [BOX_ARC_BL]
        for i in range(width - 2):
            chars.append(BOX_T_UP if (i + 2) in ups_set else BOX_H)
        chars.append(BOX_ARC_BR)
        # Overlay the annotation (`[timing ]version`) right-aligned into the
        # bottom edge, leaving two fill cells before the corner
        # (`…47.2ms┈v0.6.2┈┄╌─╯` — a dashed cell separates the two). Glyphs
        # land only on plain fill columns, so an
        # elbow or the corner is never disturbed and the visible width stays
        # exactly `width`. Version glyphs are remembered so the paint loop can
        # style them (bold, grey→muted-grey gradient, merging into the
        # border's own fill colour once it reaches them) apart from the timing.
        annotation = f'{timing}{BOX_H_DASH4}{version}' if timing and version else (timing or version)
        version_cols: set[int] = set()
        if annotation:
            start = width - 3 - _visible_width(annotation)
            if start >= 1:
                version_from = len(annotation) - len(version) if version else len(annotation)
                for off, g in enumerate(annotation):
                    idx = start + off
                    if 0 <= idx < width and chars[idx] == BOX_H:
                        chars[idx] = g
                        if off >= version_from:
                            version_cols.add(idx)
                # Dashed lead-in/out: up to three fill cells on each side of
                # the annotation ramp between the solid rule and the glyphs
                # (`──╌┄┈47.2ms┈v0.6.2┈┄╌──`, densest dash nearest the text).
                # Only plain fill cells are converted, so an elbow or corner
                # inside the ramp zone stops it short.
                for dist, dash in enumerate((BOX_H_DASH4, BOX_H_DASH, BOX_H_DASH2), 1):
                    left, right = start - dist, start + len(annotation) - 1 + dist
                    if left >= 1 and chars[left] == BOX_H:
                        chars[left] = dash
                    if right < width - 1 and chars[right] == BOX_H:
                        chars[right] = dash
        parts: list[str] = []
        # Same denom/t formula `grad_at` uses internally to decide fill vs
        # off -- reusing it (rather than re-deriving a separate boundary)
        # guarantees the version tag's per-character fill/grey split lands on
        # exactly the same column the border's own fill reaches, no off-by-one.
        denom = max(1, width - 1)
        for i in range(width):
            if i in version_cols:
                if (i / denom) <= fill:
                    # The border's own fill has already reached/passed this
                    # column -- let the glyph merge into the fill colour
                    # instead of the grey sweep, staying bold.
                    clr = self.gradient.grad_at(i, width, fill=fill)
                else:
                    lo, hi = min(version_cols), max(version_cols)
                    u = (i - lo) / max(1, hi - lo)
                    gr, gg, gb = self.gradient.GREY_RGB
                    br, bg, bb = self.VERSION_BRIGHT_RGB
                    vr, vg, vb = (int(gr + (br - gr) * u), int(gg + (bg - gg) * u), int(gb + (bb - gb) * u))
                    clr = f'\033[38;2;{vr};{vg};{vb}m'
                parts += [f'{BOLD}{clr}', chars[i]]
            else:
                clr = self.gradient.grad_at(i, width, fill=fill)
                if (i - 1) in version_cols:
                    clr = BOLD_OFF + clr
                parts += [clr, chars[i]]
        parts.append(self.R)
        return ''.join(parts)

    def border_separator(self, width: int, ups: tuple[int, ...] = (), downs: tuple[int, ...] = (), fill: float = 1.0, labels: tuple[tuple[str, int], ...] = ()) -> str:
        ups_set = set(ups)
        downs_set = set(downs)
        chars: list[str] = [''] * width
        fills: list[bool] = [False] * width
        prefix: list[str] = [''] * width
        prefix[0] = self.gradient.grad_at(0, width, fill=fill)
        chars[0] = BOX_T_RIGHT
        for i in range(width - 2):
            col = i + 2
            if col in downs_set and col in ups_set:
                ch = BOX_CROSS
            elif col in downs_set:
                ch = BOX_T_DOWN
            elif col in ups_set:
                ch = BOX_T_UP
            else:
                ch = BOX_H
            prefix[col - 1] = self.gradient.grad_at(i + 1, width, fill=fill)
            chars[col - 1] = ch
            fills[col - 1] = (ch == BOX_H)
        prefix[width - 1] = self.gradient.grad_at(width - 1, width, fill=fill)
        chars[width - 1] = BOX_T_LEFT
        _overlay_labels(chars, fills, labels)
        parts: list[str] = []
        for i in range(width):
            parts += [prefix[i], chars[i]]
        parts.append(self.R)
        return ''.join(parts)

    DIM_MIN  = 0.6
    DIM_RAMP = 5

    def _dim_for_col(self, col: int, elbow_cols: set[int]) -> float:
        d = min(abs(col - e) for e in elbow_cols)
        if d == 0:
            return 1.0
        return max(self.DIM_MIN, 1.0 - (1.0 - self.DIM_MIN) * (d / self.DIM_RAMP))

    def border_separator_dim(self, width: int, downs: tuple[int, ...] = (), ups: tuple[int, ...] = (), fill: float = 1.0, pill: Pill | None = None, pill_edge: str = 'bottom', labels: tuple[tuple[str, int], ...] = (), label_spans: tuple[tuple[int, int], ...] = ()) -> str:
        downs_set = set(downs)
        ups_set = set(ups)
        elbow_cols = {1, width} | downs_set | ups_set
        p = pill or Pill()
        edge = pill_edge if pill_edge == 'top' else 'bottom'
        chars: list[str] = [''] * width
        fills: list[bool] = [False] * width
        prefix: list[str] = [''] * width
        if p.active and p.start <= 1:
            prefix[0] = p.border_fg(p.start)
            chars[0] = p.border_char(p.start, edge)
        else:
            prefix[0] = self.gradient.grad_at(0, width, self._dim_for_col(1, elbow_cols), fill=fill)
            chars[0] = BOX_T_RIGHT
        for i in range(width - 2):
            col = i + 2
            pc = p.border_char(col, edge) if p.active else ''
            if pc:
                prefix[col - 1] = p.border_fg(col)
                chars[col - 1] = pc
            else:
                if col in downs_set and col in ups_set:
                    ch = BOX_CROSS
                elif col in downs_set:
                    ch = BOX_T_DOWN
                elif col in ups_set:
                    ch = BOX_T_UP
                else:
                    ch = BOX_H_DASH
                # Per-column dim factor stays baked into the colour prefix, so an
                # overlaid label glyph inherits the same dim for free.
                prefix[col - 1] = self.gradient.grad_at(i + 1, width, self._dim_for_col(col, elbow_cols), fill=fill)
                chars[col - 1] = ch
                fills[col - 1] = (ch == BOX_H_DASH)
        if p.active and p.start <= width <= p.end:
            prefix[width - 1] = p.border_fg(width)
            chars[width - 1] = p.border_char(width, edge)
        else:
            prefix[width - 1] = self.gradient.grad_at(width - 1, width, self._dim_for_col(width, elbow_cols), fill=fill)
            chars[width - 1] = BOX_T_LEFT
        if label_spans:
            # A border column stays between a cell label and the pill.
            if p.active and p.start > 1:
                fills[p.start - 2] = False
            _overlay_cell_labels(chars, fills, labels, label_spans)
        else:
            _overlay_labels(chars, fills, labels)
        parts: list[str] = []
        for i in range(width):
            parts += [prefix[i], chars[i]]
        parts.append(self.R)
        return ''.join(parts)

    def border_line(self, content: str, width: int, fill: float = 1.0, bg_lead: str = '', bg_trail: str = '', pill_flush: bool = False, right_pill: str = '') -> str:
        if right_pill:
            pill_w  = _visible_width(right_pill)
            pad     = max(0, width - 2 - _visible_width(content) - pill_w)
            left    = self.gradient.grad_at(0, width, fill=fill)
            lead    = f'{bg_lead} \033[49m' if bg_lead else ' '
            return f'{left}{BOX_V}{self.R}{lead}{content}{" " * pad}{right_pill}{self.R}'
        if pill_flush:
            pad = max(0, width - 1 - _visible_width(content))
            right = self.gradient.grad_at(width - 1, width, fill=fill)
            pad_str = ' ' * pad
            return f'{content}{pad_str}{right}{BOX_V}{self.R}'
        pad = max(0, width - 3 - _visible_width(content))
        left  = self.gradient.grad_at(0, width, fill=fill)
        right = self.gradient.grad_at(width - 1, width, fill=fill)
        lead = f'{bg_lead} \033[49m' if bg_lead else ' '
        if bg_trail and pad > 0:
            pad_str = f'{" " * (pad - 1)}{bg_trail} \033[49m'
        else:
            pad_str = ' ' * pad
        return f'{left}{BOX_V}{self.R}{lead}{content}{pad_str}{right}{BOX_V}{self.R}'

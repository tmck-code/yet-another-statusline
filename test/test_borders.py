import re

import pytest
import yas.render.borders as borders
import yas.render.gradient as gradient
import yas.renderer as renderer_mod
from yas.constants import ELLIPSIS, LABEL_ABBREVIATIONS, PILL_LEFT, PILL_RIGHT, PILL_TL, PILL_TR, PILL_BL, PILL_BR
from yas.render.pill import Pill
from yas.render.text import _visible_width, superscript
from helper import strip_ansi, touching_labels

Renderer = renderer_mod.Renderer

_ANSI = re.compile(r'\x1b\[[0-9;]*m')


def _col_glyphs(line: str) -> list[tuple[str, str]]:
    """Split an ANSI border line into (ansi_prefix, glyph) per visible column.

    The accumulated ANSI escape runs since the previous glyph form that
    column's colour prefix; the next visible character is its glyph. This lets
    a test compare the colour and glyph at column N across two renders.
    """
    out: list[tuple[str, str]] = []
    prefix = ''
    i = 0
    while i < len(line):
        m = _ANSI.match(line, i)
        if m:
            prefix += m.group(0)
            i = m.end()
            continue
        out.append((prefix, line[i]))
        prefix = ''
        i += 1
    return out


@pytest.fixture
def r() -> borders.BorderRenderer:
    g = gradient.GradientEngine()
    return borders.BorderRenderer(g)


@pytest.mark.parametrize('w', [10, 40, 55, 80, 130])
def test_border_top_width(r: borders.BorderRenderer, w: int) -> None:
    assert _visible_width(r.border_top(w)) == w


@pytest.mark.parametrize('w', [10, 40, 55, 80, 130])
def test_border_bottom_width(r: borders.BorderRenderer, w: int) -> None:
    assert _visible_width(r.border_bottom(w)) == w


@pytest.mark.parametrize('w', [10, 40, 55, 80, 130])
def test_border_separator_width(r: borders.BorderRenderer, w: int) -> None:
    assert _visible_width(r.border_separator(w)) == w


@pytest.mark.parametrize('w', [10, 40, 55, 80, 130])
def test_border_separator_dim_width(r: borders.BorderRenderer, w: int) -> None:
    assert _visible_width(r.border_separator_dim(w)) == w


def test_border_top_session_id_truncated(r: borders.BorderRenderer) -> None:
    out = r.border_top(width=20, session_id='a' * 50)
    assert _visible_width(out) == 20
    assert '…' in strip_ansi(out)


def test_border_bottom_ups_markers(r: borders.BorderRenderer) -> None:
    out = r.border_bottom(width=20, ups=(5, 10))
    stripped = strip_ansi(out)
    assert _visible_width(out) == 20
    # ups=(5, 10): column numbers 5 and 10 (1-based) → string indices 4 and 9
    assert stripped[4] == '┴'
    assert stripped[9] == '┴'


@pytest.mark.parametrize('w', [40, 55, 80, 130])
def test_border_bottom_timing_width_preserved(r: borders.BorderRenderer, w: int) -> None:
    # The run-time overlay never changes the visible width of the border.
    assert _visible_width(r.border_bottom(w, timing='47.2ms')) == w


def test_border_bottom_timing_right_aligned(r: borders.BorderRenderer) -> None:
    out = r.border_bottom(width=40, timing='47.2ms')
    stripped = strip_ansi(out)
    assert _visible_width(out) == 40
    # `…47.2ms┈┄╯`: text ends two fill cells before the corner (index w-1);
    # those cells carry the dashed lead-out ramp (densest nearest the text).
    assert stripped[-1] == '╯'
    assert stripped[-3:-1] == '┈┄'
    assert stripped[-9:-3] == '47.2ms'
    # Lead-in ramp on the left of the text, sparsest furthest out.
    assert stripped[-12:-9] == '╌┄┈'


def test_border_bottom_timing_only_overlays_fill(r: borders.BorderRenderer) -> None:
    # An elbow falling under the overlay region is preserved, not overwritten.
    out = r.border_bottom(width=40, ups=(36,), timing='47.2ms')
    stripped = strip_ansi(out)
    assert _visible_width(out) == 40
    assert stripped[35] == '┴'  # column 36 (1-based) → index 35


# --- version tag participates in the border's own context-usage fill ---------

def test_border_bottom_version_before_fill_boundary_stays_grey(r: borders.BorderRenderer) -> None:
    # `fill` hasn't reached any of the version tag's columns yet -- every
    # character keeps the muted grey→160 bold sweep, none of the fill's own
    # gradient colour.
    version = 'v0.6.2'
    width = 40
    out = r.border_bottom(width=width, version=version, fill=0.1)
    stripped = strip_ansi(out)
    idx = stripped.index(version)
    cols = _col_glyphs(out)
    for i in range(idx, idx + len(version)):
        prefix = cols[i][0]
        assert '\x1b[1m' in prefix  # still bold
        # not the fill's own gradient colour at this column
        assert r.gradient.grad_at(i, width, fill=0.1) not in prefix


def test_border_bottom_version_fully_swallowed_by_fill(r: borders.BorderRenderer) -> None:
    # `fill=1.0` -- the border's own fill has passed every column, so every
    # version glyph merges into the fill's gradient colour, still bold.
    version = 'v0.6.2'
    width = 40
    out = r.border_bottom(width=width, version=version, fill=1.0)
    stripped = strip_ansi(out)
    idx = stripped.index(version)
    cols = _col_glyphs(out)
    for i in range(idx, idx + len(version)):
        prefix = cols[i][0]
        assert '\x1b[1m' in prefix  # still bold
        assert r.gradient.grad_at(i, width, fill=1.0) in prefix


def test_border_bottom_version_partially_swallowed_by_fill(r: borders.BorderRenderer) -> None:
    # `fill` lands mid-tag: the same per-column boundary math the border
    # itself uses (`col / max(1, width - 1) <= fill`) decides, character by
    # character, which glyphs have been swallowed by the fill colour and
    # which are still on the grey sweep -- and it must agree exactly with
    # where the border's own fill/off transition sits, no off-by-one.
    version = 'v0.6.2'
    width = 40
    out = r.border_bottom(width=width, version=version, fill=1.0)
    stripped = strip_ansi(out)
    idx = stripped.index(version)
    denom = max(1, width - 1)
    # Pick a fill fraction that lands exactly between two of the tag's
    # columns (idx+2 filled, idx+3 not), derived from the same boundary
    # formula the renderer itself uses.
    fill = (idx + 2) / denom
    out = r.border_bottom(width=width, version=version, fill=fill)
    cols = _col_glyphs(out)
    for offset, ch in enumerate(version):
        i = idx + offset
        prefix = cols[i][0]
        assert '\x1b[1m' in prefix  # bold throughout, filled or not
        expect_filled = (i / denom) <= fill
        if expect_filled:
            assert r.gradient.grad_at(i, width, fill=fill) in prefix, offset
        else:
            assert r.gradient.grad_at(i, width, fill=fill) not in prefix, offset


def test_border_bottom_no_timing_unchanged(r: borders.BorderRenderer) -> None:
    # Default (no timing) is byte-identical to the bare bottom border.
    assert r.border_bottom(width=60) == r.border_bottom(width=60, timing='')


def test_border_separator_downs_marker(r: borders.BorderRenderer) -> None:
    out = r.border_separator(width=20, downs=(7,))
    stripped = strip_ansi(out)
    assert _visible_width(out) == 20
    # downs=(7,): column 7 (1-based) → string index 6
    assert stripped[6] == '┬'


def test_border_separator_ups_marker(r: borders.BorderRenderer) -> None:
    out = r.border_separator(width=20, ups=(7,))
    stripped = strip_ansi(out)
    assert _visible_width(out) == 20
    assert stripped[6] == '┴'


def test_border_separator_down_and_up_coincide(r: borders.BorderRenderer) -> None:
    out = r.border_separator(width=20, ups=(7,), downs=(7,))
    stripped = strip_ansi(out)
    assert _visible_width(out) == 20
    # a column that is both a down and an up renders the cross elbow
    assert stripped[6] == '┼'


def test_border_line_width(r: borders.BorderRenderer) -> None:
    out = r.border_line('hello', width=20)
    assert _visible_width(out) == 20


def test_border_line_right_pill_width(r: borders.BorderRenderer) -> None:
    right_pill = f'{PILL_LEFT}abc{PILL_RIGHT}'
    out = r.border_line('left', width=30, right_pill=right_pill)
    assert _visible_width(out) == 30
    stripped = strip_ansi(out)
    assert stripped.endswith(PILL_RIGHT)
    assert PILL_LEFT in stripped


def test_border_top_right_flush_pill(r: borders.BorderRenderer) -> None:
    pill = Pill(start=21, end=30, anchor=(120, 80, 80), shift=(80, 120, 80), pct=100)
    out = r.border_top(width=30, pill=pill)
    stripped = strip_ansi(out)
    assert _visible_width(out) == 30
    assert stripped[20] == PILL_TL
    assert stripped[29] == PILL_TR
    assert stripped[0] == '╭'


def test_border_separator_dim_right_flush_pill(r: borders.BorderRenderer) -> None:
    pill = Pill(start=21, end=30, anchor=(120, 80, 80), shift=(80, 120, 80), pct=100)
    out = r.border_separator_dim(width=30, ups=(5,), pill=pill)
    stripped = strip_ansi(out)
    assert _visible_width(out) == 30
    assert stripped[20] == PILL_BL
    assert stripped[29] == PILL_BR
    assert stripped[4] == '┴'


def test_ascii_mode_pill_corner_at_right_edge_is_not_blank(r: borders.BorderRenderer) -> None:
    """Regression: PILL_TR/PILL_BR landing on the box's right edge used to
    fold to ' ' in ascii mode, erasing the right corner entirely (audit
    BUG 1). It must now fold to the same '+' every other corner/elbow uses.
    """
    from yas.render.text import apply_glyph_mode

    pill = Pill(start=21, end=30, anchor=(120, 80, 80), shift=(80, 120, 80), pct=100)
    top = apply_glyph_mode(strip_ansi(r.border_top(width=30, pill=pill)), 'ascii')
    sep = apply_glyph_mode(strip_ansi(r.border_separator_dim(width=30, ups=(5,), pill=pill)), 'ascii')
    assert _visible_width(top) == 30
    assert _visible_width(sep) == 30
    assert top[29] == '+'
    assert sep[29] == '+'
    assert ' ' not in top[20:30]
    assert ' ' not in sep[20:30]


def test_ascii_mode_pill_corner_over_divider_elbow_is_not_blank(r: borders.BorderRenderer) -> None:
    """Regression: a pill corner coinciding with a content divider column
    used to blank the '┬'/'┴' elbow underneath it in ascii mode instead of
    falling through to a real corner glyph (audit BUG 1).
    """
    from yas.render.text import apply_glyph_mode

    pill = Pill(start=15, end=20, anchor=(120, 80, 80), shift=(80, 120, 80), pct=100)
    top = apply_glyph_mode(strip_ansi(r.border_top(width=30, downs=(15,), pill=pill)), 'ascii')
    sep = apply_glyph_mode(strip_ansi(r.border_separator_dim(width=30, ups=(15,), pill=pill)), 'ascii')
    assert top[14] == '+'
    assert sep[14] == '+'


# --- label overlay (section 3) ------------------------------------------------

@pytest.mark.parametrize('method', ['border_top', 'border_separator', 'border_separator_dim'])
def test_label_width_preserved(r: borders.BorderRenderer, method: str) -> None:
    out = getattr(r, method)(width=60, labels=(('input', 20), ('cost', 40)))
    assert _visible_width(out) == 60


@pytest.mark.parametrize('method', ['border_top', 'border_separator', 'border_separator_dim'])
def test_label_differs_only_at_overlaid_columns(r: borders.BorderRenderer, method: str) -> None:
    # A labelled row equals its label-free counterpart everywhere except at the
    # label's own columns, guarding gradient coherence (each glyph keeps the
    # colour its fill char had — only the glyph itself changes).
    start = 20
    text = 'input'
    bare = getattr(r, method)(width=60)
    lab = getattr(r, method)(width=60, labels=((text, start),))
    bare_cols = _col_glyphs(bare)
    lab_cols = _col_glyphs(lab)
    assert len(bare_cols) == len(lab_cols)
    sup = superscript(text)
    label_idx = set(range(start - 1, start - 1 + len(sup)))
    for col, (barec, labc) in enumerate(zip(bare_cols, lab_cols)):
        if col in label_idx:
            # colour prefix unchanged; glyph swapped to the superscript form
            assert labc[0] == barec[0], col
            assert labc[1] == sup[col - (start - 1)], col
        else:
            assert labc == barec, col


def test_label_over_elbow_is_not_shifted_left_to_avoid_it(r: borders.BorderRenderer) -> None:
    # 'session' (7 glyphs) anchored at col 20, with an elbow at col 24. The
    # full run left of the elbow could hold it elbow-free, but that would move
    # it off its column: it is drawn whole at its anchor over the elbow instead.
    out = r.border_separator(width=60, downs=(24,), labels=(('session', 20),))
    stripped = strip_ansi(out)
    assert stripped[19:26] == superscript('session')  # starts at the anchor, covers col 24
    assert '┬' not in stripped
    assert _visible_width(out) == 60


@pytest.mark.parametrize('anchor,elbow', [(20, 24), (10, 13), (30, 34), (25, 27)])
def test_label_never_shifts_past_its_own_anchor_column(r: borders.BorderRenderer, anchor: int, elbow: int) -> None:
    # A label must still cover the column it names -- it can shift left to
    # make room to fit, but never so far that the anchor column itself falls
    # outside the written span.
    out = r.border_separator(width=60, downs=(elbow,), labels=(('session', anchor),))
    bare = r.border_separator(width=60, downs=(elbow,))
    stripped = strip_ansi(out)
    bare_stripped = strip_ansi(bare)
    diffs = [i for i in range(len(stripped)) if stripped[i] != bare_stripped[i]]
    assert diffs, 'expected the label to render something'
    assert (anchor - 1) in range(diffs[0], diffs[-1] + 1)


def test_label_drawn_whole_over_elbow_rather_than_abbreviated(r: borders.BorderRenderer) -> None:
    # 'loc read/write' fits no elbow-free position between two nearby elbows.
    # Its abbreviation would fit the run, but an elbow alone never justifies
    # abbreviating: the full label is drawn at its anchor over the elbow.
    out = r.border_separator(width=60, downs=(9, 20), labels=(('loc read/write', 12),))
    stripped = strip_ansi(out)
    assert stripped[8] == '┬'  # elbow left of the label stays
    assert stripped[11:25] == superscript('loc read/write')  # covers the elbow at col 20
    assert superscript('loc r/w') not in stripped
    assert ELLIPSIS not in stripped


def test_label_over_elbow_is_never_shrunk_to_a_word_boundary(r: borders.BorderRenderer) -> None:
    # A 3-column run cannot hold 'ab cd ef' (8 chars), but an elbow never
    # justifies an ellipsis shrink: the whole label is drawn at its anchor,
    # over the elbow at col 20 it covers. The elbow at col 17 is left of it.
    out = r.border_separator(width=60, downs=(16, 20, 23), labels=(('ab cd ef', 17),))
    stripped = strip_ansi(out)
    assert stripped[15] == '┬'
    assert stripped[16:24] == superscript('ab cd ef')
    assert ELLIPSIS not in stripped


def test_label_never_dropped_for_elbows_in_a_one_column_run(r: borders.BorderRenderer) -> None:
    # A 10-glyph label anchored in a 1-column run between elbows is drawn
    # whole over them; line width is unchanged.
    lab = r.border_separator(width=60, downs=(19, 21, 23), labels=(('xxxxxxxxxx', 20),))
    stripped = strip_ansi(lab)
    assert stripped[19:29] == superscript('xxxxxxxxxx')
    assert stripped[18] == '┬'  # elbow left of the label is untouched
    assert _visible_width(lab) == 60


def test_label_over_elbow_keeps_uncovered_elbows(r: borders.BorderRenderer) -> None:
    # Elbows the label does not cover stay exactly as they are.
    bare = strip_ansi(r.border_separator(width=60, downs=(19, 21, 23)))
    stripped = strip_ansi(r.border_separator(width=60, downs=(19, 21, 23), labels=(('xxxxxxxxxx', 20),)))
    assert bare[18] == stripped[18] == '┬'
    assert stripped[19:29] == superscript('xxxxxxxxxx')  # covers the col-21 and col-23 elbows
    assert stripped[29:] == bare[29:]


@pytest.mark.parametrize('method', ['border_top', 'border_separator', 'border_separator_dim'])
@pytest.mark.parametrize('edge', ['downs', 'ups'])
def test_label_anchored_on_elbow_is_drawn_at_anchor(r: borders.BorderRenderer, method: str, edge: str) -> None:
    # Nothing but the elbow blocks the label: it is drawn whole at its anchor,
    # over the elbow, and the line width is unchanged. (A top border has no ups.)
    kwargs = {'downs': (20,)} if method == 'border_top' else {edge: (20,)}
    out = getattr(r, method)(width=60, labels=(('input', 20),), **kwargs)
    stripped = strip_ansi(out)
    assert stripped[19:24] == superscript('input')
    assert _visible_width(out) == 60


def test_label_anchored_on_elbow_with_elbow_beside_it_is_drawn_at_anchor(r: borders.BorderRenderer) -> None:
    stripped = strip_ansi(r.border_separator(width=60, downs=(20, 21), labels=(('input', 20),)))
    assert stripped[19:24] == superscript('input')


def test_label_anchored_on_elbow_reproductions(r: borders.BorderRenderer) -> None:
    cpu = strip_ansi(r.border_separator(width=60, ups=(8,), labels=(('cpu', 8),)))
    assert cpu[7:10] == superscript('cpu')
    inp = strip_ansi(r.border_separator(width=40, downs=(20,), labels=(('input', 20),)))
    assert inp[19:24] == superscript('input')


@pytest.mark.parametrize('method', ['border_separator', 'border_separator_dim'])
def test_three_labels_with_elbows_at_anchors_keep_anchor_and_gap(r: borders.BorderRenderer, method: str) -> None:
    out = strip_ansi(getattr(r, method)(width=60, ups=(10, 16), labels=(('input', 6), ('cpu', 12), ('mem', 16))))
    assert out[15:18] == superscript('mem')  # anchored at 16 over the elbow
    assert out[11:14] == superscript('cpu')
    assert out[14] != superscript('x')[0] and out[14] in '─┄'  # one-cell gap from cpu
    assert not touching_labels(out, ['input', 'cpu', 'mem'])


@pytest.mark.parametrize('method', ['border_top', 'border_separator', 'border_separator_dim'])
def test_label_anchored_on_elbow_sweep_starts_at_anchor(r: borders.BorderRenderer, method: str) -> None:
    # Single label, nothing else nearby: for any width and any elbow anchor the
    # label starts at its anchor and the visible width is unchanged.
    for width in range(40, 121, 10):
        for anchor in range(4, width - 12, 3):
            kwargs = {'downs': (anchor,)} if method == 'border_top' else {'ups': (anchor,), 'downs': (anchor,)}
            out = getattr(r, method)(width=width, labels=(('input', anchor),), **kwargs)
            assert _visible_width(out) == width
            assert strip_ansi(out)[anchor - 1:anchor + 4] == superscript('input'), (method, width, anchor)


def test_label_dropped_on_session_id(r: borders.BorderRenderer) -> None:
    # Anchor inside the embedded session-id region of the top border → dropped,
    # session id rendered intact.
    sid = 'abc-123-session'
    bare = r.border_top(width=60, session_id=sid)
    lab = r.border_top(width=60, session_id=sid, labels=(('input', 5),))
    assert bare == lab
    assert sid in strip_ansi(lab)


def test_label_carries_per_column_gradient_colour(r: borders.BorderRenderer) -> None:
    # Each label glyph's ANSI prefix equals the fill char's prefix at that column.
    bare = _col_glyphs(r.border_top(width=80))
    lab = _col_glyphs(r.border_top(width=80, labels=(('tokens', 30),)))
    for col in range(29, 29 + len('tokens')):
        assert lab[col][0] == bare[col][0], col


def test_dim_label_inherits_dim_factor(r: borders.BorderRenderer) -> None:
    # On the dim separator the per-column dim factor is baked into the colour
    # prefix, so a label glyph at column N carries the same prefix the dotted
    # fill had there. Place the label away from the elbow so the dim ramp is in
    # effect.
    bare = _col_glyphs(r.border_separator_dim(width=80, ups=(10,)))
    lab = _col_glyphs(r.border_separator_dim(width=80, ups=(10,), labels=(('cache', 40),)))
    for col in range(39, 39 + len('cache')):
        assert lab[col][0] == bare[col][0], col


def test_pill_columns_protected_from_label_top(r: borders.BorderRenderer) -> None:
    # A label whose run would cross the pill must stop at the pill edge; pill
    # columns are never overwritten.
    pill = Pill(start=21, end=30, anchor=(120, 80, 80), shift=(80, 120, 80), pct=100)
    bare = r.border_top(width=40, pill=pill)
    lab = r.border_top(width=40, pill=pill, labels=(('skills + plugins', 18),))
    bare_s = strip_ansi(bare)
    lab_s = strip_ansi(lab)
    # pill columns 21..30 (idx 20..29) unchanged
    assert bare_s[20:30] == lab_s[20:30]
    assert bare_s[20] == PILL_TL
    assert _visible_width(lab) == 40


def test_pill_columns_protected_from_label_dim(r: borders.BorderRenderer) -> None:
    pill = Pill(start=21, end=30, anchor=(120, 80, 80), shift=(80, 120, 80), pct=100)
    bare = r.border_separator_dim(width=40, ups=(5,), pill=pill)
    lab = r.border_separator_dim(width=40, ups=(5,), pill=pill, labels=(('input', 18),))
    bare_s = strip_ansi(bare)
    lab_s = strip_ansi(lab)
    assert bare_s[20:30] == lab_s[20:30]
    assert bare_s[20] == PILL_BL
    assert _visible_width(lab) == 40


def _is_valid_rendered_label(written: str, text: str) -> bool:
    """True if `written` is a legitimate rendering of `text`: the full label,
    its registered abbreviation in full, or a whole-token prefix of either
    plus a trailing ELLIPSIS. False for anything else (in particular, any
    mid-word fragment)."""
    if written == superscript(text):
        return True
    sources = [text]
    abbrev = LABEL_ABBREVIATIONS.get(text)
    if abbrev:
        sources.append(abbrev)
        if written == superscript(abbrev):
            return True
    for src in sources:
        tokens = src.split(' ')
        for i in range(len(tokens), 0, -1):
            if written == superscript(' '.join(tokens[:i])) + ELLIPSIS:
                return True
    return False


@pytest.mark.parametrize('method', ['border_top', 'border_separator', 'border_separator_dim'])
@pytest.mark.parametrize('width', [40, 55, 60, 80, 100, 120, 160])
def test_label_sweep_always_whole_and_only_label_cells_change(r: borders.BorderRenderer, method: str, width: int) -> None:
    # Sweep widths (crossing the narrow/medium/wide thresholds), run lengths and
    # label texts. Each run is bounded by two close elbows, so a whole elbow-free
    # position often does not exist. At every combination the label is drawn
    # whole (never dropped, shrunk or cut), the line width is unchanged, and the
    # only cells that differ from the label-free border are the label's own.
    labels = ['input', 'output', 'cost', 'loc read/write', 'output sess/day']
    for text in labels:
        for run_len in range(1, 12):
            left_elbow = 5
            right_elbow = left_elbow + run_len + 1
            anchor = left_elbow + 1 + (run_len // 2)  # anchor somewhere inside the run
            if right_elbow >= width - 1:
                continue
            kwargs: dict = {'width': width, 'downs': (left_elbow, right_elbow, right_elbow + 2),
                             'labels': ((text, anchor),)}
            out = getattr(r, method)(**kwargs)
            bare = getattr(r, method)(**{k: v for k, v in kwargs.items() if k != 'labels'})
            stripped = strip_ansi(out)
            bare_stripped = strip_ansi(bare)
            assert _visible_width(out) == width
            diffs = [i for i in range(width) if stripped[i] != bare_stripped[i]]
            assert diffs, f'{text!r} dropped (run_len={run_len})'
            sup = superscript(text)
            first = diffs[0]
            assert stripped[first:first + len(sup)] == sup, f'{text!r} not whole (run_len={run_len})'
            assert diffs[-1] < first + len(sup)
            assert stripped[:first] == bare_stripped[:first]
            assert stripped[first + len(sup):] == bare_stripped[first + len(sup):]


def _label_span(stripped: str, text: str) -> int:
    'Index where the superscript `text` starts in `stripped`, or -1.'
    return stripped.find(superscript(text))


def test_label_slides_past_elbow_when_blocked_by_another_label(r: borders.BorderRenderer) -> None:
    # 'tok' leaves no gapped anchor for 'loc r/w' (anchor 83 touches it), so it
    # is displaced whole just right of the elbow at col 88 instead of shrinking
    # to 'loc...' or being dropped.
    out = r.border_separator_dim(width=120, ups=(88,), labels=(('tok', 80), ('loc r/w', 83)))
    stripped = strip_ansi(out)
    assert stripped[87] == '┴'
    assert _label_span(stripped, 'loc r/w') == 88
    assert ELLIPSIS not in stripped


def test_label_anchored_on_elbow_stays_over_it_beside_another_label(r: borders.BorderRenderer) -> None:
    # The elbow at 88 is the anchor of 'loc r/w'; 'tok' does not block it, so
    # it is drawn at col 88 over the elbow.
    out = r.border_separator_dim(width=120, ups=(88,), labels=(('tok', 80), ('loc r/w', 88)))
    stripped = strip_ansi(out)
    assert _label_span(stripped, 'loc r/w') == 87
    assert '┴' not in stripped
    assert _visible_width(out) == 120


@pytest.mark.parametrize('anchor', [85, 87])
def test_label_with_free_space_nearby_stays_at_anchor_over_elbow(r: borders.BorderRenderer, anchor: int) -> None:
    # Elbow-free room exists just right of the elbow, but an elbow alone never
    # displaces: 'loc r/w' starts at its own anchor and covers the elbow.
    out = r.border_separator_dim(width=120, ups=(88,), labels=(('tok', 80), ('loc r/w', anchor)))
    stripped = strip_ansi(out)
    assert _label_span(stripped, 'loc r/w') == anchor - 1
    assert '┴' not in stripped
    assert _visible_width(out) == 120


def test_over_elbow_label_does_not_take_an_elbow_free_labels_cells(r: borders.BorderRenderer) -> None:
    # 'abc' anchored left of an elbow would cover it, 'xy' sits just right of
    # the elbow at its own anchor. Elbow-free anchors are placed first, and the
    # over-elbow label keeps a gap from it.
    out = strip_ansi(r.border_separator(width=60, downs=(21,), labels=(('session', 18), ('xy', 25))))
    assert _label_span(out, 'xy') == 24
    assert superscript('session') in out
    spans = _label_runs(out, ['session', 'xy'])
    assert spans['xy'][0] - spans['session'][1] >= 2


def test_label_stays_left_of_elbow_when_it_fits_there(r: borders.BorderRenderer) -> None:
    out = r.border_separator(width=120, downs=(88,), labels=(('loc r/w', 70),))
    assert _label_span(strip_ansi(out), 'loc r/w') == 69


def test_label_not_moved_when_run_past_elbow_is_also_too_short(r: borders.BorderRenderer) -> None:
    # Neither run beside the anchor holds 'loc r/w', so it is drawn whole at its
    # anchor over the elbow at col 88 (never shrunk or dropped).
    out = strip_ansi(r.border_separator(width=120, downs=(88, 93), labels=(('tok', 80), ('loc r/w', 85))))
    assert out[79:82] == superscript('tok')
    assert out[84:91] == superscript('loc r/w')
    assert out[92] == '┬'
    assert ELLIPSIS not in out


def test_label_gap_user_case_tok_keeps_anchor_loc_slides_past_elbow(r: borders.BorderRenderer) -> None:
    # tok at cols 81-83, elbow at 88: 'loc r/w' (anchor 84) cannot fit in the
    # three columns left of the elbow, so it moves whole to col 89, not 'loc…'.
    out = strip_ansi(r.border_separator_dim(width=120, ups=(88,), labels=(('tok', 81), ('loc r/w', 84))))
    assert out[80:83] == superscript('tok')
    assert out[87] == '┴'
    assert _label_span(out, 'loc r/w') == 88
    assert ELLIPSIS not in out


def test_label_gap_fixture_loc_anchored_tok_not_pressed_against_it(r: borders.BorderRenderer) -> None:
    # Elbow at 81, loc r/w anchored at 85 and fits there. tok's anchor is on the
    # elbow; it is drawn at its anchor over the elbow with a one-cell gap to loc.
    out = strip_ansi(r.border_separator_dim(width=120, ups=(81,), labels=(('tok', 81), ('loc r/w', 85))))
    assert out[80:83] == superscript('tok')
    assert _label_span(out, 'loc r/w') == 84
    assert out[83] == '┄'
    assert ELLIPSIS not in out


def test_label_gap_user_case_rendered_segment(r: borders.BorderRenderer) -> None:
    out = strip_ansi(r.border_separator_dim(width=120, ups=(88,), labels=(('tok', 81), ('loc r/w', 84))))
    assert out[76:100] == '┄┄┄┄ᵗᵒᵏ┄┄┄┄┴ˡᵒᶜ ʳᐟʷ┄┄┄┄┄'


def test_adjacent_anchored_labels_keep_a_border_cell_between_them(r: borders.BorderRenderer) -> None:
    # Shell-commands list header: labels anchored side by side never touch.
    labels = (('agent', 11), ('model', 16), ('name', 25), ('tok', 29), ('loc read/write', 33))
    out = strip_ansi(r.border_separator(width=140, ups=(43,), labels=labels))
    assert out[10:15] == superscript('agent')
    assert out[24:28] == superscript('name')
    assert not touching_labels(out, [t for t, _ in labels])


def test_anchored_long_labels_that_would_touch_drop_rather_than_truncate(r: borders.BorderRenderer) -> None:
    # No gapped whole position for `loc r/w` exists before the elbow, so the
    # later label is dropped; nothing is truncated to make room.
    out = strip_ansi(r.border_separator(width=120, ups=(39,), labels=(('tok', 29), ('loc read/write', 32))))
    assert out[28:39] == superscript('tok') + '───────┴'
    assert ELLIPSIS not in out


def test_displaced_label_never_touches_neighbour_or_shrinks(r: borders.BorderRenderer) -> None:
    # tok at 29, loc r/w anchored at 33 inside tok's span, elbow at 39. The
    # only elbow-free position left of the elbow would touch tok, so loc r/w is
    # drawn whole over the elbow, keeping a border cell after tok.
    out = strip_ansi(r.border_separator(width=120, ups=(39,), labels=(('tok', 29), ('loc r/w', 33))))
    assert out[28:31] == superscript('tok')
    assert out[31] == '─'
    assert out[32:39] == superscript('loc r/w')
    assert ELLIPSIS not in out


def _label_runs(stripped: str, texts: list[str]) -> dict[str, tuple[int, int]]:
    'Inclusive (start, end) index of each rendered label, keyed by text.'
    spans = {}
    for text in texts:
        for form in (superscript(text), superscript(LABEL_ABBREVIATIONS.get(text, text))):
            i = stripped.find(form)
            if i >= 0:
                spans[text] = (i, i + len(form) - 1)
                break
    return spans


@pytest.mark.parametrize('method', ['border_separator', 'border_separator_dim'])
def test_labels_gap_only_for_displaced(r: borders.BorderRenderer, method: str) -> None:
    texts = ['tok', 'loc read/write']
    for elbow in range(60, 100, 3):
        for tok_anchor in range(70, 96, 3):
            for loc_anchor in range(tok_anchor + 1, 100, 4):
                anchors = {'tok': tok_anchor - 1, 'loc read/write': loc_anchor - 1}
                kwargs = {'width': 120, 'downs': (elbow,), 'labels': (('tok', tok_anchor), ('loc read/write', loc_anchor))}
                out = strip_ansi(getattr(r, method)(**kwargs))
                assert len(out) == 120
                spans = _label_runs(out, texts)
                ordered = sorted(spans.items(), key=lambda kv: kv[1])
                for (t1, (_, e1)), (t2, (s2, _)) in zip(ordered, ordered[1:]):
                    anchored = spans[t1][0] == anchors[t1] and s2 == anchors[t2]
                    # Touching is allowed only when no gapped full position existed;
                    # the sweep test below pins that labels then stay whole.
                    assert anchored or s2 - e1 >= 2 or ELLIPSIS not in out, f'{kwargs}: {out}'
                    assert s2 > e1, f'{kwargs}: {out}'


@pytest.mark.parametrize('method', ['border_separator', 'border_separator_dim'])
def test_label_that_fits_at_anchor_is_at_anchor(r: borders.BorderRenderer, method: str) -> None:
    for elbow in range(60, 100, 3):
        for tok_anchor in range(70, 96, 3):
            for loc_anchor in range(tok_anchor + 1, 100, 4):
                kwargs = {'width': 120, 'downs': (elbow,), 'labels': (('tok', tok_anchor), ('loc r/w', loc_anchor))}
                out = strip_ansi(getattr(r, method)(**kwargs))
                for text, anchor in kwargs['labels']:
                    room = next((i for i in range(anchor - 1, 120) if out[i] == '┬'), 120) - (anchor - 1)
                    fits = out[anchor - 1] != '┬' and elbow != anchor and room >= len(text) and anchor < elbow
                    others = [a for t, a in kwargs['labels'] if t != text]
                    covered = any(abs(o - anchor) < 8 for o in others)
                    if fits and not covered:
                        assert out[anchor - 1:anchor - 1 + len(text)] == superscript(text), kwargs


@pytest.mark.parametrize('method', ['border_separator', 'border_separator_dim'])
def test_label_shown_whole_when_any_whole_position_is_reachable(r: borders.BorderRenderer, method: str) -> None:
    # Whenever a whole `loc r/w` fits somewhere in the run left of the elbow or
    # the run right of it (gapped or touching), the ellipsis form never shows.
    for elbow in range(60, 100, 3):
        for tok_anchor in range(70, 96, 3):
            for loc_anchor in range(tok_anchor + 1, 100, 4):
                kwargs = {'width': 120, 'downs': (elbow,), 'labels': (('tok', tok_anchor), ('loc r/w', loc_anchor))}
                out = strip_ansi(getattr(r, method)(**kwargs))
                left = elbow - 1 - (tok_anchor - 1 + 3)
                right = 120 - elbow
                reachable = loc_anchor < elbow and left >= 7 and loc_anchor + 7 > elbow - 7
                if reachable or (loc_anchor >= elbow and right >= 7):
                    assert ELLIPSIS not in out, f'{kwargs}: {out}'


@pytest.mark.parametrize('method', ['border_top', 'border_separator', 'border_separator_dim'])
@pytest.mark.parametrize('anchor', range(24, 29))
def test_label_cut_by_elbow_with_no_free_position_is_whole_and_width_exact(r: borders.BorderRenderer, method: str, anchor: int) -> None:
    # Elbows on every other column leave no elbow-free window for 'mem'; it is
    # drawn whole at its anchor over the elbows it covers, and the line keeps
    # its width.
    downs = tuple(range(16, 38, 2))
    out = getattr(r, method)(width=60, downs=downs, labels=(('mem', anchor),))
    stripped = strip_ansi(out)
    bare = strip_ansi(getattr(r, method)(width=60, downs=downs))
    assert _visible_width(out) == 60
    assert stripped[anchor - 1:anchor + 2] == superscript('mem')
    assert stripped[:anchor - 1] == bare[:anchor - 1]
    assert stripped[anchor + 2:] == bare[anchor + 2:]  # elbows it does not cover stay


MAIN_ROW_LABELS = (('cpu', 40), ('mem', 46), ('time', 53))


@pytest.mark.parametrize('method', ['border_separator', 'border_separator_dim'])
@pytest.mark.parametrize('elbow', range(46, 49))
def test_mem_label_present_for_elbow_at_each_mem_column(r: borders.BorderRenderer, method: str, elbow: int) -> None:
    # The 3-column `mem` field at cols 46..48: an elbow at each of its columns
    # must not drop or shorten the label.
    out = getattr(r, method)(width=100, ups=(elbow,), labels=MAIN_ROW_LABELS)
    stripped = strip_ansi(out)
    assert _visible_width(out) == 100
    assert superscript('mem') in stripped
    assert ELLIPSIS not in stripped
    assert not touching_labels(stripped, ['cpu', 'mem', 'time'])


@pytest.mark.parametrize('method', ['border_separator', 'border_separator_dim'])
def test_labels_never_touch_with_elbows_between_them(r: borders.BorderRenderer, method: str) -> None:
    for elbow in range(38, 60):
        out = strip_ansi(getattr(r, method)(width=100, ups=(elbow,), labels=MAIN_ROW_LABELS))
        assert len(out) == 100
        assert not touching_labels(out, ['cpu', 'mem', 'time']), out

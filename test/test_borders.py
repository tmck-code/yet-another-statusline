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


def test_label_shifts_left_to_fit_before_elbow(r: borders.BorderRenderer) -> None:
    # 'session' (7 glyphs) anchored at col 20, with an elbow at col 24 as the
    # only thing bounding it on the right (nothing bounds it on the left
    # short of the border's own start) — the anchor-to-elbow gap (cols
    # 20..23, 4 columns) is too short for the full word, but the *whole*
    # contiguous fill run the anchor sits in (cols 2..23, 22 columns) easily
    # holds it. Rather than clipping or shrinking, the label shifts left just
    # far enough to end right before the elbow, landing in full.
    out = r.border_separator(width=60, downs=(24,), labels=(('session', 20),))
    stripped = strip_ansi(out)
    assert stripped[23] == '┬'  # elbow (col 24) intact
    sup = superscript('session')
    assert stripped[16:23] == sup  # shifted left 3 cols, written in full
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


def test_label_uses_caller_abbreviation_when_full_text_cannot_shift_to_fit(r: borders.BorderRenderer) -> None:
    # 'loc read/write' doesn't fit even the full run between two nearby
    # elbows, but its registered abbreviation ('loc r/w') does -- and that's
    # preferred over an ellipsis shrink of the full phrase.
    out = r.border_separator(width=60, downs=(9, 20), labels=(('loc read/write', 12),))
    stripped = strip_ansi(out)
    assert stripped[8] == '┬' and stripped[19] == '┬'  # both elbows intact
    run = stripped[9:19]  # the whole fill run between the two elbows
    assert superscript('loc r/w') in run
    assert ELLIPSIS not in run  # abbreviation fits outright, no shrink needed


def test_label_word_boundary_shrink_never_cuts_a_word(r: borders.BorderRenderer) -> None:
    # A run of exactly 3 columns can't hold 'ab cd ef' (8 chars) or even its
    # first two tokens ('ab cd', 5 chars), but it can hold the first whole
    # token plus a trailing ellipsis ('ab…', 3 chars) -- never a fragment of
    # a token itself (never 'a…' cutting "ab" in half).
    out = r.border_separator(width=60, downs=(16, 20, 23), labels=(('ab cd ef', 17),))
    stripped = strip_ansi(out)
    assert stripped[15] == '┬' and stripped[19] == '┬'
    assert stripped[16:19] == superscript('ab') + ELLIPSIS


def test_label_dropped_when_no_readable_form_fits(r: borders.BorderRenderer) -> None:
    # A single-token label ('xxxxxxxxxx', no spaces) in a 1-column run: not
    # even one token plus an ellipsis can fit, and there's no shorter word
    # boundary to fall back to -- the label is dropped entirely rather than
    # printing a lone unreadable glyph.
    bare = r.border_separator(width=60, downs=(19, 21, 23))
    lab = r.border_separator(width=60, downs=(19, 21, 23), labels=(('xxxxxxxxxx', 20),))
    assert bare == lab


def test_label_dropped_when_anchor_run_too_short_and_unsplittable(r: borders.BorderRenderer) -> None:
    # Same as above but confirms the elbows on both sides stay untouched and
    # the single fill column between them is unaffected too.
    bare = r.border_separator(width=60, downs=(19, 21))
    lab = r.border_separator(width=60, downs=(19, 21), labels=(('xxxxxxxxxx', 20),))
    stripped_bare = strip_ansi(bare)
    stripped_lab = strip_ansi(lab)
    assert stripped_bare[18] == stripped_lab[18] == '┬'
    assert stripped_bare[20] == stripped_lab[20] == '┬'
    assert stripped_bare[19] == stripped_lab[19]


def test_label_dropped_when_anchor_is_elbow(r: borders.BorderRenderer) -> None:
    # Anchor sits on a lone elbow column → the label starts just past it, the
    # elbow itself is never overwritten.
    stripped = strip_ansi(r.border_separator(width=60, downs=(20,), labels=(('input', 20),)))
    assert stripped[19] == '┬'
    assert stripped[20:25] == superscript('input')


def test_label_dropped_when_anchor_elbow_has_elbow_beside_it(r: borders.BorderRenderer) -> None:
    bare = r.border_separator(width=60, downs=(20, 21))
    lab = r.border_separator(width=60, downs=(20, 21), labels=(('input', 20),))
    assert bare == lab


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
def test_label_sweep_never_clips_mid_word_or_hits_elbow(r: borders.BorderRenderer, method: str, width: int) -> None:
    # Sweep a range of widths (crossing the narrow/medium/wide thresholds),
    # run lengths, and label texts (including the exact phrases from the bug
    # report, one of which has a registered abbreviation and one that
    # doesn't). Each run is bounded by two elbows close together so the fit
    # logic (shift / abbreviate / word-boundary shrink / drop) actually gets
    # exercised instead of always having room to shift into. At every
    # combination: the label is either untouched-from-bare (dropped) or a
    # legitimate rendering per `_is_valid_rendered_label`; either way neither
    # elbow is ever disturbed and the two elbows' own columns never move.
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
            # Both elbows survive untouched, always.
            assert stripped[left_elbow - 1] == '┬'
            assert stripped[right_elbow - 1] == '┬'
            assert stripped == bare_stripped[:left_elbow] + stripped[left_elbow:right_elbow - 1] + bare_stripped[right_elbow - 1:]
            window = stripped[left_elbow:right_elbow - 1]
            bare_window = bare_stripped[left_elbow:right_elbow - 1]
            if window == bare_window:
                continue  # dropped -- run untouched, already covered by the elbow asserts above
            # Find the contiguous written span within the window and validate it.
            diffs = [i for i in range(len(window)) if window[i] != bare_window[i]]
            assert diffs, 'window differs from bare but no differing index found'
            span = window[diffs[0]:diffs[-1] + 1]
            assert _is_valid_rendered_label(span, text), f'{span!r} is not a legitimate rendering of {text!r}'


def _label_span(stripped: str, text: str) -> int:
    'Index where the superscript `text` starts in `stripped`, or -1.'
    return stripped.find(superscript(text))


@pytest.mark.parametrize('anchor', [83, 85, 87, 88])
def test_label_slides_past_elbow_when_left_run_too_short(r: borders.BorderRenderer, anchor: int) -> None:
    # A preceding label ('tok') leaves only a few fill columns left of the
    # elbow at col 88. Wherever the 'loc r/w' anchor falls (before, inside, or
    # on that elbow's span), the label lands whole just right of the elbow
    # instead of shrinking to 'loc...' or being dropped.
    out = r.border_separator_dim(width=120, ups=(88,), labels=(('tok', 80), ('loc r/w', anchor)))
    stripped = strip_ansi(out)
    assert stripped[87] == '┴'
    assert _label_span(stripped, 'loc r/w') == 88
    assert ELLIPSIS not in stripped


def test_label_stays_left_of_elbow_when_it_fits_there(r: borders.BorderRenderer) -> None:
    out = r.border_separator(width=120, downs=(88,), labels=(('loc r/w', 70),))
    assert _label_span(strip_ansi(out), 'loc r/w') == 69


def test_label_not_moved_when_run_past_elbow_is_also_too_short(r: borders.BorderRenderer) -> None:
    out = strip_ansi(r.border_separator(width=120, downs=(88, 93), labels=(('tok', 80), ('loc r/w', 85))))
    assert out[87] == '┬' and out[92] == '┬'
    assert _label_span(out, 'loc r/w') == -1 or ELLIPSIS in out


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
    # elbow; right of it would touch loc, so tok lands whole just left of it.
    out = strip_ansi(r.border_separator_dim(width=120, ups=(81,), labels=(('tok', 81), ('loc r/w', 85))))
    assert out[80] == '┴'
    assert _label_span(out, 'loc r/w') == 84
    assert out[77:80] == superscript('tok')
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
    # only whole position left of the elbow would touch tok, so it is dropped.
    out = strip_ansi(r.border_separator(width=120, ups=(39,), labels=(('tok', 29), ('loc r/w', 33))))
    assert out[28:39] == superscript('tok') + '───────┴'
    assert ELLIPSIS not in out


def test_two_anchored_labels_that_would_touch_leave_a_gap_or_drop_one(r: borders.BorderRenderer) -> None:
    for extra in range(0, 6):
        out = strip_ansi(r.border_separator(width=80, ups=(70,), labels=(('tok', 10), ('log', 13 + extra))))
        assert not touching_labels(out, ['tok', 'log']), out
        assert out[69] == '┴' and len(out) == 80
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
def test_labels_gap_only_for_displaced_and_never_overwrite_elbows(r: borders.BorderRenderer, method: str) -> None:
    texts = ['tok', 'loc read/write']
    for elbow in range(60, 100, 3):
        for tok_anchor in range(70, 96, 3):
            for loc_anchor in range(tok_anchor + 1, 100, 4):
                anchors = {'tok': tok_anchor - 1, 'loc read/write': loc_anchor - 1}
                kwargs = {'width': 120, 'downs': (elbow,), 'labels': (('tok', tok_anchor), ('loc read/write', loc_anchor))}
                out = strip_ansi(getattr(r, method)(**kwargs))
                assert len(out) == 120
                assert out[elbow - 1] == '┬'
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

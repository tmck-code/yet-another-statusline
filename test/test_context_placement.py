'Markers win over text on the context bar: placement, and a sweep of drawn bars.'

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from yas.constants import GLYPH_CTX_EIGHTHS, GLYPH_CTX_MARKER
from yas.context_state import BarTextPlacement, default_context_positions, place_bar_text
from yas.render.text import fmt_tok
from yas.renderer import Renderer
from yas.session import ContextWindow

R      = Renderer()
SOFT   = 150_000
LABELS = ('Smart', 'Coasting', 'Foggy', 'Cooked', 'Dumb')
AMOUNT = ('110.0K (55%)', '110.0K')
ANSI   = re.compile(r'\x1b\[[^m]*m')


def _draw(
    used: int, bar_w: int, scale: int, state: bool, thresholds: tuple[int, ...] | None = None,
) -> str:
    ctx = ContextWindow(total_input_tokens=used, context_window_size=scale)
    return ANSI.sub('', R.context_line(
        ctx, bar_w, scale, SOFT, show_icons=False,
        state_labels=LABELS if state else None, state_thresholds=thresholds,
    ))


@pytest.mark.parametrize('marks, expected', [
    ((5, 10), BarTextPlacement('110.0K (55%)', 27, None)),
    ((30,),   BarTextPlacement('110.0K', 33, None)),
    ((34,),   BarTextPlacement('110.0K', 28, None)),
    # The right-most gap that fits, not the one beside the right end.
    ((10, 20, 28, 34), BarTextPlacement('110.0K', 22, None)),
])
def test_amount_drops_the_percent_then_moves_left(marks: tuple[int, ...], expected: BarTextPlacement) -> None:
    assert place_bar_text(40, marks, AMOUNT) == expected


def test_amount_covers_markers_only_when_no_gap_fits_it() -> None:
    assert place_bar_text(15, (4, 9), AMOUNT) == BarTextPlacement('110.0K', 8, None)


@pytest.mark.parametrize('marks, preferred, word_at', [
    ((),     10, 10),    # free: kept
    ((10,),  10, 11),    # on a marker: the nearest run, to the right
    ((12,),   9, 7),     # no room before the next marker: moved left
    ((3, 9, 15, 21), 9, 10),
])
def test_word_takes_the_free_run_nearest_its_marker(
    marks: tuple[int, ...], preferred: int, word_at: int,
) -> None:
    assert place_bar_text(40, marks, ('1K',), 5, preferred).word_at == word_at


def test_word_is_dropped_when_no_run_fits() -> None:
    assert place_bar_text(20, (4, 9), ('110.0K',), 5).word_at is None


def test_word_leaves_a_blank_on_both_sides_of_a_moved_amount() -> None:
    placed = place_bar_text(30, (26,), ('110.0K',), 3, 25)
    assert placed == BarTextPlacement('110.0K', 20, 16)


def _amount_fits_a_gap(amount_w: int, bar_w: int, marks: set[int]) -> bool:
    # The right-aligned place, or any gap leaving one cell at each bar end.
    starts = [max(0, bar_w - amount_w - 1), *range(1, bar_w - amount_w)]
    return any(not marks & set(range(s, s + amount_w)) for s in starts)


def _cases(scale: int) -> Iterator[tuple[int, int, tuple[int, ...] | None]]:
    override = (scale // 10, scale * 45 // 100, scale * 80 // 100, scale * 9 // 10)
    for bar_w in range(15, 61):
        for used in range(0, scale + 1, scale // 20):
            for thresholds in (None, override):
                yield bar_w, used, thresholds


@pytest.mark.parametrize('state', [False, True])
@pytest.mark.parametrize('scale', [200_000, 1_000_000])
def test_every_bar_keeps_its_markers_amount_and_word_apart(scale: int, state: bool) -> None:
    for bar_w, used, thresholds in _cases(scale):
        case      = (bar_w, used, thresholds)
        plain     = _draw(used, bar_w, scale, state, thresholds)
        positions = thresholds or default_context_positions(SOFT, scale)
        marks     = {p * bar_w // scale for p in positions if p * bar_w // scale < bar_w}
        amount    = fmt_tok(used)
        assert len(plain) == bar_w, case
        found  = [m.start() for m in re.finditer(rf'(?<![\d.(]){re.escape(amount)}(?![\d.%])', plain)]
        assert len(found) == 1, case
        at     = found[0]
        hidden = {m for m in marks if plain[m] != GLYPH_CTX_MARKER}
        if hidden:
            assert not _amount_fits_a_gap(len(amount), bar_w, marks), case
            assert hidden <= set(range(at, at + len(amount))), case
        words = [w for w in LABELS if w in plain]
        assert len(words) <= state, case
        # Nothing but blanks, markers, the amount, its percent and the word.
        rest = plain[:at] + plain[at + len(amount):]
        rest = re.sub(r' ?\(\d+%\)', '', rest)
        for word in words:
            start = plain.index(word)
            assert not marks & set(range(start, start + len(word))), case
            assert start + len(word) < at or start > at + len(amount), case
            rest = rest.replace(word, '', 1)
        assert set(rest) <= {' ', GLYPH_CTX_MARKER, *GLYPH_CTX_EIGHTHS}, case


@pytest.mark.parametrize('bar_w', [34, 49])  # box widths 40 and 55
def test_150k_marker_is_visible_at_110k_on_a_narrow_box(bar_w: int) -> None:
    plain = _draw(110_000, bar_w, 200_000, False)
    assert plain[150_000 * bar_w // 200_000] == GLYPH_CTX_MARKER
    assert '110.0K' in plain


def test_100k_marker_is_visible_beside_the_word_at_box_79() -> None:
    plain = _draw(110_000, 60, 200_000, True)  # the bar of an 80..-column box
    assert plain[30] == GLYPH_CTX_MARKER
    assert plain[31:36] == 'Foggy'

"""Column-width truncation of emoji and CJK text."""

from __future__ import annotations

import pytest
from test_layout_seam import _make_sub, _r, _silence_dynamic, _tick, _view

import yas.layout as layout

from yas.config import Config
from yas.constants import ACTIVITY_TEXT_CAP, ELLIPSIS, MEDIUM_WIDTH
from yas.info.subagents import RunningSubagents
from yas.render.text import _is_wide, _middle_ellipsis, _visible_width, apply_glyphs, clip_visible, cut_width, to_singlewidth
from yas.renderer import _cap_text, fit_activity

ROCKET = '\U0001F680'
HAN = '\u6f22'
WIDE = [pytest.param(ROCKET, id='emoji'), pytest.param(HAN, id='cjk')]


@pytest.mark.parametrize('ch', [ROCKET, HAN, '\uff21', '\u2705'])
def test_visible_width_counts_wide_chars_as_two(ch: str) -> None:
    assert _visible_width(f'\x1b[31mab{ch * 3}\x1b[0m') == 8


@pytest.mark.parametrize('ch', ['\uefc8', '\U000f08b9', '\u2502', '\u2026', '\U0001F845'])
def test_pua_and_ambiguous_chars_stay_narrow(ch: str) -> None:
    assert not _is_wide(ch)


# Fixed widths that must not depend on the interpreter's Unicode version.
@pytest.mark.parametrize(('ch', 'width'), [
    ('a', 1),
    ('\uefc8', 1),       # Nerd Font PUA
    ('\U000f08b9', 1),   # Nerd Font PUA, plane 15
    ('\U0001F300', 2),   # first emoji of the block
    ('\U0001FAFF', 2),   # last codepoint of the block
    ('\u4e2d', 2),       # CJK ideograph
    ('\u3042', 2),       # Hiragana
    ('\ud55c', 2),       # Hangul
    ('\uff21', 2),       # fullwidth Latin
    ('\u2ffc', 2),       # wide, assigned in Unicode 15.1
    ('\U0001F2FF', 1),   # unassigned: unicodedata says 'F' before Python 3.12
    ('\U0001F800', 1),   # Supplemental Arrows-C
    ('\U0001F80C', 1),   # unassigned within Arrows-C
    ('\u061d', 1),       # assigned in Unicode 14, after Python 3.10's tables
    ('\u20c0', 1),       # likewise
])
def test_width_is_independent_of_unicode_version(ch: str, width: int) -> None:
    assert _visible_width(ch) == width


@pytest.mark.parametrize('ch', WIDE)
@pytest.mark.parametrize('width', [9, 10])
def test_fit_activity_never_exceeds_width(ch: str, width: int) -> None:
    result = fit_activity(ch * 20, '', width)

    assert result == ch * 4 + ELLIPSIS
    assert _visible_width(result) <= width


@pytest.mark.parametrize('ch', WIDE)
@pytest.mark.parametrize('width', [19, 20])
def test_fit_activity_keeps_suffix(ch: str, width: int) -> None:
    result = fit_activity(f'x Bash[{ch * 30}] +2', ' +2', width)

    assert result.endswith(f'{ELLIPSIS}] +2')
    assert width - 1 <= _visible_width(result) <= width


def test_fit_activity_ascii_unchanged() -> None:
    assert fit_activity('x Bash[abcdefghij] +2', ' +2', 15) == f'x Bash[abc{ELLIPSIS}] +2'


@pytest.mark.parametrize('ch', WIDE)
def test_cap_text_cuts_by_columns(ch: str) -> None:
    assert _cap_text(ch * ACTIVITY_TEXT_CAP) == ch * (ACTIVITY_TEXT_CAP // 2) + ELLIPSIS


def test_cut_width_does_not_split_a_wide_char() -> None:
    assert cut_width(f'a{HAN}{HAN}', 4) == f'a{HAN}'


@pytest.mark.parametrize('width', [8, 9])
def test_clip_visible_keeps_exact_width(width: int) -> None:
    assert _visible_width(clip_visible(f'\x1b[31m{HAN * 10}\x1b[0m', width)) == width


@pytest.mark.parametrize('text', [HAN * 20, f'\x1b[31m{HAN * 20}\x1b[0m'], ids=['plain', 'ansi'])
def test_middle_ellipsis_fits_wide_text(text: str) -> None:
    assert _visible_width(_middle_ellipsis(text, 11)) <= 11


def test_to_singlewidth_replaces_emoji_and_keeps_cjk() -> None:
    text = f'\x1b[31m{HAN}\uff21{ROCKET}\U0001F845ab\x1b[0m'

    assert to_singlewidth(text) == f'\x1b[31m{HAN}\uff21\u00b7 \U0001F845ab\x1b[0m'


@pytest.mark.parametrize('ch', WIDE)
@pytest.mark.parametrize('columns', [100, 120])
@pytest.mark.parametrize('single_width', [False, True], ids=['normal', 'single-width'])
def test_agent_row_with_wide_pattern_matches_box_width(
    ch: str, columns: int, single_width: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _silence_dynamic(monkeypatch)
    sub = _make_sub()
    sub.last_activity = ('tool_use', 'Grep', {'pattern': ch * 40})
    monkeypatch.setattr(
        RunningSubagents, 'from_session',
        classmethod(lambda cls, sid, pdir, now=None, **kwargs: RunningSubagents(subagents=[sub])),
    )
    build = layout.build_medium if columns < MEDIUM_WIDTH else layout.build_wide
    args  = (_view(), columns) if columns < MEDIUM_WIDTH else (_view(), _tick(), columns)

    out   = '\n'.join(layout.render_layout(build(*args, _r), _r))
    lines = apply_glyphs(out, 'nerdfont', single_width).split('\n')

    shown = '\u00b7 ' if single_width and ch == ROCKET else ch
    assert any(shown * 2 in line for line in lines)
    assert {_visible_width(line) for line in lines} == {_visible_width(lines[0])}


@pytest.mark.parametrize('col_w', [9, 10])
@pytest.mark.parametrize('line', [
    pytest.param(HAN * 20, id='plain'),
    pytest.param(f'\x1b[31m{HAN * 10}\x1b[0m\x1b[32m{ROCKET * 10}\x1b[0m', id='ansi'),
    pytest.param(f'\x1b[31ma\x1b[0m{HAN * 20}', id='ansi-mixed'),
])
def test_fit_column_is_exactly_the_column_width(line: str, col_w: int) -> None:
    out = layout._fit_column(line, col_w)
    assert _visible_width(out) == col_w
    assert out.count('\x1b') == out.count('\x1b[')


def test_config_warning_with_wide_names_fits_the_box() -> None:
    rows = [layout.RowSpec('bottom_border')]
    layout.append_error_row(rows, Config(errors=[HAN * 40]), 40, _r)
    assert _visible_width(rows[1].content) <= 36
    assert ELLIPSIS in rows[1].content

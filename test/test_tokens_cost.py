from typing import Any

import pytest

import yas.renderer as renderer
from yas.constants import GLYPH_LINES_CHANGED, GLYPH_LINES_READ, ICON_COST
from yas.render.text import _visible_width, clip_visible
from helper import strip_ansi

Renderer = renderer.Renderer

# Column placement, drop order and justify are covered in test_context_row.py.


def _tokens(**over: Any) -> str:
    kw: dict[str, Any] = dict(sess_in=1, sess_cache=0, sess_out=2, day_in=3, day_cache=0, day_out=4)
    kw.update(over)
    return ' '.join(Renderer().tokens_cell(**kw))


_BIG = dict(
    sess_in=128_400, sess_cache=1_245_000, sess_out=47_300,
    day_in=1_904_000, day_cache=18_300_000, day_out=612_500,
)


def test_tokens_cell_merged_session_day_content() -> None:
    s = strip_ansi(_tokens(**_BIG))
    assert '↓ 128.4K/1.9M (1.2M/18.3M) ↑ 47.3K/612.5K' in s
    assert '$' not in s  # cost lives in the top row


def test_tokens_cell_session_only_content() -> None:
    s = strip_ansi(_tokens(show_day_stats=False, **_BIG))
    assert '128.4K' in s and '(' in s and '47.3K' in s
    assert '$' not in s
    assert '1.9M' not in s
    assert '18.3M' not in s
    assert '612.5K' not in s


def test_tokens_cell_show_icons_false_keeps_numbers() -> None:
    s = strip_ansi(_tokens(show_icons=False))
    assert '1/3' in s and '2/4' in s
    assert '↓' not in s and '↑' not in s


@pytest.mark.parametrize('sess_in', [1, 25_900, 123_000])
def test_tokens_cell_leading_number_right_justified(sess_in: int) -> None:
    # With no icon to reserve the margin, the leading number is rjust'd to IN_W
    # so the columns after it do not move as it grows.
    s = strip_ansi(_tokens(show_icons=False, sess_in=sess_in))
    assert s[:Renderer.IN_W].strip() and s[Renderer.IN_W] == '/'


@pytest.mark.parametrize('show_icons', [True, False])
def test_lines_cell_glyphs_follow_show_icons(show_icons: bool) -> None:
    text = Renderer().lines_cell(1234, 567, show_icons)
    for glyph in (GLYPH_LINES_READ, GLYPH_LINES_CHANGED):
        assert (glyph in text) is show_icons
    assert ('/' in strip_ansi(text)) is not show_icons


def test_clip_visible_zero_budget_returns_empty() -> None:
    assert clip_visible('hello', 0) == ''
    assert clip_visible('hello', -3) == ''


# Top-row cost cell

@pytest.mark.parametrize('show_day_stats,expected', [(True, '$3.27 / $41.88'), (False, '$3.27')])
def test_cost_section_day_figure_follows_show_day_stats(show_day_stats: bool, expected: str) -> None:
    text, width = renderer.Renderer().cost_section(3.27, 41.88, show_day_stats, show_icons=False)
    assert strip_ansi(text) == expected
    assert width == len(expected)


@pytest.mark.parametrize('show_icons', [True, False])
def test_cost_section_icon_follows_show_icons(show_icons: bool) -> None:
    text, width = renderer.Renderer().cost_section(1.0, 2.0, show_icons=show_icons)
    assert (ICON_COST in text) is show_icons
    assert width == _visible_width(text)

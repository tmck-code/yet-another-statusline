'Wide row 2: the tokens, loc, context bar and skills+plugins cells.'
import json
import re
from pathlib import Path

import pytest

import yas.layout as layout
import yas.renderer as renderer
import yas.session as session_mod
import yas.themes as themes
from helper import strip_ansi
from yas.config import Config
from yas.constants import (
    BAND_NEIGHBOUR_DISTANCE,
    BAND_TRACK_CONTRAST,
    CONTEXT_BAR_MIN_W,
    GLYPH_CTX_EIGHTHS,
    GLYPH_CTX_MARKER,
    SKILLS_CELL_MIN_W,
)
from yas.info import SessionView
from yas.info.skills import LoadedSkills
from yas.info.transcript import TranscriptUsage
from yas.render.gradient import contrast_ratio, oklab_distance, text_rgb_on
from yas.render.text import _visible_width, superscript
from yas.tokens import TickRecord, TokenLog

SESSION  = Path(__file__).parent.parent / 'ops' / 'session-info-example.json'
R        = renderer.Renderer()
PLAIN_BORDER = set('─┄┬┴┼')
SKILLS   = ['python-style', 'pytest-style', 'tmck-code-statusline']


# Both tested orders: the configured one first.
ORDERS = tuple(dict.fromkeys((
    layout.WIDE_ROW2_ORDER,
    ('context', 'tokens', 'loc', 'skills'),
    ('tokens', 'loc', 'context', 'skills'),
)))
# Cells in the order they are kept: skills is dropped first, then loc, then tokens.
KEPT = ('context', 'tokens', 'loc', 'skills')


@pytest.fixture(autouse=True, params=ORDERS, ids='-'.join)
def order(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> tuple[str, ...]:
    monkeypatch.setattr(layout, 'WIDE_ROW2_ORDER', request.param)
    return request.param


def _info(context_tokens: int | None = None) -> dict[str, object]:
    info = json.loads(SESSION.read_text())
    # No session id: it is overlaid on the top border and would hide junctions.
    info['session_id'] = ''
    info['cwd']        = '/srv/projects/yet-another-statusline'
    if context_tokens is not None:
        info['context_window']['current_usage'] = {'input_tokens': context_tokens}
    return info


def _spec(cfg: Config, width: int, info: dict[str, object] | None = None, skills: list[str] = SKILLS) -> layout.LayoutSpec:
    view = SessionView(session_mod.SessionInfo.from_dict(info or _info()), cfg, now=1_000_000.0)
    view.__dict__['skills']           = LoadedSkills(skills)
    view.__dict__['transcript_usage'] = TranscriptUsage(
        input_tokens=155_800, cache_read_input_tokens=1_600_000, output_tokens=18_000,
    )
    log  = TokenLog(day_in=8_400_000, day_cache_read=216_600_000, day_out=1_500_000)
    tick = TickRecord(token_log=log, day_cost=41.88, tok_rate=0)
    return layout.build_wide(view, tick, width, R)


def _lines(spec: layout.LayoutSpec) -> list[str]:
    return [strip_ansi(ln) for ln in layout.render_layout(spec, R)]


def _cells(spec: layout.LayoutSpec) -> list[str]:
    'Row 2 split on its dividers.'
    return _lines(spec)[3][1:-1].split('│')


def _named(cells: list[str]) -> dict[str, str]:
    'Row 2 cells keyed by name, in display order.'
    names = [name for name in layout.WIDE_ROW2_ORDER if name in KEPT[:len(cells)]]
    return dict(zip(names, cells, strict=True))


def _bar_widths(monkeypatch: pytest.MonkeyPatch, cfg: Config, widths: range) -> dict[int, int]:
    'The bar width row 2 asked for, per box width.'
    seen: list[int] = []
    real = R.context_line

    def spy(ctx: session_mod.ContextWindow, bar_w: int, *args: object, **kwargs: object) -> str:
        seen.append(bar_w)
        return real(ctx, bar_w, *args, **kwargs)

    monkeypatch.setattr(R, 'context_line', spy)
    out = {}
    for width in widths:
        _spec(cfg, width)
        out[width] = seen[-1]
    return out


def _assert_square(spec: layout.LayoutSpec, width: int) -> None:
    lines = _lines(spec)
    assert {_visible_width(ln) for ln in lines} == {width}, width
    pill = spec.rows[0].pill
    hidden = range(pill.start - 1, width) if pill else range(0)
    # On the top border and the separator below row 2 a label may be written
    # over an elbow (borders.py `_overlay_labels`), so a junction position there
    # may hold a label glyph. The separator above row 2 (line 2) never does.
    def joins(at: int, c: int, chars: str, bar: bool) -> bool:
        line = lines[at]
        if not bar:
            return line[c] not in chars
        return line[c] in chars or (at != 2 and line[c] not in PLAIN_BORDER)

    # Row 1 (line 1), its separator (2), row 2 (3) and the separator below (4).
    for c in range(1, width - 1):
        rows = [(1, 0, 2), (3, 2, 4)]
        if c in hidden:
            # Under the pill its half blocks replace the borders above row 2.
            assert joins(4, c, '┴┼', lines[3][c] == '│'), (width, c)
            continue
        for row, above, below in rows:
            bar = lines[row][c] == '│'
            assert joins(above, c, '┬┼', bar), (width, row, c)
            assert joins(below, c, '┴┼', bar), (width, row, c)


@pytest.mark.parametrize('pill', [True, False])
@pytest.mark.parametrize('show_cost', [True, False])
@pytest.mark.parametrize('show_day_stats', [True, False])
@pytest.mark.parametrize('justify', [True, False])
@pytest.mark.parametrize('labels', [True, False])
def test_every_width_is_square_with_matched_junctions(
    labels: bool, justify: bool, show_day_stats: bool, show_cost: bool, pill: bool,
) -> None:
    cfg  = Config(labels=labels, justify=justify, show_day_stats=show_day_stats, show_cost=show_cost)
    info = _info()
    info['thinking'] = {'enabled': pill}
    info['effort']   = {'level': 'high' if pill else ''}
    for width in range(80, 201):
        _assert_square(_spec(cfg, width, info), width)


@pytest.mark.parametrize('show_icons', [True, False])
def test_cells_are_ordered_and_drop_skills_then_loc_then_tokens(show_icons: bool) -> None:
    cfg    = Config(show_icons=show_icons, context_state=True)
    counts = [len(_cells(_spec(cfg, width))) for width in range(55, 221)]
    assert counts == sorted(counts)
    assert set(counts) >= {2, 3, 4}
    for width in range(55, 221):
        cells = _named(_cells(_spec(cfg, width)))
        assert '16.5K' in cells['context'], width
        assert 'tokens' not in cells or not show_icons or '↓' in cells['tokens']
        assert 'skills' not in cells or 'python' in cells['skills'] or '…' in cells['skills']


def test_bar_runs_from_the_minimum_to_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    widths = _bar_widths(monkeypatch, Config(), range(80, 261))
    assert min(widths.values()) >= CONTEXT_BAR_MIN_W
    assert max(widths.values()) == 60 == widths[260]


@pytest.mark.parametrize('cap, expected', [(30, 30), (90, 90), (3, CONTEXT_BAR_MIN_W)])
def test_bar_cap_option(monkeypatch: pytest.MonkeyPatch, cap: int, expected: int) -> None:
    cfg = Config(context_bar_max_width=cap)
    assert _bar_widths(monkeypatch, cfg, range(260, 261))[260] == expected
    _assert_square(_spec(cfg, 260), 260)


LONG_SKILLS = [f'plugin:audiovis-long-skill-{n}' for n in range(8)]


@pytest.mark.parametrize('show_day_stats', [True, False])
@pytest.mark.parametrize('width', [120, 160, 200])
def test_bar_reaches_the_cap_before_skills_gets_more_than_its_minimum(
    monkeypatch: pytest.MonkeyPatch, width: int, show_day_stats: bool,
) -> None:
    cfg    = Config(show_day_stats=show_day_stats)
    seen: list[int] = []
    real   = R.context_line

    def spy(ctx: session_mod.ContextWindow, bar_w: int, *args: object, **kwargs: object) -> str:
        seen.append(bar_w)
        return real(ctx, bar_w, *args, **kwargs)

    monkeypatch.setattr(R, 'context_line', spy)
    spec   = _spec(cfg, width, skills=LONG_SKILLS)
    skills = _cells(spec)[3][1:-1]   # less the lead space and right margin
    assert '…' in skills
    if seen[-1] < 60:
        assert _visible_width(skills) == SKILLS_CELL_MIN_W
    if width >= 160:
        assert seen[-1] == 60
    _assert_square(spec, width)


@pytest.mark.parametrize('bar_w', [15, 23, 60])
def test_amount_moves_left_of_markers_near_the_right_end(bar_w: int) -> None:
    # Thresholds this high put every marker where the amount text would be.
    bar   = R.context_line(_ctx(0), bar_w, 100_000, 100_000, state_thresholds=(96_000, 97_000, 98_000, 99_000), show_icons=False)
    plain = strip_ansi(bar)
    marks = sorted({p * bar_w // 100_000 for p in (96_000, 97_000, 98_000, 99_000)})
    assert [i for i, ch in enumerate(plain) if ch == GLYPH_CTX_MARKER] == marks
    assert plain.index('0') < marks[0]


def test_right_side_amount_leaves_the_left_markers_visible() -> None:
    plain = ''.join(ch for ch, _ in _paint(0, 60, 200_000))
    assert [i for i, ch in enumerate(plain) if ch == GLYPH_CTX_MARKER] == [22, 30, 45]
    assert plain.endswith(' 0 (0%) ')


def test_skills_cell_is_clipped_to_its_minimum_before_dropping() -> None:
    widths = [
        _visible_width(cells[3][1:-1])   # less the lead space and right margin
        for cells in (_cells(_spec(Config(), width)) for width in range(80, 201))
        if len(cells) == 4
    ]
    assert min(widths) == SKILLS_CELL_MIN_W


@pytest.mark.parametrize('show_day_stats', [True, False])
@pytest.mark.parametrize('skills', [SKILLS, ['go']])
def test_skills_is_dropped_under_eighteen_columns_and_shown_at_eighteen(
    show_day_stats: bool, skills: list[str],
) -> None:
    assert SKILLS_CELL_MIN_W == 18
    cfg   = Config(labels=True, show_day_stats=show_day_stats)
    width = next(w for w in range(80, 201) if len(_cells(_spec(cfg, w, skills=skills))) == 4)
    # Lead space and right margin around the cell's columns.
    assert len(_cells(_spec(cfg, width, skills=skills))[3]) - 2 == SKILLS_CELL_MIN_W
    assert len(_cells(_spec(cfg, width - 1, skills=skills))) == 3
    assert superscript('skills + plugins') in _lines(_spec(cfg, width, skills=skills))[2]


def test_skills_cell_stays_blank_without_skills_or_plugins() -> None:
    info = _info()
    info['workspace']['added_dirs'] = []
    info['workspace']['plugins']    = ''
    for width in range(80, 201):
        _assert_square(_spec(Config(labels=True), width, info, skills=[]), width)
    cells = _cells(_spec(Config(), 200, info, skills=[]))
    assert len(cells) == 4 and not cells[3].strip()


_SGR = re.compile(r'\x1b\[48;2;(\d+;\d+;\d+)m\x1b\[38;2;\d+;\d+;\d+m([^\x1b]*)')


def _ctx(used: int, window: int = 200_000) -> session_mod.ContextWindow:
    info = _info(context_tokens=used)
    info['context_window']['context_window_size'] = window
    info['context_window']['total_input_tokens']  = used
    return session_mod.SessionInfo.from_dict(info).context_window


def _paint(used: int, bar_w: int, scale: int) -> list[tuple[str, str]]:
    'Each cell of a bar as (char, background), with a 150K soft limit.'
    bar = R.context_line(_ctx(used), bar_w, scale, 150_000, show_icons=False)
    return [(ch, m.group(1)) for m in _SGR.finditer(bar) for ch in m.group(2)]


def _eighths(used: int, bar_w: int, scale: int = 200_000) -> list[int]:
    'Filled eighths per cell: a partial block is drawn in the band colour on the track.'
    bar   = R.context_line(_ctx(used), bar_w, scale, 150_000, show_icons=False)
    bands, track = R.context_bar_colors(5)
    out: list[int] = []
    for m in re.finditer(r'\x1b\[48;2;(\d+;\d+;\d+)m\x1b\[38;2;(\d+;\d+;\d+)m([^\x1b]*)', bar):
        bg, fg = (tuple(map(int, m.group(k).split(';'))) for k in (1, 2))
        for ch in m.group(3):
            if bg != track:
                out.append(8)
            else:
                out.append(GLYPH_CTX_EIGHTHS.index(ch) + 1 if fg in bands and ch in GLYPH_CTX_EIGHTHS else 0)
    return out


def _filled(cells: list[tuple[str, str]]) -> int:
    track = ';'.join(map(str, R.context_bar_colors(5)[1]))
    return sum(bg != track for _, bg in cells)


@pytest.mark.parametrize('used, filled', [
    (0, 0), (1, 0), (100_000, 20), (199_999, 39), (200_000, 40), (500_000, 40),
])
def test_fill_is_the_share_of_the_scale(used: int, filled: int) -> None:
    cells = _paint(used, 40, 200_000)
    assert len(cells) == 40
    assert _filled(cells) == filled


@pytest.mark.parametrize('used, expected', [
    (0, [0] * 40),
    (1, [1] + [0] * 39),                  # any usage shows one eighth
    (625, [1] + [0] * 39),
    (106_875, [8] * 21 + [3] + [0] * 18),  # mid-cell edge
    (200_000, [8] * 40),
])
def test_fill_in_eighths(used: int, expected: list[int]) -> None:
    # Cell 21 and cell 0 hold neither a marker nor text in a 40-cell bar.
    assert _eighths(used, 40) == expected


def test_edge_in_a_text_cell_moves_by_whole_cells() -> None:
    cell = 36
    for eighth in range(8):
        got = _eighths(cell * 5_000 + eighth * 625, 40)
        assert got[cell] == (8 if eighth >= 4 else 0), eighth
        assert set(got[:cell]) == {8} and set(got[cell + 1:]) == {0}


@pytest.mark.parametrize('eighth', range(8))
def test_edge_in_a_marker_cell_keeps_the_marker(eighth: int) -> None:
    mark = 75_000 * 40 // 200_000
    used = mark * 5_000 + eighth * 625
    assert _paint(used, 40, 200_000)[mark][0] == GLYPH_CTX_MARKER
    assert _eighths(used, 40)[mark] == (8 if eighth >= 4 else 0)


@pytest.mark.parametrize('name', sorted(themes.THEMES))
def test_marker_colour_differs_from_every_edge_colour(name: str) -> None:
    bands, track = renderer.Renderer(theme=themes.THEMES[name]).context_bar_colors(5)
    marker = text_rgb_on(track)
    assert all(oklab_distance(marker, band) >= BAND_NEIGHBOUR_DISTANCE for band in bands)


@pytest.mark.parametrize('used, pct', [(0, '(0%)'), (200_000, '(100%)'), (500_000, '(250%)')])
def test_percentage_uses_the_scale(used: int, pct: str) -> None:
    assert pct in ''.join(ch for ch, _ in _paint(used, 80, 200_000))


def test_unknown_scale_shows_the_amount_on_an_empty_bar() -> None:
    cells = _paint(50_000, 40, 0)
    assert ''.join(ch for ch, _ in cells).strip() == '50.0K'
    assert _filled(cells) == 0


def test_markers_sit_at_the_default_positions_and_band_the_fill() -> None:
    cells = _paint(200_000, 80, 200_000)
    marks = [30, 40, 60]  # 75K, 100K and the coincident pair at 150K
    assert [i for i, (ch, _) in enumerate(cells) if ch == GLYPH_CTX_MARKER] == marks
    assert [i for i in range(1, 80) if cells[i][1] != cells[i - 1][1]] == marks
    assert len({bg for _, bg in cells}) == 4  # the zero-width band is skipped


def test_markers_past_the_end_are_omitted() -> None:
    cells = _paint(10_000, 40, 60_000)   # positions 30K, 45K, 75K, 150K
    assert [i for i, (ch, _) in enumerate(cells) if ch == GLYPH_CTX_MARKER] == [20, 30]


@pytest.mark.parametrize('window, pct', [(200_000, '(50%)'), (1_000_000, '(25%)'), (0, '')])
def test_row_scale_follows_the_auto_compact_window(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch, window: int, pct: str,
) -> None:
    monkeypatch.delenv('CLAUDE_CODE_AUTO_COMPACT_WINDOW', raising=False)
    info = _info(context_tokens=100_000)
    info['context_window']['context_window_size'] = window
    cell = _named(_cells(_spec(Config(), 200, info)))['context']
    assert '100.0K' in cell
    assert (pct in cell) if pct else '%' not in cell


def test_row_scale_is_the_full_window_when_used_percentage_says_so(
    tmp_home: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv('CLAUDE_CODE_AUTO_COMPACT_WINDOW', raising=False)
    info = _info(context_tokens=100_000)
    info['context_window']['context_window_size'] = 1_000_000
    info['context_window']['used_percentage']     = 10
    assert '(10%)' in _named(_cells(_spec(Config(), 200, info)))['context']


def test_row_scale_uses_an_explicit_window_on_a_1m_model(tmp_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('CLAUDE_CODE_AUTO_COMPACT_WINDOW', '500000')
    info = _info(context_tokens=100_000)
    info['context_window']['context_window_size'] = 1_000_000
    assert '(20%)' in _named(_cells(_spec(Config(), 200, info)))['context']


@pytest.mark.parametrize('name', sorted(themes.THEMES))
@pytest.mark.parametrize('bands', [2, 5, 10])
def test_bar_backgrounds_are_distinct_and_readable(name: str, bands: int) -> None:
    colours, track = renderer.Renderer(theme=themes.THEMES[name]).context_bar_colors(bands)
    assert len(colours) == bands
    assert all(contrast_ratio(c, track) >= BAND_TRACK_CONTRAST for c in colours)
    assert all(oklab_distance(a, b) >= BAND_NEIGHBOUR_DISTANCE for a, b in zip(colours, colours[1:]))
    for bg in (*colours, track):
        assert contrast_ratio(text_rgb_on(bg), bg) >= 4.5


@pytest.mark.parametrize('used', [0, 60_000, 200_000, 990_000])
@pytest.mark.parametrize('show_icons', [True, False])
def test_every_width_is_square_at_every_fill(used: int, show_icons: bool) -> None:
    cfg  = Config(labels=True, context_state=True, show_icons=show_icons)
    info = _info(context_tokens=used)
    for width in range(80, 221):
        _assert_square(_spec(cfg, width, info), width)


@pytest.mark.parametrize('bar_w', [1, 15, 40])
def test_bar_is_exactly_as_wide_as_asked(bar_w: int) -> None:
    for used in (0, 5_000, 50_000, 99_000, 100_000):
        assert _visible_width(R.context_line(_ctx(used), bar_w, 100_000, show_icons=False)) == bar_w


@pytest.mark.parametrize('pill', [True, False])
def test_all_row_2_labels_show_at_a_comfortable_width(pill: bool) -> None:
    info = _info()
    info['thinking'] = {'enabled': pill}
    info['effort']   = {'level': 'high' if pill else ''}
    separator = _lines(_spec(Config(labels=True), 200, info))[2]
    names     = ('input', 'cache', 'output', 'loc', 'r/w', 'context', 'skills + plugins')
    at        = [separator.find(superscript(name)) for name in names]
    assert -1 not in at, dict(zip(names, at))
    of_cell = dict(zip(names, ('tokens', 'tokens', 'tokens', 'loc', 'loc', 'context', 'skills')))
    by_order = sorted(names, key=lambda name: layout.WIDE_ROW2_ORDER.index(of_cell[name]))
    assert sorted(names, key=lambda name: at[names.index(name)]) == by_order
    assert superscript('dumb') not in separator and superscript('fill') not in separator


@pytest.mark.parametrize('show_day_stats', [True, False])
def test_labels_sit_above_their_own_cells(show_day_stats: bool) -> None:
    lines = _lines(_spec(Config(labels=True, show_day_stats=show_day_stats), 200))
    top, row = lines[2], lines[3]
    bars = [i for i, ch in enumerate(row) if ch == '│' and 0 < i < 199]
    assert len(bars) == 3
    bounds = dict(zip(layout.WIDE_ROW2_ORDER, zip([0, *bars], [*bars, 199])))
    for name, cell in (
        ('input', 'tokens'), ('cache', 'tokens'), ('output', 'tokens'),
        ('loc', 'loc'), ('r/w', 'loc'), ('context', 'context'),
        ('skills + plugins', 'skills'),
    ):
        lo, hi = bounds[cell]
        assert lo < top.index(superscript(name)) < hi, name


@pytest.mark.parametrize('width', [80, 100, 160])
def test_tokens_over_time_shows_at_every_width(width: int) -> None:
    spec = _spec(Config(show_tokens_over_time=True), width)
    assert any('t/m' in ln for ln in _lines(spec))


def test_justify_widens_token_gaps_to_the_cap_without_moving_drop_points() -> None:
    for width in range(80, 201):
        off = _cells(_spec(Config(), width))
        on  = _cells(_spec(Config(justify=True), width))
        assert len(on) == len(off), width
    off, on = (_named(_cells(_spec(Config(justify=j), 200)))['tokens'].strip() for j in (False, True))
    assert '    (' not in off
    assert '    (' in on and on.count(' ' * R.JUSTIFY_PAD_CAP) == 2
    assert _visible_width(on) - _visible_width(off) == 2 * (R.JUSTIFY_PAD_CAP - 1)


def test_justify_leaves_session_only_tokens_unpadded() -> None:
    off, on = (_cells(_spec(Config(justify=j, show_day_stats=False), 200)) for j in (False, True))
    assert _named(on)['tokens'] == _named(off)['tokens']


# A marker is drawn in the theme's unfilled-marker colour on the track and keeps its contrast colour on the fill.
# Dracula's grey differs from that contrast colour, so the two cases can be told apart.

R_GREY = renderer.Renderer(theme=themes.THEMES['dracula'])

def _marker_colour(used: int) -> tuple[str, str]:
    '(foreground, background) of the second marker of a 50-cell bar, 400 tokens per eighth at 160K.'
    bar  = R_GREY.context_line(_ctx(used), 50, 160_000, 150_000, show_icons=False)
    seen = [
        (m.group(2), m.group(1))
        for m in re.finditer(r'\x1b\[48;2;([\d;]+)m\x1b\[38;2;([\d;]+)m([^\x1b]*)', bar)
        for ch in m.group(3)
        if ch == GLYPH_CTX_MARKER
    ]
    return seen[1]


def _marker_cell() -> int:
    plain = strip_ansi(R.context_line(_ctx(0), 50, 160_000, 150_000, show_icons=False))
    return [i for i, ch in enumerate(plain) if ch == GLYPH_CTX_MARKER][1]


@pytest.mark.parametrize('eighths, filled', [
    pytest.param(-8, False, id='unfilled'),
    pytest.param(16, True, id='filled'),
    pytest.param(3, False, id='boundary-under-half'),
    pytest.param(4, True, id='boundary-half'),
])
def test_marker_colour_follows_the_fill(eighths: int, filled: bool) -> None:
    fg, bg = _marker_colour((_marker_cell() * 8 + eighths) * 400)
    track  = ';'.join(map(str, R_GREY.context_bar_colors(5)[1]))
    marker = ';'.join(map(str, R_GREY.theme.ctx_marker_unfilled))
    assert (bg != track) is filled
    assert fg == (';'.join(map(str, text_rgb_on(tuple(map(int, bg.split(';')))))) if filled else marker)

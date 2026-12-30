"""Tests for the context-state word (ported from Dumbometer, MIT).

Covers three layers: the pure label mapping (``yas.context_state``), the config
knobs (``[context]`` table / ``YAS_CONTEXT_*`` env), and the renderer wiring in
``Renderer.context_line``.
"""

import re

import pytest

import yas.config as config
import yas.layout as layout
import yas.renderer as renderer
from yas.constants import GLYPH_CTX_MARKER
from yas.constants import DEFAULT_CONTEXT_LABELS
from yas.context_state import context_state, default_context_positions
from yas.render.text import _visible_width
from yas.session import ContextWindow

Renderer = renderer.Renderer

_ANSI = re.compile(r'\x1b\[[^m]*m')


def _strip(s: str) -> str:
    return _ANSI.sub('', s)


# ---------------------------------------------------------------------------
# Pure mapping
# ---------------------------------------------------------------------------

L = DEFAULT_CONTEXT_LABELS
T = (25, 50, 70, 90)


@pytest.mark.parametrize(
    'used,expected',
    [
        (0, 'Smart'), (24, 'Smart'),
        (25, 'Coasting'), (49, 'Coasting'),
        (50, 'Foggy'), (69, 'Foggy'),
        (70, 'Cooked'), (89, 'Cooked'),
        (90, 'Dumb'), (100, 'Dumb'),
    ],
)
def test_band_boundaries(used: int, expected: str) -> None:
    # Lower edge is inclusive (>=), matching Dumbometer's computeState.
    assert context_state(used, L, T) == expected


def test_out_of_range_gives_the_end_labels() -> None:
    assert context_state(-10, L, T) == 'Smart'
    assert context_state(150, L, T) == 'Dumb'


def test_empty_labels_returns_empty() -> None:
    assert context_state(50, (), T) == ''


def test_custom_labels_and_thresholds() -> None:
    labels = ('A', 'B', 'C', 'D', 'E')
    thresholds = (10, 20, 30, 40)
    assert context_state(5, labels, thresholds) == 'A'
    assert context_state(10, labels, thresholds) == 'B'
    assert context_state(35, labels, thresholds) == 'D'
    assert context_state(99, labels, thresholds) == 'E'


def test_index_never_exceeds_labels() -> None:
    # More thresholds than labels-1 must clamp to the last label, not raise.
    assert context_state(100, ('only', 'two'), (10, 20, 30, 40)) == 'two'


# ---------------------------------------------------------------------------
# Config knobs
# ---------------------------------------------------------------------------

def test_defaults_off_and_canonical_labels(tmp_path) -> None:
    cfg = config.Config.load(env={}, config_dir=tmp_path)
    assert cfg.context_state is False
    assert cfg.context_labels == DEFAULT_CONTEXT_LABELS
    assert cfg.context_thresholds is None


def test_env_enables_and_overrides() -> None:
    cfg = config.Config.load(env={
        'YAS_CONTEXT_STATE': '1',
        'YAS_CONTEXT_LABELS': 'A,B,C,D,E',
        'YAS_CONTEXT_THRESHOLDS': '10000,20000,30000,40000',
    })
    assert cfg.context_state is True
    assert cfg.context_labels == ('A', 'B', 'C', 'D', 'E')
    assert cfg.context_thresholds == (10_000, 20_000, 30_000, 40_000)


def test_empty_env_falls_back(tmp_path) -> None:
    cfg = config.Config.load(env={'YAS_CONTEXT_STATE': '', 'YAS_CONTEXT_LABELS': ''}, config_dir=tmp_path)
    assert cfg.context_state is False
    assert cfg.context_labels == DEFAULT_CONTEXT_LABELS


def test_bad_labels_fall_back_silently_from_env(tmp_path) -> None:
    # Wrong count → default; env rejections are debug-only (not in the error row).
    cfg = config.Config.load(env={'YAS_CONTEXT_LABELS': 'only,three,here'}, config_dir=tmp_path)
    assert cfg.context_labels == DEFAULT_CONTEXT_LABELS
    assert 'context_labels' not in cfg.errors


@pytest.mark.parametrize('bad', [
    '1000,2000,3000', '1000,2000,3000,4000,5000', '40000,30000,20000,10000', '0,1000,2000,3000',
    '-1,1000,2000,3000', '1000,2000,2000,3000', '25,50,70,90', '96,97,98,99', 'a,b,c,d',
])
def test_bad_thresholds_fall_back(bad: str, tmp_path) -> None:
    cfg = config.Config.load(env={'YAS_CONTEXT_THRESHOLDS': bad}, config_dir=tmp_path)
    assert cfg.context_thresholds is None
    assert 'context_thresholds' not in cfg.errors


def test_toml_legacy_percent_list_is_ignored_and_counted(tmp_path) -> None:
    (tmp_path / 'yas.toml').write_text('[context]\nthresholds = [25, 50, 70, 90]\n')
    cfg = config.Config.load(env={}, config_dir=tmp_path)
    assert cfg.context_thresholds is None
    assert cfg.errors == ('context_thresholds',)
    rows = [layout.RowSpec('bottom_border')]
    layout.append_error_row(rows, cfg, 120, Renderer())
    assert any('yas.toml: 1 values ignored (context_thresholds)' in _strip(row.content) for row in rows)


def test_toml_rejection_surfaces_in_error_row(tmp_path) -> None:
    (tmp_path / 'yas.toml').write_text('[context]\nlabels = ["too", "few"]\n')
    cfg = config.Config.load(env={}, config_dir=tmp_path)
    assert cfg.context_labels == DEFAULT_CONTEXT_LABELS
    assert 'context_labels' in cfg.errors


def test_toml_valid_context_table(tmp_path) -> None:
    (tmp_path / 'yas.toml').write_text(
        '[context]\nstate = true\nthresholds = [20000, 40000, 60000, 80000]\n'
    )
    cfg = config.Config.load(env={}, config_dir=tmp_path)
    assert cfg.context_state is True
    assert cfg.context_thresholds == (20_000, 40_000, 60_000, 80_000)


@pytest.mark.parametrize('env_value, expected', [
    ('1000,2000,3000,4000', (1_000, 2_000, 3_000, 4_000)),
    ('25,50,70,90', (5_000, 6_000, 7_000, 8_000)),  # invalid env falls through to toml
])
def test_env_thresholds_and_toml(env_value: str, expected: tuple[int, ...], tmp_path) -> None:
    (tmp_path / 'yas.toml').write_text('[context]\nthresholds = [5000, 6000, 7000, 8000]\n')
    cfg = config.Config.load(env={'YAS_CONTEXT_THRESHOLDS': env_value}, config_dir=tmp_path)
    assert cfg.context_thresholds == expected
    assert cfg.errors == ()


def test_env_beats_toml(tmp_path) -> None:
    (tmp_path / 'yas.toml').write_text('[context]\nstate = false\n')
    cfg = config.Config.load(env={'YAS_CONTEXT_STATE': '1'}, config_dir=tmp_path)
    assert cfg.context_state is True


# ---------------------------------------------------------------------------
# Renderer wiring
# ---------------------------------------------------------------------------

def _ctx(used: int, window: int = 200_000) -> ContextWindow:
    return ContextWindow(total_input_tokens=used, total_output_tokens=0, context_window_size=window)


def _bar(used: int, bar_w: int = 120, scale: int = 200_000, enabled: bool = True, labels: tuple[str, ...] = L) -> str:
    return _strip(Renderer().context_line(
        _ctx(used), bar_w, scale, 150_000, show_icons=False,
        state_labels=labels if enabled else None,
    ))


def _marks(bar_w: int = 120, scale: int = 200_000) -> list[int]:
    'Marker columns of the default positions for the 150K soft limit.'
    return [p * bar_w // scale for p in default_context_positions(150_000, scale)]


def _marker_cols(out: str) -> list[int]:
    return [i for i, ch in enumerate(out) if ch == GLYPH_CTX_MARKER]


def test_word_off_keeps_the_markers() -> None:
    out = _bar(30_000, enabled=False)
    assert not any(lbl in out for lbl in L)
    assert _marker_cols(out) == sorted(set(_marks()))


@pytest.mark.parametrize('used, scale, word', [
    (80_000, 200_000, 'Coasting'), (120_000, 200_000, 'Foggy'),
    (200_000, 1_000_000, 'Foggy'), (600_000, 1_000_000, 'Cooked'),
])
def test_word_starts_just_after_its_own_marker(used: int, scale: int, word: str) -> None:
    out = _bar(used, scale=scale)
    at  = _marks(scale=scale)[L.index(word) - 1]
    assert out.index(word) == at + 1
    assert _marker_cols(out) == sorted(set(_marks(scale=scale)))
    assert sum(lbl in out for lbl in L) == 1


def test_word_is_dropped_when_no_run_of_cells_fits_it() -> None:
    out = _bar(150_000, bar_w=15, scale=150_000)
    assert 'Dumb' not in out and '150.0K' in out and len(out) == 15


@pytest.mark.parametrize('bar_w, scale', [(40, 100_000), (30, 150_000)])
def test_word_leaves_a_blank_before_a_right_side_amount(bar_w: int, scale: int) -> None:
    out = _bar(150_000, bar_w=bar_w, scale=scale)
    end = out.index('Dumb') + len('Dumb')
    assert end < out.index('150.0K') and len(out) == bar_w
    assert out[end] in (' ', GLYPH_CTX_MARKER)


def test_right_side_word_starts_after_one_pad_cell() -> None:
    assert _bar(0).index('Smart') == 1


def test_wide_character_word_keeps_the_bar_width() -> None:
    bar = _bar(120_000, labels=('a', 'b', '🔥🔥', 'd', 'e'))
    assert '🔥🔥' in bar and _visible_width(bar) == 120


def test_word_over_soft_limit() -> None:
    assert 'Dumb' in _bar(300_000)


# ---------------------------------------------------------------------------
# Default token positions
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('soft, scale, expected', [
    (150_000, 200_000, (75_000, 100_000, 150_000, 150_000)),
    (150_000, 1_000_000, (75_000, 150_000, 500_000, 750_000)),
    (150_000, 400_000, (75_000, 150_000, 200_000, 300_000)),
    (300_000, 200_000, (100_000, 150_000, 150_000, 300_000)),  # soft limit above the scale
])
def test_default_positions(soft: int, scale: int, expected: tuple[int, ...]) -> None:
    assert default_context_positions(soft, scale) == expected


_CELL = re.compile(r'\x1b\[48;2;(\d+;\d+;\d+)m\x1b\[38;2;[\d;]+m([^\x1b]*)')


def _paint(used: int, scale: int, soft: int = 150_000, bar_w: int = 200,
           thresholds: tuple[int, ...] | None = None) -> tuple[str, list[str]]:
    'The bar as plain text and each cell\'s background.'
    bar = Renderer().context_line(
        _ctx(used, scale), bar_w, scale, soft, show_icons=False, state_labels=L, state_thresholds=thresholds,
    )
    return _strip(bar), [m.group(1) for m in _CELL.finditer(bar) for _ in m.group(2)]


def _band(index: int) -> str:
    return ';'.join(map(str, Renderer().context_bar_colors(5)[0][index]))


@pytest.mark.parametrize('scale, used, word, last_band', [
    (200_000, 74_999, 'Smart', 0), (200_000, 75_000, 'Coasting', 0),
    (200_000, 99_999, 'Coasting', 1), (200_000, 100_000, 'Foggy', 1),
    (200_000, 149_999, 'Foggy', 2), (200_000, 150_000, 'Dumb', 2),
    (1_000_000, 74_999, 'Smart', 0), (1_000_000, 75_000, 'Coasting', 0),
    (1_000_000, 149_999, 'Coasting', 1), (1_000_000, 150_000, 'Foggy', 1),
    (1_000_000, 499_999, 'Foggy', 2), (1_000_000, 500_000, 'Cooked', 2),
    (1_000_000, 749_999, 'Cooked', 3), (1_000_000, 750_000, 'Dumb', 3),
])
def test_word_and_band_change_at_each_position(scale: int, used: int, word: str, last_band: int) -> None:
    plain, bgs = _paint(used, scale)
    assert [lbl for lbl in L if lbl in plain] == [word]
    # The colour of the last filled cell: on a boundary it is still the band before.
    assert bgs[used * len(bgs) // scale - 1] == _band(last_band)


@pytest.mark.parametrize('scale, marks, bands', [
    (200_000, [75, 100, 150], [0, 1, 2, 4]),
    (1_000_000, [15, 30, 100, 150], [0, 1, 2, 3, 4]),
])
def test_marker_cells_and_band_colours(scale: int, marks: list[int], bands: list[int]) -> None:
    plain, bgs = _paint(scale, scale)
    assert [m for m in _marker_cols(plain) if m not in marks] == []
    edges = [0, *[i for i in range(1, len(bgs)) if bgs[i] != bgs[i - 1]]]
    assert edges == [0, *marks]
    assert [bgs[i] for i in edges] == [_band(b) for b in bands]


def test_two_positions_on_one_cell_draw_one_marker() -> None:
    plain, _ = _paint(0, 200_000, bar_w=40, thresholds=(100_000, 101_000, 150_000, 160_000))
    assert _marker_cols(plain) == [20, 30, 32]


def test_soft_limit_above_the_scale_drops_its_marker() -> None:
    plain, _ = _paint(0, 200_000, soft=300_000, bar_w=40)
    assert _marker_cols(plain) == [20, 30]


def test_override_positions_are_absolute_tokens() -> None:
    override = (20_000, 40_000, 60_000, 80_000)
    plain, _ = _paint(60_000, 200_000, thresholds=override)
    assert 'Cooked' in plain and plain.index('Cooked') == 61
    assert _marker_cols(plain) == [20, 40, 60, 80]
    assert 'Foggy' in _paint(59_999, 200_000, thresholds=override)[0]

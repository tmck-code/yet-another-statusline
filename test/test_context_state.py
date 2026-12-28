"""Tests for the context-state word (ported from Dumbometer, MIT).

Covers three layers: the pure label mapping (``yas.context_state``), the config
knobs (``[context]`` table / ``YAS_CONTEXT_*`` env), and the renderer wiring in
``Renderer.context_line``.
"""

import re

import pytest

import yas.config as config
import yas.renderer as renderer
from yas import renderer as renderer_mod
from yas.constants import GLYPH_CTX_MARKER
from yas.constants import (
    DEFAULT_CONTEXT_LABELS,
    DEFAULT_CONTEXT_THRESHOLDS,
)
from yas.context_state import context_state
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
T = DEFAULT_CONTEXT_THRESHOLDS


@pytest.mark.parametrize(
    'pct,expected',
    [
        (0, 'Smart'), (24, 'Smart'),
        (25, 'Coasting'), (49, 'Coasting'),
        (50, 'Foggy'), (69, 'Foggy'),
        (70, 'Cooked'), (89, 'Cooked'),
        (90, 'Dumb'), (100, 'Dumb'),
    ],
)
def test_default_band_boundaries(pct: int, expected: str) -> None:
    # Lower edge is inclusive (>=), matching Dumbometer's computeState.
    assert context_state(pct, L, T) == expected


def test_out_of_range_is_clamped() -> None:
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
    assert cfg.context_thresholds == DEFAULT_CONTEXT_THRESHOLDS


def test_env_enables_and_overrides() -> None:
    cfg = config.Config.load(env={
        'YAS_CONTEXT_STATE': '1',
        'YAS_CONTEXT_LABELS': 'A,B,C,D,E',
        'YAS_CONTEXT_THRESHOLDS': '10,20,30,40',
    })
    assert cfg.context_state is True
    assert cfg.context_labels == ('A', 'B', 'C', 'D', 'E')
    assert cfg.context_thresholds == (10, 20, 30, 40)


def test_empty_env_falls_back(tmp_path) -> None:
    cfg = config.Config.load(env={'YAS_CONTEXT_STATE': '', 'YAS_CONTEXT_LABELS': ''}, config_dir=tmp_path)
    assert cfg.context_state is False
    assert cfg.context_labels == DEFAULT_CONTEXT_LABELS


def test_bad_labels_fall_back_silently_from_env(tmp_path) -> None:
    # Wrong count → default; env rejections are debug-only (not in the error row).
    cfg = config.Config.load(env={'YAS_CONTEXT_LABELS': 'only,three,here'}, config_dir=tmp_path)
    assert cfg.context_labels == DEFAULT_CONTEXT_LABELS
    assert 'context_labels' not in cfg.errors


@pytest.mark.parametrize('bad', ['1,2,3', '1,2,3,4,5', '40,30,20,10', '0,1,2,3', '10,20,30,100'])
def test_bad_thresholds_fall_back(bad: str, tmp_path) -> None:
    cfg = config.Config.load(env={'YAS_CONTEXT_THRESHOLDS': bad}, config_dir=tmp_path)
    assert cfg.context_thresholds == DEFAULT_CONTEXT_THRESHOLDS


def test_toml_rejection_surfaces_in_error_row(tmp_path) -> None:
    (tmp_path / 'yas.toml').write_text('[context]\nlabels = ["too", "few"]\n')
    cfg = config.Config.load(env={}, config_dir=tmp_path)
    assert cfg.context_labels == DEFAULT_CONTEXT_LABELS
    assert 'context_labels' in cfg.errors


def test_toml_valid_context_table(tmp_path) -> None:
    (tmp_path / 'yas.toml').write_text(
        '[context]\nstate = true\nthresholds = [20, 40, 60, 80]\n'
    )
    cfg = config.Config.load(env={}, config_dir=tmp_path)
    assert cfg.context_state is True
    assert cfg.context_thresholds == (20, 40, 60, 80)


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
        state_labels=labels if enabled else None, state_thresholds=T,
    ))


def _marks(bar_w: int = 120, scale: int = 200_000) -> list[int]:
    'Marker columns: each threshold percentage of the 150K soft limit.'
    return [t * 150_000 * bar_w // (100 * scale) for t in T]


def test_word_off_keeps_the_markers() -> None:
    out = _bar(30_000, enabled=False)
    assert not any(lbl in out for lbl in L)
    assert [i for i, ch in enumerate(out) if ch == GLYPH_CTX_MARKER] == _marks()


@pytest.mark.parametrize('used, word', [(60_000, 'Coasting'), (90_000, 'Foggy'), (120_000, 'Cooked')])
def test_word_starts_at_its_own_marker_and_replaces_it(used: int, word: str) -> None:
    out = _bar(used)
    at  = _marks()[L.index(word) - 1]
    assert out.index(word) == at
    assert [i for i, ch in enumerate(out) if ch == GLYPH_CTX_MARKER] == [m for m in _marks() if m != at]
    assert sum(lbl in out for lbl in L) == 1


@pytest.fixture
def left(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(renderer_mod, 'CONTEXT_AMOUNT_SIDE', 'left')


@pytest.mark.parametrize('used', [0, 30_000])
def test_word_shifts_right_of_the_amount_text(left: None, used: int) -> None:
    out = _bar(used)
    end = out.index(')') + 1
    assert out.index('Smart') == end + 1


def test_word_shifts_left_to_end_in_the_last_cell(left: None) -> None:
    # Soft limit at the end of a short bar: the Dumb marker leaves too few cells.
    out = _bar(150_000, bar_w=24, scale=150_000)
    assert out.endswith('Dumb') and len(out) == 24


def test_word_is_dropped_when_it_would_touch_the_amount_text() -> None:
    out = _bar(150_000, bar_w=15, scale=150_000)
    assert 'Dumb' not in out and '(100%)' in out and len(out) == 15


@pytest.mark.parametrize('bar_w, scale', [(40, 100_000), (30, 150_000)])
def test_word_ends_one_blank_before_a_right_side_amount(bar_w: int, scale: int) -> None:
    out = _bar(150_000, bar_w=bar_w, scale=scale)
    assert out.index('Dumb') + len('Dumb') + 1 == out.index('150.0K') and len(out) == bar_w
    assert out[out.index('Dumb') + 4] == ' '


def test_right_side_word_starts_after_one_pad_cell() -> None:
    assert _bar(0).index('Smart') == 1


def test_word_beyond_the_bar_end_is_pulled_back_in(left: None) -> None:
    out = _bar(150_000, bar_w=40, scale=100_000)
    assert out.endswith('Dumb')


def test_wide_character_word_keeps_the_bar_width() -> None:
    bar = _bar(90_000, labels=('a', 'b', '🔥🔥', 'd', 'e'))
    assert '🔥🔥' in bar and _visible_width(bar) == 120


def test_word_over_soft_limit() -> None:
    assert 'Dumb' in _bar(300_000)

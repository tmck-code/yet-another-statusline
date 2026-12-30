import json
import math
from collections.abc import Callable
from pathlib import Path

import pytest

import yas.constants as constants
from yas.compact_window import auto_compact_window, choose_window
from yas.constants import AUTO_COMPACT_WINDOW_ENV

MODEL = 'claude-opus-5-5'


@pytest.fixture
def write_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(constants, 'CLAUDE_DIR', tmp_path)

    def _write(data: dict[str, object]) -> None:
        (tmp_path / 'settings.json').write_text(json.dumps(data))

    return _write


def test_auto_setting_on_1m_model_gives_default_window(write_settings) -> None:
    write_settings({'modelSettings': {MODEL: {'autoCompactWindow': 'auto'}}})
    assert auto_compact_window(1_000_000, MODEL) == 400_000


def test_auto_setting_on_200k_model_gives_full_window(write_settings) -> None:
    write_settings({'modelSettings': {MODEL: {'autoCompactWindow': 'auto'}}})
    assert auto_compact_window(200_000, MODEL) == 200_000


def test_missing_settings_file_gives_default_window() -> None:
    assert auto_compact_window(1_000_000, MODEL) == 400_000


def test_numeric_per_model_setting_is_used(write_settings) -> None:
    write_settings({'modelSettings': {MODEL: {'autoCompactWindow': 300_000}}})
    assert auto_compact_window(1_000_000, MODEL) == 300_000


def test_numeric_top_level_setting_is_used(write_settings) -> None:
    write_settings({'autoCompactWindow': 250_000})
    assert auto_compact_window(1_000_000, MODEL) == 250_000


def test_env_var_beats_setting(write_settings, monkeypatch: pytest.MonkeyPatch) -> None:
    write_settings({'modelSettings': {MODEL: {'autoCompactWindow': 300_000}}})
    monkeypatch.setenv(AUTO_COMPACT_WINDOW_ENV, '123000')
    assert auto_compact_window(1_000_000, MODEL) == 123_000


def test_invalid_env_var_falls_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(AUTO_COMPACT_WINDOW_ENV, 'nope')
    assert auto_compact_window(1_000_000, MODEL) == 400_000


def test_window_never_exceeds_model_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(AUTO_COMPACT_WINDOW_ENV, '900000')
    assert auto_compact_window(200_000, MODEL) == 200_000


def test_malformed_settings_file_gives_default_window(write_settings, tmp_path: Path) -> None:
    (tmp_path / 'settings.json').write_text('{not json')
    assert auto_compact_window(1_000_000, MODEL) == 400_000


ROUNDINGS: dict[str, Callable[[float], int]] = {
    'round': lambda x: math.floor(x + 0.5),
    'floor': math.floor,
    'ceil':  math.ceil,
}


def _changes(window: int, rounding: str) -> tuple[list[tuple[int, int]], int]:
    'Pick changes as (tokens, new pick) over 0..window on a 1M model, and the last pick.'
    changes: list[tuple[int, int]] = []
    last = choose_window(1_000_000, 0, 0, 0)
    for tokens in range(500, window + 1, 500):
        pct  = ROUNDINGS[rounding](min(tokens * 100 / window, 100))
        pick = choose_window(1_000_000, tokens, pct, 0)
        if pick != last:
            changes.append((tokens, pick))
            last = pick
    return changes, last


@pytest.mark.parametrize('size, tokens, pct, explicit, expected', [
    (1_000_000, 100_000, 25, 300_000, 300_000),        # explicit wins over the percentage
    (200_000, 100_000, 50, 900_000, 200_000),          # explicit reduced to the model window
    (0, 100_000, 25, 300_000, 300_000),
    (200_000, 100_000, 50, 0, 200_000),
    (400_000, 100_000, 25, 0, 400_000),
    (0, 100_000, None, 0, 0),
    (1_000_000, 100_000, 25, 0, 400_000),
    (1_000_000, 100_000, 10, 0, 1_000_000),
    (1_000_000, 50_000, 5, 0, 1_000_000),
    (1_000_000, 40_000, 4, 0, 400_000),                # one percent below the 1M gate
    (1_000_000, 218_942, 49, 0, 450_000),              # real sample
    (1_000_000, 54_000, 12, 0, 450_000),
    (1_000_000, 49_500, 11, 0, 400_000),               # one percent below the 450K gate
    (1_000_000, 100_000, None, 0, 400_000),
    (1_000_000, 420_000, None, 0, 400_000),            # not clearly past 400K
    (1_000_000, 800_000, None, 0, 1_000_000),
    (1_000_000, 800_000, 0, 0, 400_000),
    (1_000_000, 0, 50, 0, 400_000),
    (1_000_000, 100_000, 60, 0, 400_000),              # no step fits
    (1_000_000, 40_000, 5, 0, 400_000),                # several steps fit
    (1_000_000, 0, 0, 0, 400_000),
    (1_000_000, 450_000, 45, 0, 1_000_000),            # resumed past 400K
    (1_000_000, 500_000, 100, 0, 500_000),
    (425_000, 340_000, 80, 0, 425_000),                # size that is not a multiple of the step
    (420_000, 189_000, 42, 0, 400_000),                # 450K is larger than the model window
])
def test_choose_window(size: int, tokens: int, pct: float | None, explicit: int, expected: int) -> None:
    assert choose_window(size, tokens, pct, explicit) == expected


@pytest.mark.parametrize('window, changes', [
    (400_000, []),
    (450_000, [(52_000, 450_000)]),
    (500_000, [(62_500, 500_000)]),
    (700_000, [(115_500, 700_000)]),
    (1_000_000, [(45_000, 1_000_000)]),
])
def test_rising_tokens_change_the_window_at_most_once(window: int, changes: list[tuple[int, int]]) -> None:
    assert _changes(window, 'round') == (changes, window)


# 750K and up are left out: they are within the tolerance of 1M at low usage.
@pytest.mark.parametrize('window', [*range(400_000, 750_000, 50_000), 1_000_000])
def test_every_other_step_window_is_found_without_going_back(window: int) -> None:
    changes, last = _changes(window, 'round')
    assert (len(changes) <= 1, last) == (True, window)


@pytest.mark.parametrize('window, count', [(400_000, 0), (1_000_000, 1)])
@pytest.mark.parametrize('rounding', ['floor', 'ceil'])
def test_other_roundings_do_not_go_back_and_forth(window: int, count: int, rounding: str) -> None:
    changes, last = _changes(window, rounding)
    assert (len(changes), last) == (count, window)


def test_auto_window_uses_the_percentage() -> None:
    assert auto_compact_window(1_000_000, MODEL, 218_942, 49) == 450_000

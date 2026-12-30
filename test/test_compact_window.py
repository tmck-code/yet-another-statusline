import json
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


def _pct(tokens: int, window: int, rounding: str) -> int:
    exact = min(tokens * 100 / window, 100)
    return int(exact + 0.5) if rounding == 'round' else int(exact)


@pytest.mark.parametrize('size, tokens, pct, explicit, expected', [
    (1_000_000, 100_000, 25, 300_000, 300_000),        # explicit wins over the percentage
    (200_000, 100_000, 50, 900_000, 200_000),          # explicit reduced to the model window
    (0, 100_000, 25, 300_000, 300_000),
    (200_000, 100_000, 50, 0, 200_000),
    (400_000, 100_000, 25, 0, 400_000),
    (0, 100_000, None, 0, 0),
    (1_000_000, 100_000, 25, 0, 400_000),
    (1_000_000, 100_000, 10, 0, 1_000_000),
    (1_000_000, 100_000, None, 0, 400_000),
    (1_000_000, 100_000, 60, 0, 400_000),              # neither reproduces it
    (1_000_000, 0, 0, 0, 400_000),                     # both reproduce it
    (1_000_000, 5_000, 1, 0, 400_000),                 # both, through rounding
    (1_000_000, 450_000, 45, 0, 1_000_000),            # resumed past 400K
    (1_000_000, 450_000, 100, 0, 400_000),             # over a 400K window, host clamps
])
def test_choose_window(size: int, tokens: int, pct: float | None, explicit: int, expected: int) -> None:
    assert choose_window(size, tokens, pct, explicit) == expected


@pytest.mark.parametrize('rounding', ['round', 'floor'])
def test_rising_tokens_on_a_400k_window_never_leave_it(rounding: str) -> None:
    for tokens in range(0, 400_001, 100):
        assert choose_window(1_000_000, tokens, _pct(tokens, 400_000, rounding), 0) == 400_000, tokens


@pytest.mark.parametrize('rounding, first_full', [('round', 10_000), ('floor', 6_000)])
def test_rising_tokens_on_a_1m_window_change_once(rounding: str, first_full: int) -> None:
    for tokens in range(0, 1_000_001, 100):
        expected = 1_000_000 if tokens >= first_full else 400_000
        assert choose_window(1_000_000, tokens, _pct(tokens, 1_000_000, rounding), 0) == expected, tokens


def test_auto_window_uses_the_percentage() -> None:
    assert auto_compact_window(1_000_000, MODEL, 100_000, 10) == 1_000_000

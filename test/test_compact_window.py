import json
from pathlib import Path

import pytest

import yas.constants as constants
from yas.compact_window import auto_compact_window
from yas.constants import AUTO_COMPACT_WINDOW_ENV

MODEL = 'claude-opus-5-5'


@pytest.fixture
def write_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(constants, 'CLAUDE_DIR', tmp_path)

    def _write(data: dict[str, object]) -> None:
        (tmp_path / 'settings.json').write_text(json.dumps(data))

    return _write


def test_auto_setting_on_1m_model_gives_full_window(write_settings) -> None:
    write_settings({'modelSettings': {MODEL: {'autoCompactWindow': 'auto'}}})
    assert auto_compact_window(1_000_000, MODEL) == 1_000_000


def test_auto_setting_on_200k_model_gives_full_window(write_settings) -> None:
    write_settings({'modelSettings': {MODEL: {'autoCompactWindow': 'auto'}}})
    assert auto_compact_window(200_000, MODEL) == 200_000


def test_missing_settings_file_gives_full_window() -> None:
    assert auto_compact_window(1_000_000, MODEL) == 1_000_000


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
    assert auto_compact_window(1_000_000, MODEL) == 1_000_000


def test_window_never_exceeds_model_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(AUTO_COMPACT_WINDOW_ENV, '900000')
    assert auto_compact_window(200_000, MODEL) == 200_000


def test_malformed_settings_file_gives_full_window(write_settings, tmp_path: Path) -> None:
    (tmp_path / 'settings.json').write_text('{not json')
    assert auto_compact_window(1_000_000, MODEL) == 1_000_000
